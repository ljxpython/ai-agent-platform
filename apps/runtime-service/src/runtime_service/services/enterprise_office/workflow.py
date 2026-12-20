"""Hybrid StateGraph orchestration: L0/L1/L2 routing, DAG execution, Critic, and native HITL."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import uuid4

from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import interrupt

from runtime_service.middlewares.state_size_alert import (
    measure_state_bytes,
    resolve_state_size_warn_bytes,
)
from runtime_service.middlewares.tool_cache import InMemoryToolCacheStore
from runtime_service.middlewares.working_memory import (
    is_real_human_message,
    message_text,
)
from runtime_service.runtime.contracts import RuntimeContext
from runtime_service.runtime.model_caller import ResilientModelCaller
from runtime_service.runtime.run_budget import RunBudget
from runtime_service.runtime.static_deps import StaticRunDepsStore
from runtime_service.services.enterprise_office.critic import audit_dag_results
from runtime_service.services.enterprise_office.dag_executor import (
    DagExecutionOutput,
    execute_dag,
)
from runtime_service.services.enterprise_office.domain_registry import DomainRegistry
from runtime_service.services.enterprise_office.planner import plan_l2_dag
from runtime_service.services.enterprise_office.router import (
    SemanticRouter,
    build_l0_routes,
    build_single_task_plan,
    classify_l1,
    should_escalate_to_l2,
)
from runtime_service.services.enterprise_office.schemas import (
    ALL_OFFICE_DOMAINS,
    EnterpriseOfficeState,
    ExecutionPlan,
    PendingWriteAction,
    TaskNode,
)
from runtime_service.services.enterprise_office.working_memory import (
    build_office_model_messages,
    maybe_roll_office_summary,
    merge_office_working_memory,
)

logger = logging.getLogger(__name__)
_MAX_CLARIFY_ROUNDS = 2
_MAX_REPLAN_ROUNDS = 1
_DIRECT_REPLY_TEXT = (
    "你好！我是企业智能办公助手，可以帮你协同处理会议纪要、项目台账、"
    "制度查询、审批流、邮件通知、文档对比与数据统计等办公事务。请问需要处理什么？"
)

_SYNTHESIS_SYSTEM_PROMPT = """你是企业智能办公助手的最终结果交付节点。请严格根据工具返回的真实执行证据、Critic 冲突提示与 HITL 审批回执，用简洁专业的简体中文向用户汇报最终结果。

严格遵守：
1. 若 Critic 报告中存在跨系统冲突（conflicts），必须在开头显著标红提示各方出处与差异，绝不掩盖或自行和稀泥；
2. 明确列出哪些写操作已批准并落库成功、哪些被用户修改参数或拒绝取消，不得把待批或被拒绝的动作说成已完成；
3. 引用知识库条款时必须带出来源标题/出处，禁止编造未出现在工具证据中的数据、人名、邮箱或单号；
4. 【企业客服精简表达】先用 1~2 句直接给出明确结论，再用精简要点列出关键依据或单号（除非用户要求详尽长文，否则控制在 350 字以内，不写冗余客套）。"""


def _extract_latest_user_query(messages: list[BaseMessage]) -> str:
    for msg in reversed(messages):
        if is_real_human_message(msg):
            text = message_text(msg).strip()
            if text:
                return text
    for msg in reversed(messages):
        text = message_text(msg).strip()
        if text:
            return text
    return ""


def _parse_clarification_reply(decision: Any) -> tuple[bool, str]:
    """Return (rejected, clarified_text) from platform-web or direct test resume payload."""
    if isinstance(decision, str):
        cleaned = decision.strip()
        if cleaned.lower() == "reject":
            return True, ""
        return False, cleaned
    if isinstance(decision, Mapping):
        decisions = decision.get("decisions")
        if isinstance(decisions, list) and decisions:
            first = decisions[0]
            if isinstance(first, Mapping):
                dtype = str(first.get("type") or "").strip().lower()
                if dtype == "reject":
                    return True, ""
                edited = first.get("edited_action")
                if isinstance(edited, Mapping):
                    args = edited.get("args")
                    if isinstance(args, Mapping):
                        for key in (
                            "selected_answer",
                            "answer",
                            "value",
                            "text",
                            "clarification",
                        ):
                            if isinstance(args.get(key), str) and args[key].strip():
                                return False, args[key].strip()
                        for list_key in ("options", "candidates"):
                            vals = args.get(list_key)
                            if (
                                isinstance(vals, list)
                                and len(vals) == 1
                                and isinstance(vals[0], str)
                                and vals[0].strip()
                            ):
                                return False, vals[0].strip()
                        return False, json.dumps(dict(args), ensure_ascii=False)
                for key in ("selected_answer", "message", "answer", "value", "text"):
                    if isinstance(first.get(key), str) and first[key].strip():
                        return False, first[key].strip()
        for key in ("selected_answer", "answer", "value", "text", "message"):
            if isinstance(decision.get(key), str) and decision[key].strip():
                return False, decision[key].strip()
    return False, ""


def _parse_hitl_decisions(
    decision: Any, count: int
) -> list[tuple[str, dict[str, Any] | None]]:
    """Parse platform-web {decisions: [...]} or shorthand string into per-action tuples."""
    if isinstance(decision, str):
        norm = decision.strip().lower()
        if norm in {"approve", "reject"}:
            return [(norm, None) for _ in range(count)]
        return [("invalid", None) for _ in range(count)]

    if isinstance(decision, Mapping):
        decisions = decision.get("decisions")
        if isinstance(decisions, list) and decisions:
            parsed: list[tuple[str, dict[str, Any] | None]] = []
            for item in decisions:
                if not isinstance(item, Mapping):
                    parsed.append(("invalid", None))
                    continue
                dtype = str(item.get("type") or "").strip().lower()
                if dtype == "approve":
                    parsed.append(("approve", None))
                elif dtype == "reject":
                    parsed.append(("reject", None))
                elif dtype == "edit":
                    edited = item.get("edited_action")
                    args = (
                        dict(edited.get("args"))
                        if isinstance(edited, Mapping)
                        and isinstance(edited.get("args"), Mapping)
                        else None
                    )
                    if args is None:
                        parsed.append(("invalid", None))
                    else:
                        parsed.append(("edit", args))
                else:
                    parsed.append(("invalid", None))
            if len(parsed) == 1 and count > 1:
                return parsed * count
            if len(parsed) == count:
                return parsed
    return [("invalid", None) for _ in range(count)]


def _compact_json_value(value: Any, *, max_str: int = 1200, max_items: int = 8) -> Any:
    """Recursively bound oversized strings/lists so large payloads never crowd out key evidence."""
    if isinstance(value, str):
        if len(value) > max_str:
            return f"{value[:max_str]}...(truncated, total {len(value)} chars)"
        return value
    if isinstance(value, list):
        compacted = [
            _compact_json_value(item, max_str=max_str, max_items=max_items)
            for item in value[:max_items]
        ]
        if len(value) > max_items:
            compacted.append(f"...(+{len(value) - max_items} more items)")
        return compacted
    if isinstance(value, Mapping):
        return {
            str(k): _compact_json_value(v, max_str=max_str, max_items=max_items)
            for k, v in value.items()
        }
    return value


def _build_synthesis_evidence(
    state: Mapping[str, Any],
    report: Mapping[str, Any],
    *,
    max_chars: int = 16000,
) -> str:
    """Serialize synthesis evidence with hitl_outcomes & critic_report prioritized first."""
    hitl_outcomes = list(state.get("hitl_outcomes") or [])
    outcome_by_task = {
        str(item["task_id"]): item
        for item in hitl_outcomes
        if isinstance(item, Mapping) and item.get("task_id")
    }
    raw_dag_results = state.get("dag_results") or {}
    sanitized_dag: dict[str, Any] = {}
    for tid, out in raw_dag_results.items():
        if isinstance(out, Mapping) and str(tid) in outcome_by_task:
            outcome = outcome_by_task[str(tid)]
            # Drop stale pending_approval / oversized write args once HITL resolved this task
            sanitized_dag[str(tid)] = {
                "domain": out.get("domain"),
                "tool_name": out.get("tool_name") or outcome.get("tool_name"),
                "status": outcome.get("status", "ok"),
                "hitl_decision": outcome.get("decision"),
                "note": "Resolved via HITL; see hitl_outcomes for execution receipt.",
            }
        else:
            sanitized_dag[str(tid)] = _compact_json_value(out, max_str=1200)

    bundle = {
        "hitl_outcomes": _compact_json_value(hitl_outcomes, max_str=1200),
        "critic_report": _compact_json_value(report, max_str=1200),
        "route_trace": _compact_json_value(state.get("route_trace") or {}, max_str=600),
        "dag_results": sanitized_dag,
    }
    serialized = json.dumps(bundle, ensure_ascii=False, indent=2)
    if len(serialized) <= max_chars:
        return serialized

    # Shrink non-HITL dag_results payloads progressively without clipping hitl_outcomes/critic_report
    bundle["dag_results"] = _compact_json_value(sanitized_dag, max_str=320, max_items=4)
    serialized = json.dumps(bundle, ensure_ascii=False, indent=2)
    if len(serialized) <= max_chars:
        return serialized

    bundle["dag_results"] = {
        tid: {
            "domain": out.get("domain") if isinstance(out, Mapping) else None,
            "tool_name": out.get("tool_name") if isinstance(out, Mapping) else None,
            "status": out.get("status") if isinstance(out, Mapping) else "ok",
            "omitted": True,
        }
        for tid, out in sanitized_dag.items()
    }
    return json.dumps(bundle, ensure_ascii=False, indent=2)[:max_chars]


def _active_elapsed_ms(state: Mapping[str, Any]) -> tuple[str | None, int | None]:
    started_at = state.get("run_started_at")
    started_epoch = state.get("run_started_epoch")
    at = started_at if isinstance(started_at, str) and started_at else None
    if isinstance(started_epoch, (int, float)) and started_epoch > 0:
        return at, max(1, round((time.time() - float(started_epoch)) * 1000))
    return at, None


def _project_tool_messages(
    calls: list[dict[str, Any]],
    *,
    id_prefix: str = "call",
) -> list[BaseMessage]:
    """Emit standard AIMessage(tool_calls) + ToolMessage pairs so UI renders tool cards."""
    if not calls:
        return []
    nonce = uuid4().hex[:8]
    tool_calls: list[dict[str, Any]] = []
    tool_messages: list[ToolMessage] = []
    for item in calls:
        tid = str(item.get("task_id") or len(tool_calls) + 1)
        tool_name = str(item.get("tool_name") or "unknown_tool")
        call_id = f"{id_prefix}_{tid}_{nonce}"
        safe_args = _compact_json_value(
            item.get("args") or {}, max_str=400, max_items=6
        )
        safe_out = _compact_json_value(
            item.get("output") or {}, max_str=600, max_items=6
        )
        tool_calls.append({"id": call_id, "name": tool_name, "args": safe_args})
        msg_kwargs: dict[str, Any] = {}
        resp_meta: dict[str, Any] = {}
        started_at = item.get("started_at")
        duration_ms = item.get("duration_ms")
        if isinstance(started_at, str) and started_at:
            msg_kwargs["startedAt"] = started_at
        if isinstance(duration_ms, (int, float)) and duration_ms > 0:
            ms = max(1, int(round(float(duration_ms))))
            msg_kwargs["duration_ms"] = ms
            resp_meta["duration_ms"] = ms
        tool_messages.append(
            ToolMessage(
                content=json.dumps(safe_out, ensure_ascii=False)[:2400],
                tool_call_id=call_id,
                name=tool_name,
                additional_kwargs=msg_kwargs,
                response_metadata=resp_meta,
            )
        )
    return [AIMessage(content="", tool_calls=tool_calls), *tool_messages]


def _preserve_ai_message(
    msg: Any,
    *,
    route_trace: Mapping[str, Any] | None = None,
    started_at: str | None = None,
    duration_ms: int | None = None,
) -> AIMessage:
    """Preserve reasoning content blocks, reasoning_content, and real execution timing."""
    trace_copy = dict(route_trace) if route_trace else None
    if isinstance(msg, AIMessage):
        extra_kwargs = dict(getattr(msg, "additional_kwargs", None) or {})
        resp_meta = dict(getattr(msg, "response_metadata", None) or {})
        if trace_copy is not None:
            extra_kwargs["office_route_trace"] = trace_copy
        if started_at and "startedAt" not in extra_kwargs:
            extra_kwargs["startedAt"] = started_at
        if duration_ms is not None and not resp_meta.get("duration_ms"):
            resp_meta["duration_ms"] = max(1, int(duration_ms))
        return msg.model_copy(
            update={"additional_kwargs": extra_kwargs, "response_metadata": resp_meta}
        )
    extra_kwargs = {"office_route_trace": trace_copy} if trace_copy else {}
    if started_at:
        extra_kwargs["startedAt"] = started_at
    resp_meta = (
        {"duration_ms": max(1, int(duration_ms))} if duration_ms is not None else {}
    )
    return AIMessage(
        content=message_text(msg),
        additional_kwargs=extra_kwargs,
        response_metadata=resp_meta,
    )


DEP_CONFIG_KEY = "_office_dep_key"


@dataclass(slots=True)
class OfficeRunDeps:
    """Per-run injected dependencies for the statically compiled office StateGraph."""

    registry: DomainRegistry
    semantic_router: SemanticRouter
    flash_model: Any
    pro_model: Any
    synthesize_agent: Any
    cache_store: InMemoryToolCacheStore
    control_model: Any = None
    base_ctx: dict[str, Any] = field(default_factory=dict)
    access_policy: str = "review"
    run_budget: RunBudget | None = None


_OFFICE_DEPS_STORE: StaticRunDepsStore[OfficeRunDeps] = StaticRunDepsStore(
    config_key=DEP_CONFIG_KEY
)


def _resolve_run_deps(config: RunnableConfig | None) -> OfficeRunDeps:
    return _OFFICE_DEPS_STORE.resolve(config)


async def _prepare(
    state: EnterpriseOfficeState, config: RunnableConfig
) -> dict[str, Any]:
    _resolve_run_deps(config)
    messages = list(state.get("messages") or [])
    query = _extract_latest_user_query(messages)
    working_memory = merge_office_working_memory(
        messages, state.get("office_working_memory")
    )
    return {
        "user_query": query,
        "office_working_memory": working_memory,
        "route_trace": {"clarify_count": 0, "replan_count": 0},
        "execution_plan": None,
        "dag_results": {},
        "pending_writes": [],
        "critic_report": None,
        "clarification_answer": None,
        "hitl_outcomes": [],
        "executed_idempotency_keys": {},
        "direct_reply_text": None,
        "run_started_at": datetime.now(UTC).isoformat(),
        "run_started_epoch": time.time(),
    }


async def _l0_route(
    state: EnterpriseOfficeState, config: RunnableConfig
) -> dict[str, Any]:
    deps = _resolve_run_deps(config)
    query = state.get("user_query") or ""
    trace = dict(state.get("route_trace") or {})
    match = await deps.semantic_router.match(query)
    trace["l0"] = {
        "label": match.label,
        "score": round(match.score, 4),
        "backend": match.backend,
        "degraded": match.degraded,
    }
    if match.label == "direct_reply":
        trace["tier"] = "L0"
        return {"route_trace": trace, "direct_reply_text": _DIRECT_REPLY_TEXT}

    if match.label in ALL_OFFICE_DOMAINS:
        spec = deps.registry.get_domain(match.label)  # type: ignore[arg-type]
        if spec is not None and spec.default_l0_tool:
            tool_spec = deps.registry.get_tool(spec.default_l0_tool)
            if tool_spec is not None and tool_spec.action_kind == "read":
                args: dict[str, Any] = {}
                if match.label == "knowledge":
                    args = {"query": query, "mode": "naive", "top_k": 8}
                plan = ExecutionPlan(
                    tasks=[
                        TaskNode(
                            task_id="t1",
                            domain=spec.domain,
                            tool_name=tool_spec.name,
                            action_kind="read",
                            args=args,
                            semantic_query=query,
                            keywords=[],
                            depends_on=[],
                            rationale="L0 semantic fast-path",
                        )
                    ],
                    require_kb_grounding=spec.domain == "knowledge",
                    summary_goal=query[:200],
                )
                trace["tier"] = "L0"
                return {
                    "route_trace": trace,
                    "execution_plan": plan.model_dump(mode="json"),
                }
    return {"route_trace": trace}


def _after_l0(
    state: EnterpriseOfficeState,
) -> Literal["synthesize", "dag_execute", "l1_classify"]:
    if state.get("direct_reply_text"):
        return "synthesize"
    if state.get("execution_plan"):
        return "dag_execute"
    return "l1_classify"


async def _l1_classify(
    state: EnterpriseOfficeState, config: RunnableConfig
) -> dict[str, Any]:
    deps = _resolve_run_deps(config)
    query = state.get("user_query") or ""
    trace = dict(state.get("route_trace") or {})
    messages = list(state.get("messages") or [])
    summary, summarized_until = await maybe_roll_office_summary(
        deps.flash_model,
        messages,
        existing_summary=str(state.get("conversation_summary") or ""),
        summarized_until=int(state.get("summarized_until_count") or 0),
    )
    decision = await classify_l1(
        deps.flash_model,
        query,
        messages,
        deps.registry,
        summary=summary,
        working_memory=state.get("office_working_memory"),
    )
    trace["l1"] = decision.model_dump(mode="json")
    update: dict[str, Any] = {
        "route_trace": trace,
        "conversation_summary": summary,
        "summarized_until_count": summarized_until,
    }

    if decision.direct_reply_allowed and not decision.is_multi_intent:
        trace["tier"] = "L1_direct"
        return update

    if not should_escalate_to_l2(decision, deps.registry):
        plan = build_single_task_plan(decision, query)
        trace["tier"] = "L1"
        update["execution_plan"] = plan.model_dump(mode="json")
        return update
    return update


def _after_l1(
    state: EnterpriseOfficeState,
) -> Literal["synthesize", "dag_execute", "l2_plan"]:
    if (
        state.get("direct_reply_text")
        or (state.get("route_trace") or {}).get("tier") == "L1_direct"
    ):
        return "synthesize"
    if state.get("execution_plan"):
        return "dag_execute"
    return "l2_plan"


async def _l2_plan(
    state: EnterpriseOfficeState, config: RunnableConfig
) -> dict[str, Any]:
    deps = _resolve_run_deps(config)
    query = state.get("user_query") or ""
    trace = dict(state.get("route_trace") or {})
    report = state.get("critic_report") or {}
    is_replan = (
        report.get("status") == "needs_replan"
        and int(trace.get("replan_count") or 0) < _MAX_REPLAN_ROUNDS
    )
    trace["tier"] = "L2"
    if is_replan:
        trace["replan_count"] = int(trace.get("replan_count") or 0) + 1
    messages = list(state.get("messages") or [])
    plan = await plan_l2_dag(
        deps.control_model if deps.control_model is not None else deps.pro_model,
        query,
        messages,
        deps.registry,
        summary=str(state.get("conversation_summary") or ""),
        working_memory=state.get("office_working_memory"),
        existing_results=state.get("dag_results") if is_replan else None,
        missing_evidence=(report.get("missing_evidence") or []) if is_replan else None,
    )
    return {
        "route_trace": trace,
        "execution_plan": plan.model_dump(mode="json"),
    }


def _dag_tool_timeout(deps: OfficeRunDeps) -> float:
    if deps.run_budget is None:
        return 30.0
    remaining = deps.run_budget.soft_deadline_monotonic - time.monotonic()
    return max(1.0, min(30.0, remaining))


async def _dag_execute(
    state: EnterpriseOfficeState, config: RunnableConfig
) -> dict[str, Any]:
    deps = _resolve_run_deps(config)
    raw_plan = state.get("execution_plan")
    plan = ExecutionPlan.model_validate(raw_plan)
    output = await execute_dag(
        plan,
        deps.registry,
        context=deps.base_ctx,
        cache_store=deps.cache_store,
        tool_timeout_seconds=_dag_tool_timeout(deps),
    )
    projected = _project_tool_messages(output.executed_calls, id_prefix="dag")
    report = state.get("critic_report") or {}
    is_replan_exec = report.get("status") == "needs_replan"
    merged_results = (
        {**(state.get("dag_results") or {}), **output.results}
        if is_replan_exec
        else output.results
    )
    merged_writes = (
        list(state.get("pending_writes") or [])
        if is_replan_exec and not output.pending_writes
        else [w.model_dump(mode="json") for w in output.pending_writes]
    )
    prev_waves = list((state.get("route_trace") or {}).get("dag_waves") or [])
    update: dict[str, Any] = {
        "dag_results": merged_results,
        "pending_writes": merged_writes,
        "route_trace": {
            **(state.get("route_trace") or {}),
            "dag_waves": (prev_waves + output.waves)
            if is_replan_exec
            else output.waves,
        },
    }
    if projected:
        update["messages"] = projected
        update["office_working_memory"] = merge_office_working_memory(
            projected, state.get("office_working_memory")
        )
    return update


async def _critic_audit(
    state: EnterpriseOfficeState, config: RunnableConfig
) -> dict[str, Any]:
    deps = _resolve_run_deps(config)
    plan = ExecutionPlan.model_validate(state.get("execution_plan"))
    pending_writes = [
        PendingWriteAction.model_validate(w)
        for w in (state.get("pending_writes") or [])
    ]
    dag_output = DagExecutionOutput(
        results=dict(state.get("dag_results") or {}),
        pending_writes=pending_writes,
        waves=list((state.get("route_trace") or {}).get("dag_waves") or []),
    )
    trace = state.get("route_trace") or {}
    allow_replan = (
        trace.get("tier") == "L2"
        and int(trace.get("replan_count") or 0) < _MAX_REPLAN_ROUNDS
    )
    report = await audit_dag_results(
        plan,
        dag_output,
        deps.registry,
        control_model=deps.control_model,
        pro_model=deps.pro_model,
        allow_replan=allow_replan,
    )
    return {"critic_report": report.model_dump(mode="json")}


def _after_critic(
    state: EnterpriseOfficeState,
) -> Literal["clarify", "l2_plan", "hitl_gate", "synthesize"]:
    report = state.get("critic_report") or {}
    status = report.get("status")
    if status == "kb_blocked":
        return "synthesize"
    trace = state.get("route_trace") or {}
    if (
        status == "needs_clarification"
        and int(trace.get("clarify_count") or 0) < _MAX_CLARIFY_ROUNDS
    ):
        return "clarify"
    if (
        status == "needs_replan"
        and int(trace.get("replan_count") or 0) < _MAX_REPLAN_ROUNDS
    ):
        return "l2_plan"
    if state.get("pending_writes"):
        return "hitl_gate"
    return "synthesize"


async def _clarify(
    state: EnterpriseOfficeState, config: RunnableConfig
) -> dict[str, Any]:
    _resolve_run_deps(config)
    report = state.get("critic_report") or {}
    clar = report.get("clarification") or {}
    question = clar.get("question") or "请补充必要的操作参数后再继续。"
    options = list(clar.get("options") or [])
    target_field = str(clar.get("target_field") or "")
    hint_suffix = (
        "（请点击【修改参数 (Edit)】，在 selected_answer 字段中填写或复制上述候选值之一后提交）"
        if options
        else "（请点击【修改参数 (Edit)】，在 selected_answer 字段中补充缺失内容后提交）"
    )
    full_question = f"{question}{hint_suffix}"
    decision = interrupt(
        {
            "kind": "office_clarification",
            "message": full_question,
            "options": options,
            "target_field": target_field,
            "action_requests": [
                {
                    "name": "office_clarification",
                    "args": {
                        "question": full_question,
                        "options": options,
                        "selected_answer": "",
                        "target_field": target_field,
                    },
                }
            ],
            "review_configs": [
                {
                    "action_name": "office_clarification",
                    "allowed_decisions": ["approve", "edit", "reject"],
                }
            ],
        }
    )
    rejected, clarified_text = _parse_clarification_reply(decision)
    resumed_at = datetime.now(UTC).isoformat()
    resumed_epoch = time.time()
    trace = dict(state.get("route_trace") or {})
    trace["clarify_count"] = int(trace.get("clarify_count") or 0) + 1
    if rejected or not clarified_text:
        return {
            "route_trace": trace,
            "pending_writes": [],
            "direct_reply_text": "已取消信息补充，本次未执行任何写入操作。",
            "run_started_at": resumed_at,
            "run_started_epoch": resumed_epoch,
        }
    return {
        "route_trace": trace,
        "clarification_answer": clarified_text,
        "run_started_at": resumed_at,
        "run_started_epoch": resumed_epoch,
        "messages": [
            HumanMessage(
                content=f"[用户补充澄清 ({target_field or 'details'})]: {clarified_text}"
            )
        ],
    }


def _after_clarify(
    state: EnterpriseOfficeState,
) -> Literal["synthesize", "l2_plan"]:
    if state.get("direct_reply_text"):
        return "synthesize"
    return "l2_plan"


async def _hitl_gate(
    state: EnterpriseOfficeState, config: RunnableConfig
) -> dict[str, Any]:
    deps = _resolve_run_deps(config)
    writes = [
        PendingWriteAction.model_validate(w)
        for w in (state.get("pending_writes") or [])
    ]
    if not writes:
        return {"hitl_outcomes": []}

    report = state.get("critic_report") or {}
    conflicts = report.get("conflicts") or []
    conflict_note = (
        f"\n⚠️ Critic 检测到跨系统冲突：{json.dumps(conflicts, ensure_ascii=False)}"
        if conflicts
        else ""
    )

    resumed_at: str | None = None
    resumed_epoch: float | None = None
    if deps.access_policy == "full_access":
        decisions = [("approve", None) for _ in writes]
    else:
        payload = {
            "kind": "office_write_approval",
            "message": (
                f"以下 {len(writes)} 项办公写操作等待您的审批确认，批准后将真实更新业务数据："
                f"{conflict_note}"
            ),
            "action_requests": [{"name": w.tool_name, "args": w.args} for w in writes],
            "review_configs": [
                {
                    "action_name": w.tool_name,
                    "allowed_decisions": ["approve", "edit", "reject"],
                }
                for w in writes
            ],
        }
        raw_decision = interrupt(payload)
        decisions = _parse_hitl_decisions(raw_decision, len(writes))
        resumed_at = datetime.now(UTC).isoformat()
        resumed_epoch = time.time()

    executed_keys = dict(state.get("executed_idempotency_keys") or {})
    outcomes: list[dict[str, Any]] = []
    executed_write_calls: list[dict[str, Any]] = []
    for write, (dtype, edited_args) in zip(writes, decisions, strict=False):
        if dtype not in {"approve", "edit"}:
            outcomes.append(
                {
                    "task_id": write.task_id,
                    "tool_name": write.tool_name,
                    "decision": "reject" if dtype == "reject" else "invalid",
                    "status": "cancelled",
                }
            )
            continue

        final_args = (
            dict(edited_args)
            if (dtype == "edit" and edited_args is not None)
            else dict(write.args)
        )
        if write.idempotency_key in executed_keys:
            cached_result = executed_keys[write.idempotency_key]
            outcomes.append(
                {
                    "task_id": write.task_id,
                    "tool_name": write.tool_name,
                    "decision": dtype,
                    "status": "already_executed",
                    "result": cached_result,
                }
            )
            continue

        spec = deps.registry.get_tool(write.tool_name)
        if spec is None or spec.action_kind != "write":
            outcomes.append(
                {
                    "task_id": write.task_id,
                    "tool_name": write.tool_name,
                    "decision": dtype,
                    "status": "error",
                    "error": f"invalid_write_tool:{write.tool_name}",
                }
            )
            continue

        exec_ctx = {
            **deps.base_ctx,
            "idempotency_key": write.idempotency_key,
        }
        tool_started_at = datetime.now(UTC).isoformat()
        t0 = time.perf_counter()
        res = await spec.handler(final_args, exec_ctx)
        tool_duration_ms = max(1, round((time.perf_counter() - t0) * 1000))
        executed_keys[write.idempotency_key] = dict(res)
        executed_write_calls.append(
            {
                "task_id": write.task_id,
                "tool_name": write.tool_name,
                "args": final_args,
                "output": res,
                "started_at": tool_started_at,
                "duration_ms": tool_duration_ms,
            }
        )
        outcomes.append(
            {
                "task_id": write.task_id,
                "tool_name": write.tool_name,
                "decision": dtype,
                "status": res.get("status", "ok"),
                "result": res,
            }
        )
    projected_writes = _project_tool_messages(executed_write_calls, id_prefix="hitl")
    update: dict[str, Any] = {
        "hitl_outcomes": outcomes,
        "executed_idempotency_keys": executed_keys,
    }
    if resumed_at is not None and resumed_epoch is not None:
        update["run_started_at"] = resumed_at
        update["run_started_epoch"] = resumed_epoch
    if projected_writes:
        update["messages"] = projected_writes
        update["office_working_memory"] = merge_office_working_memory(
            projected_writes, state.get("office_working_memory")
        )
    return update


def _warn_if_state_bloated(state: Mapping[str, Any]) -> None:
    threshold = resolve_state_size_warn_bytes()
    if threshold <= 0:
        return
    try:
        total, top = measure_state_bytes(state)
    except Exception:
        return
    if total >= threshold:
        ranked = sorted(top.items(), key=lambda kv: kv[1], reverse=True)[:3]
        logger.warning(
            "enterprise_office state size %d bytes exceeded warn threshold %d (top keys=%s)",
            total,
            threshold,
            ranked,
        )


async def _synthesize(
    state: EnterpriseOfficeState, config: RunnableConfig
) -> dict[str, Any]:
    deps = _resolve_run_deps(config)
    _warn_if_state_bloated(state)
    started_at, elapsed_ms = _active_elapsed_ms(state)
    trace = dict(state.get("route_trace") or {}) if state.get("route_trace") else None
    direct_text = state.get("direct_reply_text")
    if direct_text:
        return {
            "messages": [
                _preserve_ai_message(
                    AIMessage(content=direct_text),
                    route_trace=trace,
                    started_at=started_at,
                    duration_ms=elapsed_ms,
                )
            ]
        }

    if (trace or {}).get("tier") == "L1_direct":
        direct_sys = SystemMessage(
            content=(
                "你是企业智能办公助手（Enterprise Office Assistant）。"
                "当前回合未调用外部业务工具，请严格根据历史对话消息中真实存在的上下文，简洁、准确地用简体中文直接回答用户问题。"
                "若问题涉及尚未检索的企业规章制度或实时业务数据，请如实说明未检索并引导查询，绝不编造。"
            )
        )
        history_msgs = build_office_model_messages(
            direct_sys,
            list(state.get("messages") or []),
            user_query=str(state.get("user_query") or ""),
            summary=str(state.get("conversation_summary") or ""),
            working_memory=state.get("office_working_memory"),
            max_recent=16,
        )
        reply_model = deps.flash_model or deps.pro_model
        if isinstance(reply_model, ResilientModelCaller):
            outcome = await reply_model.ainvoke_with_outcome(history_msgs)
            response = outcome.message
            if trace is not None:
                trace["model_resilience"] = {
                    "model_used": outcome.model_used,
                    "attempts": outcome.attempts,
                    "fallback_used": outcome.fallback_used,
                    "circuit_state": outcome.circuit_state,
                }
        else:
            response = await reply_model.ainvoke(history_msgs)
        _, final_ms = _active_elapsed_ms(state)
        return {
            "messages": [
                _preserve_ai_message(
                    response,
                    route_trace=trace,
                    started_at=started_at,
                    duration_ms=final_ms,
                )
            ]
        }

    report = state.get("critic_report") or {}
    if report.get("status") == "kb_blocked":
        reason = (
            report.get("kb_block_reason")
            or "知识库中未检索到有效制度依据，建议联系人工核实。"
        )
        non_kb_facts = {
            tid: out
            for tid, out in (state.get("dag_results") or {}).items()
            if out.get("domain") != "knowledge" and out.get("status") == "ok"
        }
        extra = (
            f"\n\n已查询到的业务数据参考（非制度依据）：\n```json\n{json.dumps(non_kb_facts, ensure_ascii=False, indent=2)[:2000]}\n```"
            if non_kb_facts
            else ""
        )
        return {
            "messages": [
                _preserve_ai_message(
                    AIMessage(content=f"{reason}{extra}"),
                    route_trace=trace,
                    started_at=started_at,
                    duration_ms=elapsed_ms,
                )
            ]
        }

    query = state.get("user_query") or ""
    evidence_text = _build_synthesis_evidence(state, report)
    prompt_text = f"用户原始需求：{query}\n\n协同执行证据与校验结果：\n{evidence_text}"
    if deps.synthesize_agent is not None:
        result = await deps.synthesize_agent.ainvoke(
            {"messages": [HumanMessage(content=prompt_text)]}
        )
        ai_msg = result["messages"][-1]
        _, final_ms = _active_elapsed_ms(state)
        return {
            "messages": [
                _preserve_ai_message(
                    ai_msg,
                    route_trace=trace,
                    started_at=started_at,
                    duration_ms=final_ms,
                )
            ]
        }

    synth_msgs = build_office_model_messages(
        SystemMessage(content=_SYNTHESIS_SYSTEM_PROMPT),
        [],
        user_query=prompt_text,
        summary=str(state.get("conversation_summary") or ""),
        working_memory=state.get("office_working_memory"),
    )
    if isinstance(deps.pro_model, ResilientModelCaller):
        outcome = await deps.pro_model.ainvoke_with_outcome(synth_msgs)
        response = outcome.message
        if trace is not None:
            trace["model_resilience"] = {
                "model_used": outcome.model_used,
                "attempts": outcome.attempts,
                "fallback_used": outcome.fallback_used,
                "circuit_state": outcome.circuit_state,
            }
    else:
        response = await deps.pro_model.ainvoke(synth_msgs)
    _, final_ms = _active_elapsed_ms(state)
    return {
        "messages": [
            _preserve_ai_message(
                response,
                route_trace=trace,
                started_at=started_at,
                duration_ms=final_ms,
            )
        ]
    }


def _compile_static_office_graph() -> CompiledStateGraph:
    """Compile the fixed 9-node enterprise_office StateGraph topology once per process."""
    graph = StateGraph(EnterpriseOfficeState, context_schema=RuntimeContext)
    for name, fn in (
        ("prepare", _prepare),
        ("l0_route", _l0_route),
        ("l1_classify", _l1_classify),
        ("l2_plan", _l2_plan),
        ("dag_execute", _dag_execute),
        ("critic_audit", _critic_audit),
        ("clarify", _clarify),
        ("hitl_gate", _hitl_gate),
        ("synthesize", _synthesize),
    ):
        graph.add_node(name, fn)

    graph.add_edge(START, "prepare")
    graph.add_edge("prepare", "l0_route")
    graph.add_conditional_edges(
        "l0_route",
        _after_l0,
        {
            "synthesize": "synthesize",
            "dag_execute": "dag_execute",
            "l1_classify": "l1_classify",
        },
    )
    graph.add_conditional_edges(
        "l1_classify",
        _after_l1,
        {
            "synthesize": "synthesize",
            "dag_execute": "dag_execute",
            "l2_plan": "l2_plan",
        },
    )
    graph.add_edge("l2_plan", "dag_execute")
    graph.add_edge("dag_execute", "critic_audit")
    graph.add_conditional_edges(
        "critic_audit",
        _after_critic,
        {
            "clarify": "clarify",
            "l2_plan": "l2_plan",
            "hitl_gate": "hitl_gate",
            "synthesize": "synthesize",
        },
    )
    graph.add_conditional_edges(
        "clarify",
        _after_clarify,
        {
            "synthesize": "synthesize",
            "l2_plan": "l2_plan",
        },
    )
    graph.add_edge("hitl_gate", "synthesize")
    graph.add_edge("synthesize", END)
    return graph.compile(name="enterprise_office_assistant")


STATIC_OFFICE_GRAPH: CompiledStateGraph = _compile_static_office_graph()


def _wrap_caller(candidate: Any) -> Any:
    if candidate is None or isinstance(candidate, ResilientModelCaller):
        return candidate
    return ResilientModelCaller(primary_model=candidate)


def build_office_graph(
    *,
    registry: DomainRegistry | None = None,
    semantic_router: SemanticRouter | None = None,
    flash_model: Any = None,
    pro_model: Any = None,
    control_model: Any = None,
    synthesize_agent: Any = None,
    cache_store: InMemoryToolCacheStore | None = None,
    tool_context: Mapping[str, Any] | None = None,
    access_policy: str = "review",
    run_budget: RunBudget | None = None,
    probe_only: bool = False,
) -> CompiledStateGraph:
    """Bind per-run dependencies onto the statically compiled enterprise office StateGraph."""
    if probe_only:
        return STATIC_OFFICE_GRAPH
    active_registry = registry or DomainRegistry()
    active_router = semantic_router or SemanticRouter(build_l0_routes(active_registry))
    active_cache = cache_store or InMemoryToolCacheStore()
    return _OFFICE_DEPS_STORE.bind(
        STATIC_OFFICE_GRAPH,
        OfficeRunDeps(
            registry=active_registry,
            semantic_router=active_router,
            flash_model=_wrap_caller(flash_model),
            pro_model=_wrap_caller(pro_model),
            control_model=_wrap_caller(control_model),
            synthesize_agent=synthesize_agent,
            cache_store=active_cache,
            base_ctx=dict(tool_context or {}),
            access_policy=access_policy,
            run_budget=run_budget,
        ),
    )

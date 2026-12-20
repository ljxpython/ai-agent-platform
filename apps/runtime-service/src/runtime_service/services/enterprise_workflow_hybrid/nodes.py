"""Atomic LangGraph node functions (every node <= 40 lines)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from langgraph.types import interrupt

from runtime_service.middlewares.state_size_alert import (
    measure_state_bytes,
    resolve_state_size_warn_bytes,
)
from runtime_service.middlewares.working_memory import (
    is_real_human_message,
    message_text,
)
from runtime_service.observability.logging import log_context_metric
from runtime_service.runtime import (
    build_clarification_interrupt_payload,
    build_hitl_interrupt_payload,
    build_reply_ai_message,
)
from runtime_service.services.enterprise_workflow_hybrid.critic import (
    audit_hybrid_execution,
)
from runtime_service.services.enterprise_workflow_hybrid.dag_executor import (
    execute_hybrid_dag,
)
from runtime_service.services.enterprise_workflow_hybrid.evidence import (
    bounded_json_dump,
    project_evidence_messages,
)
from runtime_service.services.enterprise_workflow_hybrid.hitl_parser import (
    apply_hitl_decisions,
    parse_clarification_resume,
    parse_hitl_decisions,
)
from runtime_service.services.enterprise_workflow_hybrid.planner import build_l2_plan
from runtime_service.services.enterprise_workflow_hybrid.prompts import SYSTEM_PROMPT
from runtime_service.services.enterprise_workflow_hybrid.router import (
    classify_l1,
    try_l0_route,
)
from runtime_service.services.enterprise_workflow_hybrid.schemas import (
    EnterpriseHybridState,
    ExecutionPlan,
)
from runtime_service.services.enterprise_workflow_hybrid.working_memory import (
    format_working_memory_block,
    maybe_roll_summary,
    refresh_working_memory,
)


def make_nodes(
    resolve_deps: Callable[[RunnableConfig], Any],
) -> dict[str, Callable[..., Any]]:
    """Build all 9 lean node coroutines bound to the StaticRunDepsStore resolver."""

    async def prepare(
        state: EnterpriseHybridState, config: RunnableConfig
    ) -> dict[str, Any]:
        deps = resolve_deps(config)
        messages = list(state.get("messages") or [])
        humans = [m for m in messages if is_real_human_message(m)]
        query = message_text(humans[-1]).strip() if humans else ""
        wm = refresh_working_memory(messages, state.get("working_memory"))
        rolled = await maybe_roll_summary(
            messages, state.get("rolling_summary"), deps.flash_caller
        )
        return {
            "user_query": query,
            "working_memory": wm,
            "rolling_summary": rolled,
            "clarification_answer": None,
            "clarification_count": 0,
            "l0_direct_answer": None,
            "l1_direct_reply": None,
            "execution_plan": None,
            "dag_results": {},
            "pending_writes": [],
            "critic_report": None,
            "hitl_outcomes": [],
            "replan_count": 0,
            "status": "running",
        }

    async def l0_route(state: EnterpriseHybridState) -> dict[str, Any]:
        answer = try_l0_route(state.get("user_query") or "")
        if answer is None:
            return {"route_tier": "L1", "l0_direct_answer": None}
        return {"route_tier": "L0", "l0_direct_answer": answer}

    async def l1_classify(
        state: EnterpriseHybridState, config: RunnableConfig
    ) -> dict[str, Any]:
        deps = resolve_deps(config)
        decision = await classify_l1(
            query=state.get("user_query") or "",
            registry=deps.registry,
            working_memory=state.get("working_memory"),
            rolling_summary=state.get("rolling_summary"),
            flash_caller=deps.flash_caller,
        )
        return {
            "route_tier": decision.tier,
            "intent_domains": list(decision.intent_domains),
            "require_kb_grounding": decision.require_kb_grounding,
            "l1_direct_reply": decision.direct_reply,
        }

    async def l2_plan(
        state: EnterpriseHybridState, config: RunnableConfig
    ) -> dict[str, Any]:
        deps = resolve_deps(config)
        plan = await build_l2_plan(
            query=state.get("user_query") or "",
            intent_domains=state.get("intent_domains") or [],  # type: ignore[arg-type]
            clarification_answer=state.get("clarification_answer"),
            working_memory=state.get("working_memory"),
            rolling_summary=state.get("rolling_summary"),
            registry=deps.registry,
            flash_caller=deps.flash_caller,
        )
        return {
            "execution_plan": plan.model_dump(mode="json"),
            "dag_results": {},
            "pending_writes": [],
        }

    async def dag_execute(
        state: EnterpriseHybridState, config: RunnableConfig
    ) -> dict[str, Any]:
        deps = resolve_deps(config)
        plan = ExecutionPlan.model_validate(state["execution_plan"])
        results, writes = await execute_hybrid_dag(
            plan=plan,
            registry=deps.registry,
            deps=deps,
            parent_config=config,
            existing_results=state.get("dag_results"),
        )
        dag_msgs = project_evidence_messages(results, None, state.get("messages") or [])
        return {
            "dag_results": results,
            "pending_writes": [w.model_dump(mode="json") for w in writes],
            "messages": dag_msgs,
        }

    async def critic_audit(state: EnterpriseHybridState) -> dict[str, Any]:
        report = audit_hybrid_execution(
            dag_results=state.get("dag_results") or {},
            pending_writes=state.get("pending_writes") or [],
            require_kb_grounding=bool(state.get("require_kb_grounding")),
            replan_count=int(state.get("replan_count") or 0),
            clarification_count=int(state.get("clarification_count") or 0),
        )
        next_status = (
            "kb_blocked"
            if report.verdict == "kb_blocked"
            else str(state.get("status") or "running")
        )
        return {"critic_report": report.model_dump(mode="json"), "status": next_status}

    async def clarify(state: EnterpriseHybridState) -> dict[str, Any]:
        req = (state.get("critic_report") or {}).get("clarification") or {}
        prompt = str(req.get("prompt") or "请确认所需参数。")
        options = [str(opt) for opt in (req.get("options") or []) if str(opt).strip()]
        answer = interrupt(
            build_clarification_interrupt_payload(
                question=prompt,
                options=options,
                extra={"source_task_ids": req.get("source_task_ids") or []},
            )
        )
        return {
            "clarification_answer": parse_clarification_resume(answer),
            "clarification_count": int(state.get("clarification_count") or 0) + 1,
        }

    async def hitl_gate(
        state: EnterpriseHybridState, config: RunnableConfig
    ) -> dict[str, Any]:
        deps = resolve_deps(config)
        pending = list(state.get("pending_writes") or [])
        if not pending:
            return {"hitl_outcomes": []}
        conflicts = (state.get("critic_report") or {}).get("conflicts") or []
        conflict_note = (
            f"（检测到 {len(conflicts)} 条风险冲突提醒，请核对后再批准）"
            if conflicts
            else ""
        )
        resume_payload = interrupt(
            build_hitl_interrupt_payload(
                pending_actions=pending,
                message=f"以下 {len(pending)} 项工作流写操作等待审批，确认后将幂等执行：{conflict_note}",
                extra={"pending_writes": pending, "conflicts": conflicts},
            )
        )
        decisions = parse_hitl_decisions(resume_payload, len(pending))
        outcomes, newly_exec = await apply_hitl_decisions(
            pending_writes=pending,
            decisions=decisions,
            registry=deps.registry,
            backend=deps.backend,
            executed_keys=state.get("executed_idempotency_keys") or [],
            tenant_id=deps.principal.tenant_id,
            project_id=deps.principal.project_id,
        )
        existing = list(state.get("executed_idempotency_keys") or [])
        outcome_dicts = [o.model_dump(mode="json") for o in outcomes]
        hitl_msgs = project_evidence_messages(
            None, outcome_dicts, state.get("messages") or []
        )
        return {
            "hitl_outcomes": outcome_dicts,
            "executed_idempotency_keys": [*existing, *newly_exec],
            "messages": hitl_msgs,
        }

    async def synthesize(
        state: EnterpriseHybridState, config: RunnableConfig
    ) -> dict[str, Any]:
        deps = resolve_deps(config)
        tier = state.get("route_tier")
        if tier == "L0" and state.get("l0_direct_answer"):
            return {
                "messages": [AIMessage(content=str(state["l0_direct_answer"]))],
                "status": "completed",
            }
        if tier == "L1" and state.get("l1_direct_reply"):
            return {
                "messages": [AIMessage(content=str(state["l1_direct_reply"]))],
                "status": "completed",
            }
        _check_state_size(state)
        evidence_msgs = project_evidence_messages(
            state.get("dag_results"),
            state.get("hitl_outcomes"),
            state.get("messages") or [],
        )
        memory_block = format_working_memory_block(
            state.get("working_memory"), state.get("rolling_summary")
        )
        summary_input = bounded_json_dump(
            {
                "query": state.get("user_query"),
                "critic_report": state.get("critic_report"),
                "dag_results": state.get("dag_results"),
                "hitl_outcomes": state.get("hitl_outcomes"),
                "memory": memory_block,
            }
        )
        caller = deps.pro_caller or deps.flash_caller
        outcome = await caller.ainvoke_with_outcome(
            [SystemMessage(content=SYSTEM_PROMPT), HumanMessage(content=summary_input)]
        )
        reply_msg = build_reply_ai_message(
            outcome.message,
            content_text=message_text(outcome.message),
            fallback_text="已完成核查与处理，请查看上方工具执行证据。",
        )
        return {
            "messages": [*evidence_msgs, reply_msg],
            "status": str(state.get("status") or "completed"),
        }

    return {
        "prepare": prepare,
        "l0_route": l0_route,
        "l1_classify": l1_classify,
        "l2_plan": l2_plan,
        "dag_execute": dag_execute,
        "critic_audit": critic_audit,
        "clarify": clarify,
        "hitl_gate": hitl_gate,
        "synthesize": synthesize,
    }


def _check_state_size(state: EnterpriseHybridState) -> None:
    try:
        total, top_keys = measure_state_bytes(state)
        threshold = resolve_state_size_warn_bytes()
        if threshold > 0 and total > threshold:
            log_context_metric(
                {
                    "event": "runtime.state_size.warn",
                    "graph_key": "enterprise_workflow_hybrid",
                    "total_bytes": total,
                    "threshold_bytes": threshold,
                    "top_keys": top_keys,
                }
            )
    except Exception:
        return

"""Bounded read-only Sub-Agent runner inside StateGraph waves."""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from collections.abc import Mapping, Sequence
from typing import Any

from langchain.agents import create_agent
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import StructuredTool
from langgraph.errors import GraphBubbleUp

from runtime_service.errors import (
    TokenBudgetExceededError,
    TokenBudgetUnverifiableError,
)
from runtime_service.middlewares import (
    ExecutionBudgetMiddleware,
    PiiRedactionMiddleware,
    ReadOnlyToolCacheMiddleware,
    SoftToolCallBudgetMiddleware,
    StructuredOutputGuardMiddleware,
    ToolOutputPruningMiddleware,
    ToolTimeoutMiddleware,
    build_loop_detection_middlewares,
    build_model_resilience_middlewares,
)
from runtime_service.middlewares.structured_output_guard import SchemaAdapter
from runtime_service.middlewares.working_memory import message_text
from runtime_service.runtime import (
    CUSTOM_GRAPH_INTERNAL_TAGS,
    emit_subagent_progress,
    extract_subagent_steps,
    normalize_evidence_sources,
    stream_subagent_with_progress,
)
from runtime_service.runtime.run_budget import RUN_BUDGET_KEY, RunBudget
from runtime_service.services.enterprise_workflow_hybrid.domain_registry import (
    DomainToolSpec,
    HybridDomainRegistry,
    SubAgentSpec,
)
from runtime_service.services.enterprise_workflow_hybrid.evidence import (
    bounded_json_dump,
)
from runtime_service.services.enterprise_workflow_hybrid.schemas import (
    HybridDomain,
    PendingWriteAction,
    ProposedWriteAction,
    SubAgentResult,
)

HYBRID_DEP_CONFIG_KEY = "_hybrid_dep_key"
DEFAULT_SUBAGENT_TIMEOUT_SECONDS = 75.0
MAX_SUBAGENT_TIMEOUT_SECONDS = 90.0
MIN_SUBAGENT_TIMEOUT_SECONDS = 2.0
OUTER_TAIL_RESERVE_SECONDS = 5.0
SINGLE_SUBAGENT_TOOL_MAX_CHARS = 12_000

_RESULT_ADAPTER = SchemaAdapter(SubAgentResult)


def build_sanitized_child_config(
    parent_config: RunnableConfig | None, domain: HybridDomain
) -> RunnableConfig:
    """Copy billing/tracing callbacks while stripping parent dep/run-budget keys."""
    cfg = parent_config or {}
    parent_conf = cfg.get("configurable") or {}
    sanitized_conf = (
        {
            k: v
            for k, v in parent_conf.items()
            if k not in {HYBRID_DEP_CONFIG_KEY, RUN_BUDGET_KEY}
        }
        if isinstance(parent_conf, Mapping)
        else {}
    )
    parent_tags = [str(tag) for tag in (cfg.get("tags") or ()) if tag]
    child_tags = [
        *parent_tags,
        "subagent",
        f"domain:{domain}",
        *CUSTOM_GRAPH_INTERNAL_TAGS,
    ]
    child: RunnableConfig = {
        "callbacks": cfg.get("callbacks"),
        "metadata": dict(cfg.get("metadata") or {}),
        "tags": list(dict.fromkeys(child_tags)),
        "run_name": f"subagent:{domain}",
        "configurable": sanitized_conf,
    }
    return {k: v for k, v in child.items() if v is not None}


def compute_subagent_timeout(
    run_budget: RunBudget | None, *, now_monotonic: float | None = None
) -> float:
    """Clamp Sub-Agent wall-clock budget while keeping >= 5s reserve for outer tail nodes."""
    if run_budget is None:
        return DEFAULT_SUBAGENT_TIMEOUT_SECONDS
    now = time.monotonic() if now_monotonic is None else now_monotonic
    remaining = run_budget.soft_deadline_monotonic - now
    if remaining <= 0:
        return MIN_SUBAGENT_TIMEOUT_SECONDS
    return min(
        MAX_SUBAGENT_TIMEOUT_SECONDS,
        max(MIN_SUBAGENT_TIMEOUT_SECONDS, remaining - OUTER_TAIL_RESERVE_SECONDS),
    )


def compute_idempotency_key(thread_id: str, plan_fingerprint: str, suffix: str) -> str:
    """Derive a deterministic key so HITL retries and resumes never double-write."""
    digest = hashlib.sha256(
        f"{thread_id}|{plan_fingerprint}|{suffix}".encode()
    ).hexdigest()
    return f"hyb_{digest[:28]}"


def _fallback_subagent_result(
    domain: HybridDomain, raw_text: str, errors: list[dict[str, str]]
) -> SubAgentResult:
    detail = "; ".join(f"{e.get('loc', '')}: {e.get('msg', '')}" for e in errors)[:220]
    snippet = (raw_text or "").strip()[:300]
    return SubAgentResult(
        status="error",
        summary=f"[{domain}] Sub-Agent 输出结构化校验失败，已降级返回。",
        error_detail=detail or snippet or "structured_output_validation_failed",
    )


def _wrap_subagent_read_tool(spec: DomainToolSpec, backend: Any) -> StructuredTool:
    async def _invoke(**kwargs: Any) -> str:
        validated = spec.input_model.model_validate(kwargs).model_dump()
        raw = spec.handler(validated, backend)
        if asyncio.iscoroutine(raw):
            raw = await raw
        dumped = bounded_json_dump(raw, max_bytes=SINGLE_SUBAGENT_TOOL_MAX_CHARS)
        return dumped[:SINGLE_SUBAGENT_TOOL_MAX_CHARS]

    return StructuredTool.from_function(
        coroutine=_invoke,
        name=spec.name,
        description=spec.description,
        args_schema=spec.input_model,
    )


_normalize_subagent_sources = normalize_evidence_sources
_extract_subagent_steps = extract_subagent_steps


def validate_pending_writes(
    *,
    domain: HybridDomain,
    task_id: str,
    plan_fingerprint: str,
    thread_id: str,
    subagent_spec: SubAgentSpec,
    proposed: Sequence[ProposedWriteAction],
    registry: HybridDomainRegistry,
    trusted_applicant_emp_id: str | None = None,
) -> tuple[list[PendingWriteAction], list[str]]:
    """Verify Sub-Agent write proposals against domain whitelist & trusted context."""
    accepted: list[PendingWriteAction] = []
    rejected_notes: list[str] = []
    allowed_set = set(subagent_spec.allowed_write_tools)

    for idx, item in enumerate(proposed):
        if item.domain != domain or item.tool_name not in allowed_set:
            rejected_notes.append(f"拦截越权写提案: {item.domain}.{item.tool_name}")
            continue
        write_spec = registry.get_write_tool(domain, item.tool_name)
        if write_spec is None:
            rejected_notes.append(f"未注册写工具: {item.tool_name}")
            continue
        normalized_args = dict(item.args)
        if (
            trusted_applicant_emp_id
            and "applicant_emp_id" in write_spec.input_model.model_fields
        ):
            normalized_args.setdefault("applicant_emp_id", trusted_applicant_emp_id)
        accepted.append(
            PendingWriteAction(
                task_id=task_id,
                domain=domain,
                tool_name=item.tool_name,
                args=normalized_args,
                rationale=item.rationale,
                risk_level=write_spec.risk_level,
                idempotency_key=compute_idempotency_key(
                    thread_id, plan_fingerprint, f"{task_id}:{idx}:{item.tool_name}"
                ),
                source="subagent",
            )
        )
    return accepted, rejected_notes


_invoke_subagent_with_progress = stream_subagent_with_progress


async def run_subagent_task(
    *,
    task_id: str,
    subagent_spec: SubAgentSpec,
    task_args: Mapping[str, Any],
    goal: str,
    plan_fingerprint: str,
    deps: Any,
    registry: HybridDomainRegistry,
    parent_config: RunnableConfig | None,
) -> tuple[SubAgentResult, list[PendingWriteAction], list[dict[str, Any]], list[str]]:
    """Execute one bounded read-only Sub-Agent inside the outer DAG wave."""
    read_tool_objs = [
        _wrap_subagent_read_tool(spec, deps.backend)
        for spec in subagent_spec.read_tools
    ]
    read_tool_names = [spec.name for spec in subagent_spec.read_tools]
    tenant_id = getattr(getattr(deps, "principal", None), "tenant_id", "local-tenant")
    project_id = getattr(
        getattr(deps, "principal", None), "project_id", "local-project"
    )

    middlewares: list[Any] = [
        *build_model_resilience_middlewares(
            policy=deps.bundle_policy,
            fallback_model=deps.flash_fallback_base,
            primary_model_id=deps.flash_model_id,
            retry_metadata=deps.retry_metadata,
            error_metadata={
                "graph_id": "enterprise_workflow_hybrid",
                "domain": subagent_spec.domain,
            },
            delegated=True,
            scope="subagent",
            circuit_breaker=deps.circuit_breaker,
        ),
        *build_loop_detection_middlewares(
            read_tool_names,
            scope="subagent",
            graph_key="enterprise_workflow_hybrid",
        ),
        ExecutionBudgetMiddleware(
            run_limit=subagent_spec.max_model_calls,
            warning_calls=2,
            exit_behavior="end",
            scope="subagent",
            graph_key="enterprise_workflow_hybrid",
        ),
        SoftToolCallBudgetMiddleware(
            run_limit=subagent_spec.max_tool_calls,
            warning_calls=2,
            scope="subagent",
            graph_key="enterprise_workflow_hybrid",
        ),
        ToolOutputPruningMiddleware(),
        ReadOnlyToolCacheMiddleware(
            allowed_tools=read_tool_names,
            tenant_id=tenant_id,
            project_id=project_id,
            store=deps.cache_store,
            graph_key="enterprise_workflow_hybrid",
        ),
        ToolTimeoutMiddleware(budget=deps.run_budget),
    ]
    if deps.pii_config is not None:
        middlewares.append(PiiRedactionMiddleware(deps.pii_config))
    middlewares.append(
        StructuredOutputGuardMiddleware(
            SubAgentResult,
            max_repairs=2,
            fallback_factory=lambda raw, errs: _fallback_subagent_result(
                subagent_spec.domain, raw, errs
            ),
            graph_key="enterprise_workflow_hybrid",
        )
    )

    sub_agent = create_agent(
        model=deps.flash_base_model,
        tools=read_tool_objs,
        middleware=middlewares,
        system_prompt=subagent_spec.system_prompt,
        name=f"subagent_{subagent_spec.domain}",
    )
    child_config = build_sanitized_child_config(parent_config, subagent_spec.domain)
    run_id = (
        str(((parent_config or {}).get("metadata") or {}).get("run_id") or "") or None
    )
    sub_prompt = (
        f"任务ID：{task_id}\n"
        f"整体目标：{goal}\n"
        f"入口参数：{json.dumps(dict(task_args), ensure_ascii=False)}\n"
        f"可提议写工具白名单：{', '.join(subagent_spec.allowed_write_tools) or '无'}\n"
        "请只调用只读工具核查事实，最终仅返回符合 SubAgentResult 结构的 JSON。"
    )
    timeout_s = compute_subagent_timeout(deps.run_budget)
    started_at = time.monotonic()
    emit_subagent_progress(
        task_id=task_id,
        domain=subagent_spec.domain,
        tool_name=subagent_spec.entry_tool_name,
        status="started",
        run_id=run_id,
        summary=f"正在启动只读子代理 {subagent_spec.entry_tool_name}...",
    )

    try:
        async with asyncio.timeout(timeout_s):
            output = await _invoke_subagent_with_progress(
                sub_agent=sub_agent,
                sub_prompt=sub_prompt,
                child_config=child_config,
                task_id=task_id,
                domain=subagent_spec.domain,
                entry_tool_name=subagent_spec.entry_tool_name,
                run_id=run_id,
            )
    except (
        asyncio.CancelledError,
        GraphBubbleUp,
        TokenBudgetExceededError,
        TokenBudgetUnverifiableError,
    ):
        raise
    except TimeoutError:
        dur_ms = int((time.monotonic() - started_at) * 1000)
        msg = f"[{subagent_spec.domain}] Sub-Agent 探测超时（>{timeout_s:.1f}s）。"
        emit_subagent_progress(
            task_id=task_id,
            domain=subagent_spec.domain,
            tool_name=subagent_spec.entry_tool_name,
            status="error",
            run_id=run_id,
            summary=msg,
            duration_ms=dur_ms,
        )
        return (
            SubAgentResult(
                status="error",
                summary=msg,
                error_detail=f"subagent_timeout:{timeout_s:.1f}s",
            ),
            [],
            [],
            [],
        )
    except Exception as exc:
        dur_ms = int((time.monotonic() - started_at) * 1000)
        emit_subagent_progress(
            task_id=task_id,
            domain=subagent_spec.domain,
            tool_name=subagent_spec.entry_tool_name,
            status="error",
            run_id=run_id,
            summary=str(exc)[:180],
            duration_ms=dur_ms,
        )
        return (
            SubAgentResult(
                status="error",
                summary=f"[{subagent_spec.domain}] Sub-Agent 执行异常。",
                error_detail=str(exc)[:280],
            ),
            [],
            [],
            [],
        )

    out_messages = (
        list(output.get("messages") or []) if isinstance(output, Mapping) else []
    )
    steps = _extract_subagent_steps(out_messages)
    last_ai = next(
        (m for m in reversed(out_messages) if isinstance(m, AIMessage)), None
    )
    raw_content = message_text(last_ai) if last_ai is not None else ""
    dur_ms = int((time.monotonic() - started_at) * 1000)

    try:
        result = _RESULT_ADAPTER.validate(raw_content)
    except Exception as exc:
        emit_subagent_progress(
            task_id=task_id,
            domain=subagent_spec.domain,
            tool_name=subagent_spec.entry_tool_name,
            status="error",
            run_id=run_id,
            summary=f"未返回合法 SubAgentResult: {str(exc)[:140]}",
            duration_ms=dur_ms,
        )
        return (
            SubAgentResult(
                status="error",
                summary=f"[{subagent_spec.domain}] 未返回合法 SubAgentResult。",
                error_detail=str(exc)[:280],
            ),
            [],
            steps,
            [],
        )

    if result.sources:
        result = result.model_copy(
            update={
                "sources": _normalize_subagent_sources(
                    result.sources, facts=result.facts, steps=steps
                )
            }
        )

    emit_subagent_progress(
        task_id=task_id,
        domain=subagent_spec.domain,
        tool_name=subagent_spec.entry_tool_name,
        status="error" if result.status == "error" else "completed",
        run_id=run_id,
        summary=result.summary[:160],
        duration_ms=dur_ms,
    )

    accepted_writes, blocked_notes = validate_pending_writes(
        domain=subagent_spec.domain,
        task_id=task_id,
        plan_fingerprint=plan_fingerprint,
        thread_id=deps.thread_id,
        subagent_spec=subagent_spec,
        proposed=result.pending_writes,
        registry=registry,
    )
    return result, accepted_writes, steps, blocked_notes

"""Hybrid DAG wave executor running direct read tools and read-only Sub-Agents concurrently."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from collections.abc import Mapping
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.errors import GraphBubbleUp

from runtime_service.errors import (
    TokenBudgetExceededError,
    TokenBudgetUnverifiableError,
)
from runtime_service.middlewares.tool_cache import (
    InMemoryToolCacheStore,
    _CacheEntry,
)
from runtime_service.services.enterprise_workflow_hybrid.domain_registry import (
    DomainToolSpec,
    HybridDomainRegistry,
    SubAgentSpec,
)
from runtime_service.services.enterprise_workflow_hybrid.planner import (
    topological_waves,
)
from runtime_service.services.enterprise_workflow_hybrid.schemas import (
    ExecutionPlan,
    PendingWriteAction,
    TaskNode,
)
from runtime_service.services.enterprise_workflow_hybrid.subagent_runner import (
    compute_idempotency_key,
    run_subagent_task,
)

MAX_WAVE_CONCURRENCY = 4
_PLACEHOLDER_TOKEN_RE = re.compile(r"\$\{([a-zA-Z0-9_]+)\.([a-zA-Z0-9_.]+)\}")


def _fingerprint_plan(plan: ExecutionPlan) -> str:
    raw = json.dumps(plan.model_dump(mode="json"), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _lookup_path(root: Any, path: str) -> tuple[bool, Any]:
    cur = root
    for segment in path.split("."):
        if isinstance(cur, Mapping) and segment in cur:
            cur = cur[segment]
        elif isinstance(cur, list) and segment.isdigit() and int(segment) < len(cur):
            cur = cur[int(segment)]
        else:
            return False, None
    return True, cur


def resolve_task_args(
    args: Mapping[str, Any], dag_results: Mapping[str, Mapping[str, Any]]
) -> tuple[dict[str, Any], list[str]]:
    """Resolve ${task_id.path} references from completed upstream task records."""
    unresolved: list[str] = []

    def _resolve_val(value: Any) -> Any:
        if isinstance(value, str):
            full_match = _PLACEHOLDER_TOKEN_RE.fullmatch(value.strip())
            if full_match:
                tid, path = full_match.groups()
                found, resolved = _lookup_path(dag_results.get(tid, {}), path)
                if not found:
                    unresolved.append(value)
                    return value
                return resolved

            def _sub(match: re.Match[str]) -> str:
                tid, path = match.groups()
                found, resolved = _lookup_path(dag_results.get(tid, {}), path)
                if not found:
                    unresolved.append(match.group(0))
                    return match.group(0)
                return str(resolved)

            return _PLACEHOLDER_TOKEN_RE.sub(_sub, value)
        if isinstance(value, Mapping):
            return {str(k): _resolve_val(v) for k, v in value.items()}
        if isinstance(value, list):
            return [_resolve_val(item) for item in value]
        return value

    return {str(k): _resolve_val(v) for k, v in args.items()}, unresolved


def _cache_key(
    tool_name: str,
    args: Mapping[str, Any],
    tenant_id: str,
    project_id: str,
    thread_id: str,
) -> str:
    payload = json.dumps(
        {
            "tool": tool_name,
            "args": args,
            "t": tenant_id,
            "p": project_id,
            "th": thread_id,
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


async def _execute_direct_read(
    task: TaskNode,
    spec: DomainToolSpec,
    resolved_args: dict[str, Any],
    deps: Any,
) -> dict[str, Any]:
    validated = spec.input_model.model_validate(resolved_args).model_dump()
    cache_store: InMemoryToolCacheStore | None = getattr(deps, "cache_store", None)
    tenant_id = getattr(getattr(deps, "principal", None), "tenant_id", "local-tenant")
    project_id = getattr(
        getattr(deps, "principal", None), "project_id", "local-project"
    )
    thread_id = getattr(deps, "thread_id", "local-thread")
    c_key = _cache_key(spec.name, validated, tenant_id, project_id, thread_id)

    if cache_store is not None and spec.cacheable:
        cached = cache_store.get(c_key)
        if cached is not None:
            record = dict(cached.content)
            record["cache_hit"] = True
            return record

    try:
        raw = spec.handler(validated, deps.backend)
        if asyncio.iscoroutine(raw):
            raw = await raw
    except (
        asyncio.CancelledError,
        GraphBubbleUp,
        TokenBudgetExceededError,
        TokenBudgetUnverifiableError,
    ):
        raise
    except Exception as exc:
        return {
            "task_id": task.task_id,
            "domain": task.domain,
            "tool_name": task.tool_name,
            "mode": "direct",
            "status": "error",
            "message": f"直连工具 {task.tool_name} 执行异常。",
            "error_detail": str(exc)[:280],
            "data": {},
        }

    data = dict(raw) if isinstance(raw, Mapping) else {"result": raw}
    record = {
        "task_id": task.task_id,
        "domain": task.domain,
        "tool_name": task.tool_name,
        "mode": "direct",
        "status": str(data.get("status") or "ok"),
        "message": str(data.get("message") or data.get("summary") or ""),
        "data": data,
        "sources": list(data.get("sources") or []),
        "error_detail": data.get("error_detail"),
    }
    if cache_store is not None and spec.cacheable and record["status"] != "error":
        cache_store.set(
            c_key,
            _CacheEntry(
                content=record,
                artifact=None,
                additional_kwargs={},
                expires_at=cache_store.clock() + 60.0,
            ),
        )
    return record


async def execute_hybrid_dag(
    *,
    plan: ExecutionPlan,
    registry: HybridDomainRegistry,
    deps: Any,
    parent_config: RunnableConfig | None,
    existing_results: Mapping[str, Mapping[str, Any]] | None = None,
) -> tuple[dict[str, dict[str, Any]], list[PendingWriteAction]]:
    """Run DAG waves: concurrent direct reads + Sub-Agents, queue write actions for HITL."""
    waves = topological_waves(plan.tasks)
    plan_fp = _fingerprint_plan(plan)
    dag_results: dict[str, dict[str, Any]] = {
        k: dict(v) for k, v in (existing_results or {}).items()
    }
    pending_writes: list[PendingWriteAction] = []
    semaphore = asyncio.Semaphore(MAX_WAVE_CONCURRENCY)

    async def _run_node(
        task: TaskNode,
    ) -> tuple[dict[str, Any], list[PendingWriteAction]]:
        started = time.monotonic()
        resolved_args, unresolved = resolve_task_args(task.args, dag_results)
        spec = registry.get_visible_tool(task.tool_name)
        if spec is None:
            return (
                {
                    "task_id": task.task_id,
                    "domain": task.domain,
                    "tool_name": task.tool_name,
                    "mode": "direct",
                    "status": "error",
                    "error_detail": f"unknown_tool:{task.tool_name}",
                },
                [],
            )

        if isinstance(spec, DomainToolSpec) and spec.action_kind == "write":
            action = PendingWriteAction(
                task_id=task.task_id,
                domain=task.domain,
                tool_name=task.tool_name,
                args=resolved_args,
                rationale=task.purpose,
                risk_level=spec.risk_level,
                idempotency_key=compute_idempotency_key(
                    deps.thread_id, plan_fp, f"{task.task_id}:{task.tool_name}"
                ),
                source="direct",
            )
            return (
                {
                    "task_id": task.task_id,
                    "domain": task.domain,
                    "tool_name": task.tool_name,
                    "mode": "direct_write_staged",
                    "status": "staged_hitl",
                    "unresolved_placeholders": unresolved,
                    "data": {"staged_args": resolved_args},
                },
                [action],
            )

        if unresolved:
            return (
                {
                    "task_id": task.task_id,
                    "domain": task.domain,
                    "tool_name": task.tool_name,
                    "mode": "subagent" if isinstance(spec, SubAgentSpec) else "direct",
                    "status": "needs_clarification",
                    "message": f"前置依赖结果缺失，无法解析参数: {', '.join(unresolved)}",
                    "unresolved_placeholders": unresolved,
                },
                [],
            )

        async with semaphore:
            if isinstance(spec, SubAgentSpec):
                sa_res, sa_writes, steps, blocked_notes = await run_subagent_task(
                    task_id=task.task_id,
                    subagent_spec=spec,
                    task_args=resolved_args,
                    goal=task.purpose or plan.goal,
                    plan_fingerprint=plan_fp,
                    deps=deps,
                    registry=registry,
                    parent_config=parent_config,
                )
                return (
                    {
                        "task_id": task.task_id,
                        "domain": task.domain,
                        "tool_name": task.tool_name,
                        "args": resolved_args,
                        "duration_ms": max(
                            1, round((time.monotonic() - started) * 1000)
                        ),
                        "mode": "subagent",
                        "status": sa_res.status,
                        "summary": sa_res.summary,
                        "facts": [f.model_dump() for f in sa_res.facts],
                        "sources": sa_res.sources,
                        "clarification_prompt": sa_res.clarification_prompt,
                        "clarification_options": sa_res.clarification_options,
                        "subagent_steps": steps,
                        "blocked_write_notes": blocked_notes,
                        "error_detail": sa_res.error_detail,
                    },
                    sa_writes,
                )

            rec = await _execute_direct_read(task, spec, resolved_args, deps)
            rec["args"] = resolved_args
            rec["duration_ms"] = max(1, round((time.monotonic() - started) * 1000))
            return rec, []

    for wave in waves:
        pending_in_wave = [t for t in wave if t.task_id not in dag_results]
        if not pending_in_wave:
            continue
        outcomes = await asyncio.gather(*(_run_node(task) for task in pending_in_wave))
        for task, (record, writes) in zip(pending_in_wave, outcomes, strict=True):
            dag_results[task.task_id] = record
            pending_writes.extend(writes)

    return dag_results, pending_writes

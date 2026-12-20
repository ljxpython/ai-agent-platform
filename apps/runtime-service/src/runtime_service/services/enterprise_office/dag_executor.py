"""Topological wave-concurrent DAG executor with tenant-isolated read caching and write staging."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from langgraph.errors import GraphBubbleUp

from runtime_service.middlewares.tool_cache import (
    DEFAULT_TOOL_CACHE_TTL_SECONDS,
    InMemoryToolCacheStore,
    _CacheEntry,
    _canonical_args,
    tool_cache_enabled,
)
from runtime_service.services.enterprise_office.domain_registry import DomainRegistry
from runtime_service.services.enterprise_office.schemas import (
    ExecutionPlan,
    PendingWriteAction,
    TaskNode,
)

_PLACEHOLDER_RE = re.compile(
    r"\{\{\s*([A-Za-z][A-Za-z0-9_-]{0,31})(?:\.([A-Za-z0-9_.\[\]-]+))?\s*\}\}"
)
_BIZ_CODE_TOKEN_RE = re.compile(
    r"\b(?:PRJ|TASK|MTG|DOC|APR|EML|TKT|EMP|MTR|EVT)-[A-Za-z0-9-]+\b",
    re.IGNORECASE,
)
_VALID_KNOWLEDGE_MODES = frozenset({"mix", "naive", "hybrid", "local", "global"})


@dataclass(frozen=True, slots=True)
class DagExecutionOutput:
    results: dict[str, dict[str, Any]]
    pending_writes: list[PendingWriteAction]
    waves: list[list[str]]
    executed_calls: list[dict[str, Any]] = field(default_factory=list)


def _lookup_path(payload: Any, path: str) -> Any:
    current = payload
    for segment in path.split("."):
        if isinstance(current, Mapping):
            if segment not in current:
                return None
            current = current[segment]
        elif isinstance(current, list) and segment.isdigit():
            idx = int(segment)
            if idx < 0 or idx >= len(current):
                return None
            current = current[idx]
        else:
            return None
    return current


_SUMMARY_NOISE_KEYS = frozenset(
    {
        "status",
        "domain",
        "tool",
        "_cache_hit",
        "count",
        "matched_by",
        "locator",
        "sources_version",
        "query",
        "folder",
        "doc_id",
        "email_id",
    }
)


def _format_inline_mapping(
    item: Mapping[str, Any], *, max_field_chars: int = 140
) -> str:
    """Format a flat record mapping without emitting raw JSON braces."""
    chunks: list[str] = []
    for k, v in item.items():
        if k in _SUMMARY_NOISE_KEYS or v in (None, "", [], {}):
            continue
        if isinstance(v, (Mapping, list)):
            text = _format_readable_value(v, max_field_chars=max_field_chars)
        else:
            text = " ".join(str(v).split())
        if len(text) > max_field_chars:
            text = text[: max_field_chars - 3] + "..."
        chunks.append(f"{k}: {text}")
    return "，".join(chunks)


def _format_readable_value(value: Any, *, max_field_chars: int = 200) -> str:
    if value is None:
        return ""
    if isinstance(value, Mapping):
        status = str(value.get("status") or "").strip().lower()
        if status == "error":
            return f"[执行失败：{value.get('error', 'unknown')}]"
        if status == "no_hit":
            return "[未检索到匹配记录]"
        parts: list[str] = []
        for k, v in value.items():
            if k in _SUMMARY_NOISE_KEYS or v in (None, "", [], {}):
                continue
            if k == "sources" and isinstance(v, list):
                src_lines = []
                for src in v[:3]:
                    if not isinstance(src, Mapping):
                        continue
                    title = str(src.get("title") or "参考资料").strip()
                    preview = " ".join(str(src.get("preview") or "").split())[
                        :max_field_chars
                    ]
                    src_lines.append(
                        f"《{title}》：{preview}" if preview else f"《{title}》"
                    )
                if src_lines:
                    parts.append("；".join(src_lines))
                continue
            if isinstance(v, Mapping):
                nested = _format_inline_mapping(v, max_field_chars=max_field_chars)
                if nested:
                    parts.append(f"{k}（{nested}）")
            elif isinstance(v, list):
                parts.append(
                    f"{k}：{_format_readable_value(v, max_field_chars=max_field_chars)}"
                )
            else:
                text = " ".join(str(v).split())
                if len(text) > max_field_chars:
                    text = text[: max_field_chars - 3] + "..."
                parts.append(
                    text if k in {"summary", "content_md", "notes"} else f"{k}: {text}"
                )
        return "；".join(parts) if parts else "[暂无有效详情]"
    if isinstance(value, list):
        items_out: list[str] = []
        for item in value[:5]:
            if isinstance(item, Mapping):
                line = _format_inline_mapping(item, max_field_chars=120)
                if line:
                    items_out.append(line)
            else:
                text = " ".join(str(item).split())
                if text:
                    items_out.append(text[:120])
        suffix = f"…(共{len(value)}条)" if len(value) > 5 else ""
        return "；".join(items_out) + suffix
    return " ".join(str(value).split())


def _summarize_task_output(payload: Any, max_chars: int = 800) -> str:
    """Summarize upstream tool output as concise readable prose without raw JSON."""
    text = _format_readable_value(payload)
    return text if len(text) <= max_chars else text[: max_chars - 3] + "..."


def resolve_arg_placeholders(value: Any, results: Mapping[str, Any]) -> Any:
    """Resolve optional {{t1.field}} or {{t1}} references from completed predecessor outputs."""
    if isinstance(value, str):
        full = _PLACEHOLDER_RE.fullmatch(value.strip())
        if full:
            tid, path = full.group(1), full.group(2)
            if tid not in results:
                return value
            if path is None:
                return _summarize_task_output(results.get(tid))
            resolved = _lookup_path(results.get(tid), path)
            return resolved if resolved is not None else value

        def _replace(match: re.Match[str]) -> str:
            tid, path = match.group(1), match.group(2)
            if tid not in results:
                return match.group(0)
            if path is None:
                return _summarize_task_output(results.get(tid))
            resolved = _lookup_path(results.get(tid), path)
            if resolved is None:
                return match.group(0)
            if isinstance(resolved, (Mapping, list)):
                return _summarize_task_output(resolved)
            return str(resolved)

        return _PLACEHOLDER_RE.sub(_replace, value)
    if isinstance(value, list):
        return [resolve_arg_placeholders(item, results) for item in value]
    if isinstance(value, Mapping):
        return {k: resolve_arg_placeholders(v, results) for k, v in value.items()}
    return value


def _normalize_knowledge_args(
    task: TaskNode, raw_args: dict[str, Any], *, is_multi_step: bool
) -> dict[str, Any]:
    """Strip cache-busting history_messages and pin deterministic LightRAG mode."""
    cleaned = {
        k: v
        for k, v in raw_args.items()
        if k not in {"history_messages", "sources_version"}
    }
    if task.tool_name == "mcp_query_project_knowledge":
        if not cleaned.get("query"):
            cleaned["query"] = task.semantic_query or " ".join(task.keywords)
        mode = str(cleaned.get("mode") or "").strip().lower()
        if mode not in _VALID_KNOWLEDGE_MODES:
            mode = "mix" if is_multi_step else "naive"
        cleaned["mode"] = mode
        cleaned.setdefault("top_k", 8)
    elif task.tool_name == "mcp_query_knowledge_graph":
        if not cleaned.get("entity_name"):
            cleaned["entity_name"] = (
                task.keywords[0] if task.keywords else task.semantic_query
            )
        depth = int(cleaned.get("depth", 1) or 1)
        cleaned["depth"] = max(1, min(depth, 2))
        max_nodes = int(cleaned.get("max_nodes", 30) or 30)
        cleaned["max_nodes"] = max(1, min(max_nodes, 30))
    return cleaned


def _cache_key(
    context: Mapping[str, Any], tool_name: str, args: Mapping[str, Any]
) -> str:
    tenant_id = str(context.get("tenant_id") or "__default")
    project_id = str(context.get("project_id") or "__default")
    run_id = str(context.get("run_id") or context.get("thread_id") or "local")
    digest = hashlib.sha256(_canonical_args(args).encode("utf-8")).hexdigest()
    return f"{tenant_id}:{project_id}:{run_id}:{tool_name}:{digest}"


def compute_idempotency_key(thread_id: str, plan: ExecutionPlan, task_id: str) -> str:
    plan_digest = hashlib.sha256(
        json.dumps(
            plan.model_dump(mode="json"), sort_keys=True, ensure_ascii=False
        ).encode("utf-8")
    ).hexdigest()[:16]
    raw = f"{thread_id}:{plan_digest}:{task_id}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _infer_unique_project_id(results: Mapping[str, Any]) -> str | None:
    """Infer project_id from completed read results only when exactly one project is referenced."""
    found: set[str] = set()
    for out in results.values():
        if not isinstance(out, Mapping) or out.get("status") != "ok":
            continue
        direct = out.get("project_id")
        if isinstance(direct, str) and direct.strip():
            found.add(direct.strip())
        for list_key in ("docs", "tasks", "meetings", "metrics", "approvals"):
            items = out.get(list_key)
            if isinstance(items, list):
                for item in items:
                    if isinstance(item, Mapping):
                        pid = item.get("project_id")
                        if isinstance(pid, str) and pid.strip():
                            found.add(pid.strip())
        for dict_key in ("doc", "project"):
            obj = out.get(dict_key)
            if isinstance(obj, Mapping):
                pid = obj.get("project_id")
                if isinstance(pid, str) and pid.strip():
                    found.add(pid.strip())
    return next(iter(found)) if len(found) == 1 else None


def _infer_project_change_payload(
    results: Mapping[str, Any], resolved_args: Mapping[str, Any]
) -> dict[str, Any] | None:
    """Build baseline project_change payload from predecessor blocked tasks when omitted."""
    blocked_ids: list[str] = []
    max_delay = 0
    for out in results.values():
        if not isinstance(out, Mapping) or out.get("status") != "ok":
            continue
        if out.get("domain") != "project":
            continue
        tasks = out.get("tasks")
        if not isinstance(tasks, list):
            continue
        for item in tasks:
            if not isinstance(item, Mapping):
                continue
            delay = int(item.get("delay_days") or 0)
            if item.get("status") in {"blocked", "delayed"} or delay > 0:
                tid = str(item.get("task_id") or "").strip()
                if tid and tid not in blocked_ids:
                    blocked_ids.append(tid)
                if delay > max_delay:
                    max_delay = delay
    if not blocked_ids:
        return None
    payload: dict[str, Any] = {
        "blocked_tasks": blocked_ids,
        "delay_days": max_delay,
    }
    for key in ("project_id", "reason", "approver_emp_id"):
        val = resolved_args.get(key)
        if val not in (None, ""):
            payload[key] = val
    return payload


async def execute_dag(
    plan: ExecutionPlan,
    registry: DomainRegistry,
    *,
    context: Mapping[str, Any] | None = None,
    cache_store: InMemoryToolCacheStore | None = None,
    max_concurrency: int = 4,
    tool_timeout_seconds: float = 30.0,
) -> DagExecutionOutput:
    """Execute ExecutionPlan in topological waves: parallel READs, staged WRITEs."""
    ctx = dict(context or {})
    thread_id = str(ctx.get("thread_id") or "default-thread")
    semaphore = asyncio.Semaphore(max(1, int(max_concurrency)))
    use_cache = cache_store is not None and tool_cache_enabled()
    is_multi_step = len(plan.tasks) > 1

    pending: dict[str, TaskNode] = {task.task_id: task for task in plan.tasks}
    results: dict[str, dict[str, Any]] = {}
    pending_writes: list[PendingWriteAction] = []
    waves: list[list[str]] = []
    executed_calls: list[dict[str, Any]] = []

    async def _exec_read(task: TaskNode) -> tuple[str, dict[str, Any], dict[str, Any]]:
        spec = registry.get_tool(task.tool_name)
        if spec is None or spec.action_kind != "read":
            err_out = {
                "status": "error",
                "domain": task.domain,
                "tool": task.tool_name,
                "error": f"invalid_read_tool:{task.tool_name}",
            }
            return task.task_id, dict(task.args), err_out

        resolved_args = resolve_arg_placeholders(dict(task.args), results)
        if not isinstance(resolved_args, dict):
            resolved_args = {}
        if task.domain == "knowledge":
            resolved_args = _normalize_knowledge_args(
                task, resolved_args, is_multi_step=is_multi_step
            )

        key = _cache_key(ctx, task.tool_name, resolved_args)
        if use_cache and spec.cacheable and cache_store is not None:
            cached = cache_store.get(key)
            if cached is not None and isinstance(cached.content, dict):
                return (
                    task.task_id,
                    resolved_args,
                    {**cached.content, "_cache_hit": True},
                )

        async with semaphore:
            try:
                async with asyncio.timeout(tool_timeout_seconds):
                    output = await spec.handler(resolved_args, ctx)
                    # Rerankers drop generic policy docs when specific ticket/project codes leak into the query.
                    if (
                        task.domain == "knowledge"
                        and task.tool_name == "mcp_query_project_knowledge"
                        and isinstance(output, Mapping)
                        and output.get("status") == "no_hit"
                    ):
                        orig_q = str(resolved_args.get("query") or "")
                        clean_kws = [
                            _BIZ_CODE_TOKEN_RE.sub("", kw).strip()
                            for kw in (task.keywords or [])
                        ]
                        clean_kws = [k for k in clean_kws if k and k != "公司制度"]
                        stripped_q = " ".join(
                            _BIZ_CODE_TOKEN_RE.sub("", orig_q).split()
                        ).strip()
                        fallback_q = (
                            " ".join(clean_kws)
                            if clean_kws
                            else (stripped_q if stripped_q != orig_q else "")
                        )
                        if fallback_q and len(fallback_q) >= 4 and fallback_q != orig_q:
                            retry_args = {**resolved_args, "query": fallback_q}
                            retry_out = await spec.handler(retry_args, ctx)
                            if (
                                isinstance(retry_out, Mapping)
                                and retry_out.get("status") == "ok"
                            ):
                                output = retry_out
            except (asyncio.CancelledError, GraphBubbleUp):
                raise
            except TimeoutError:
                return (
                    task.task_id,
                    resolved_args,
                    {
                        "status": "error",
                        "domain": task.domain,
                        "tool": task.tool_name,
                        "error": "tool_timeout",
                    },
                )
            except Exception as exc:
                return (
                    task.task_id,
                    resolved_args,
                    {
                        "status": "error",
                        "domain": task.domain,
                        "tool": task.tool_name,
                        "error": str(exc)[:200],
                    },
                )

        normalized = (
            dict(output)
            if isinstance(output, Mapping)
            else {"status": "ok", "data": output}
        )
        normalized.setdefault("domain", task.domain)
        normalized.setdefault("tool", task.tool_name)
        if (
            use_cache
            and spec.cacheable
            and cache_store is not None
            and normalized.get("status") != "error"
        ):
            cache_store.set(
                key,
                _CacheEntry(
                    content=dict(normalized),
                    artifact=None,
                    additional_kwargs={},
                    expires_at=cache_store.clock() + DEFAULT_TOOL_CACHE_TTL_SECONDS,
                ),
            )
        return task.task_id, resolved_args, normalized

    async def _run_read(
        task: TaskNode,
    ) -> tuple[str, dict[str, Any], dict[str, Any], str, int]:
        started_at = datetime.now(UTC).isoformat()
        t0 = time.perf_counter()
        tid, resolved_args, normalized = await _exec_read(task)
        duration_ms = max(1, round((time.perf_counter() - t0) * 1000))
        return tid, resolved_args, normalized, started_at, duration_ms

    while pending:
        ready = [
            task
            for task in pending.values()
            if all(dep in results for dep in task.depends_on)
        ]
        if not ready:
            raise RuntimeError("ExecutionPlan contains cyclic dependencies")

        waves.append([task.task_id for task in ready])
        ready_reads = [task for task in ready if task.action_kind == "read"]
        ready_writes = [task for task in ready if task.action_kind == "write"]

        if ready_reads:
            batch = await asyncio.gather(*(_run_read(task) for task in ready_reads))
            task_by_id = {task.task_id: task for task in ready_reads}
            for tid, resolved_args, out, started_at, duration_ms in batch:
                results[tid] = out
                executed_calls.append(
                    {
                        "task_id": tid,
                        "tool_name": task_by_id[tid].tool_name,
                        "args": resolved_args,
                        "output": out,
                        "started_at": started_at,
                        "duration_ms": duration_ms,
                    }
                )
                pending.pop(tid, None)

        for task in ready_writes:
            resolved_args = resolve_arg_placeholders(dict(task.args), results)
            if not isinstance(resolved_args, dict):
                resolved_args = {}
            if (
                task.tool_name
                in {"export_office_doc", "submit_approval", "save_meeting_minutes"}
                and not str(resolved_args.get("project_id") or "").strip()
            ):
                inferred_pid = _infer_unique_project_id(results)
                if inferred_pid:
                    resolved_args["project_id"] = inferred_pid
            if (
                task.tool_name == "submit_approval"
                and str(resolved_args.get("category") or "").strip() == "project_change"
                and not isinstance(resolved_args.get("payload"), Mapping)
            ):
                inferred_payload = _infer_project_change_payload(results, resolved_args)
                if inferred_payload:
                    resolved_args["payload"] = inferred_payload
            idem_key = compute_idempotency_key(thread_id, plan, task.task_id)
            pending_writes.append(
                PendingWriteAction(
                    task_id=task.task_id,
                    domain=task.domain,
                    tool_name=task.tool_name,
                    args=resolved_args,
                    rationale=task.rationale,
                    idempotency_key=idem_key,
                )
            )
            results[task.task_id] = {
                "status": "pending_approval",
                "domain": task.domain,
                "tool": task.tool_name,
                "args": resolved_args,
            }
            pending.pop(task.task_id, None)

    return DagExecutionOutput(
        results=results,
        pending_writes=pending_writes,
        waves=waves,
        executed_calls=executed_calls,
    )

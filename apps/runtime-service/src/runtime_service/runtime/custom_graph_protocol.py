"""Shared Agent Protocol & Chat UI contract helpers for custom LangGraph StateGraphs.

Why this module exists:
    Pre-built ``create_agent`` / ``create_deep_agent`` graphs automatically uphold the
    five implicit contracts expected by LangGraph Agent Protocol, ``langhost`` state
    projection, and ``platform-web`` Chat UI. Handwritten multi-node ``StateGraph``
    workflows (Stage 2 static DAG / Stage 3 hybrid DAG + Sub-Agent) must explicitly
    adapt to those contracts to prevent recurring integration bugs:

    1. **Tool Evidence Pairing**: Deterministic DAG/HITL nodes must emit paired
       ``[AIMessage(tool_calls=[...]), *ToolMessage(...)]`` so Chat UI renders tool cards.
    2. **Internal Stream Isolation & Reasoning Preservation**: Non-user LLM calls
       (classifiers, planners, rolling summarizers, sub-agents) must carry
       ``nostream`` tags; final reply ``AIMessage`` builders must retain
       ``reasoning_content`` so ``pro``-mode thinking survives reload.
    3. **Lightweight Sub-Agent Progress Streaming**: Sub-agents invoked inside a
       node emit structured ``subagent_progress`` events onto the ``custom`` channel
       for live UI visibility without modifying graph topology.
    4. **HITL & Clarification Payloads**: ``interrupt(...)`` calls emit the exact
       ``action_requests`` / ``review_configs`` and ``schema_version=1`` shapes
       required by ``approvals.ts`` and ``human-input.ts``.
    5. **Topology-Preserving Probe Graphs**: Unauthenticated probe graphs must
       preserve full node names and channels (via ``probe_copy``) so
       ``GET /threads/{id}/state`` can reconstruct pending interrupts.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from collections.abc import Iterable, Mapping, Sequence
from typing import Any
from uuid import uuid4

from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    BaseMessage,
    HumanMessage,
    ToolMessage,
)
from langchain_core.runnables import RunnableConfig
from langgraph.config import get_stream_writer
from langgraph.graph.state import CompiledStateGraph

CUSTOM_GRAPH_INTERNAL_TAGS: tuple[str, ...] = ("nostream", "langsmith:nostream")
SUBAGENT_PROGRESS_EVENT_TYPE = "subagent_progress"
_REASONING_KEYS: tuple[str, ...] = (
    "reasoning_content",
    "reasoning",
    "reasoning_details",
)


def with_internal_llm_tags(
    config: RunnableConfig | Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Return a shallow config copy tagged with ``nostream`` to keep internal JSON out of chat UI."""
    merged = dict(config or {})
    existing = [str(tag) for tag in (merged.get("tags") or ()) if str(tag).strip()]
    for required in CUSTOM_GRAPH_INTERNAL_TAGS:
        if required not in existing:
            existing.append(required)
    merged["tags"] = existing
    return merged


def build_reply_ai_message(
    outcome_message: Any,
    *,
    content_text: str,
    fallback_text: str = "已完成处理。",
) -> AIMessage:
    """Build a final user-facing ``AIMessage`` while preserving persisted reasoning fields."""
    final_text = content_text.strip() or fallback_text
    raw_kwargs = getattr(outcome_message, "additional_kwargs", None)
    raw_meta = getattr(outcome_message, "response_metadata", None)

    additional_kwargs: dict[str, Any] = {}
    if isinstance(raw_kwargs, Mapping):
        for key in _REASONING_KEYS:
            val = raw_kwargs.get(key)
            if val:
                additional_kwargs[key] = val

    response_metadata: dict[str, Any] = {}
    if isinstance(raw_meta, Mapping):
        for key in (
            "finish_reason",
            "stop_reason",
            "model_name",
            "model",
            *_REASONING_KEYS,
        ):
            if key in raw_meta and raw_meta[key] is not None:
                response_metadata[key] = raw_meta[key]

    raw_id = getattr(outcome_message, "id", None)
    msg_id = raw_id.strip() if isinstance(raw_id, str) and raw_id.strip() else None
    raw_usage = getattr(outcome_message, "usage_metadata", None)

    kwargs: dict[str, Any] = {
        "content": final_text,
        "additional_kwargs": additional_kwargs,
        "response_metadata": response_metadata,
    }
    if msg_id is not None:
        kwargs["id"] = msg_id
    if isinstance(raw_usage, Mapping):
        kwargs["usage_metadata"] = dict(raw_usage)

    return AIMessage(**kwargs)


def emit_tool_evidence_messages(
    records: Sequence[Mapping[str, Any]],
    *,
    existing_messages: Sequence[AnyMessage] = (),
    call_id_prefix: str = "cg",
) -> list[BaseMessage]:
    """Project executed node/tool records into paired ``AIMessage(tool_calls)`` + ``ToolMessage``s."""
    existing_call_ids = {
        getattr(msg, "tool_call_id", None)
        for msg in existing_messages
        if isinstance(msg, ToolMessage)
    }
    nonce = uuid4().hex[:8]
    tool_calls: list[dict[str, Any]] = []
    tool_messages: list[ToolMessage] = []

    for idx, rec in enumerate(records):
        call_id = (
            str(rec.get("call_id") or "").strip() or f"{call_id_prefix}_{idx}_{nonce}"
        )
        if call_id in existing_call_ids:
            continue
        existing_call_ids.add(call_id)
        tool_name = str(rec.get("tool_name") or f"step_{idx}")
        args = (
            dict(rec.get("args") or {}) if isinstance(rec.get("args"), Mapping) else {}
        )
        content = rec.get("content")
        if not isinstance(content, str):
            content = json.dumps(content, ensure_ascii=False, default=str)
        is_error = str(rec.get("status") or "").lower() in {
            "error",
            "validation_error",
            "failed",
        }
        dur = rec.get("duration_ms")
        meta = (
            {"duration_ms": max(1, int(dur))} if isinstance(dur, (int, float)) else {}
        )
        tool_calls.append({"id": call_id, "name": tool_name, "args": args})
        tool_messages.append(
            ToolMessage(
                tool_call_id=call_id,
                name=tool_name,
                content=content,
                status="error" if is_error else "success",
                additional_kwargs=dict(meta),
                response_metadata=dict(meta),
            )
        )

    if not tool_messages:
        return []
    return [AIMessage(content="", tool_calls=tool_calls), *tool_messages]


def build_hitl_interrupt_payload(
    *,
    pending_actions: Sequence[Mapping[str, Any]],
    message: str,
    allowed_decisions: Iterable[str] = ("approve", "edit", "reject"),
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a platform-web ``ApprovalPanel``-compatible interrupt payload."""
    allowed = [
        d
        for d in (str(x) for x in allowed_decisions)
        if d in {"approve", "edit", "reject"}
    ]
    if not allowed:
        raise ValueError(
            "allowed_decisions must include at least one valid HITL decision"
        )

    action_requests: list[dict[str, Any]] = []
    review_configs: list[dict[str, Any]] = []
    for action in pending_actions:
        name = str(action.get("tool_name") or action.get("name") or "").strip()
        if not name:
            raise ValueError("Each HITL action must specify tool_name or name")
        raw_args = action.get("args")
        args = dict(raw_args) if isinstance(raw_args, Mapping) else {}
        action_requests.append({"name": name, "args": args})
        review_configs.append({"action_name": name, "allowed_decisions": list(allowed)})

    payload: dict[str, Any] = {
        "kind": "hitl_approval",
        "message": message,
        "action_requests": action_requests,
        "review_configs": review_configs,
    }
    if extra:
        for key, value in extra.items():
            if key not in payload:
                payload[key] = value
    return payload


def build_clarification_interrupt_payload(
    *,
    question: str,
    options: Sequence[str] = (),
    field_name: str = "clarification_answer",
    placeholder: str = "请输入补充信息...",
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a platform-web ``ClarificationCard``-compatible ``schema_version=1`` payload."""
    clean_options = [str(opt).strip() for opt in options if str(opt).strip()]
    field: dict[str, Any] = (
        {
            "name": field_name,
            "type": "select",
            "label": question,
            "required": True,
            "options": [{"label": opt, "value": opt} for opt in clean_options],
        }
        if clean_options
        else {
            "name": field_name,
            "type": "text",
            "label": question,
            "required": True,
            "placeholder": placeholder,
        }
    )
    payload: dict[str, Any] = {
        "kind": "clarification",
        "schema_version": 1,
        "question": question,
        "fields": [field],
    }
    if extra:
        for key, value in extra.items():
            if key not in payload:
                payload[key] = value
    return payload


def probe_copy(static_graph: CompiledStateGraph) -> CompiledStateGraph:
    """Return a shallow copy of the full static topology for schema & ``/state`` projection.

    Never substitute a stripped stub graph with fewer nodes: ``langhost`` invokes
    ``get_agent`` without ``langgraph_auth_user`` when servicing ``GET /threads/{id}/state``,
    and LangGraph requires the real node names and channels to reconstruct pending interrupts.
    """
    return static_graph.copy()


def emit_subagent_progress(
    *,
    task_id: str,
    domain: str,
    tool_name: str,
    status: str,
    run_id: str | None = None,
    step_index: int | None = None,
    step_call_id: str | None = None,
    step_tool: str | None = None,
    step_status: str | None = None,
    step_args: Any = None,
    summary: str = "",
    duration_ms: int | None = None,
) -> dict[str, Any] | None:
    """Emit a ``subagent_progress`` event onto the root ``custom`` SSE channel (no-op outside runs)."""
    if status not in {"started", "step", "completed", "error"}:
        raise ValueError(f"Unsupported subagent progress status: {status!r}")
    payload: dict[str, Any] = {
        "type": SUBAGENT_PROGRESS_EVENT_TYPE,
        "task_id": task_id,
        "domain": domain,
        "tool_name": tool_name,
        "status": status,
        "timestamp_ms": int(time.time() * 1000),
    }
    if run_id:
        payload["run_id"] = str(run_id)
    if step_index is not None:
        payload["step_index"] = int(step_index)
    if step_call_id:
        payload["step_call_id"] = str(step_call_id)
    if step_tool:
        payload["step_tool"] = str(step_tool)
    if step_status:
        payload["step_status"] = str(step_status)
    if step_args is not None:
        if isinstance(step_args, str):
            payload["step_args"] = step_args[:300]
        else:
            try:
                encoded_args = json.dumps(step_args, ensure_ascii=False, default=str)
                payload["step_args"] = (
                    step_args
                    if len(encoded_args) <= 300
                    else encoded_args[:297] + "..."
                )
            except Exception:
                payload["step_args"] = str(step_args)[:300]
    if summary:
        payload["summary"] = str(summary)[:400]
    if duration_ms is not None:
        payload["duration_ms"] = max(1, int(duration_ms))

    try:
        writer = get_stream_writer()
        writer(payload)
    except RuntimeError:
        return None
    return payload


def _extract_message_text(message: Any) -> str:
    content = getattr(message, "content", "")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str) and block.strip():
                parts.append(block.strip())
            elif isinstance(block, Mapping):
                text = block.get("text")
                if isinstance(text, str) and text.strip():
                    parts.append(text.strip())
        return "\n".join(parts).strip()
    return str(content or "").strip()


def _normalize_step_args(args: Any) -> Any:
    if not isinstance(args, Mapping):
        return args
    compact: dict[str, Any] = {}
    for k, v in args.items():
        compact[str(k)] = v[:237] + "..." if isinstance(v, str) and len(v) > 240 else v
    return compact


def _extract_evidence_tokens(text: str) -> list[str]:
    tokens: list[str] = []
    if not text:
        return tokens
    for raw in re.findall(
        r"[A-Za-z0-9_-]+#[A-Za-z0-9._-]+|#[0-9]+(?:\.[0-9]+)+|[A-Z]{2,}-[A-Z0-9-]+|\b[0-9]+\.[0-9]+\b",
        text,
    ):
        if raw not in tokens:
            tokens.append(raw)
        if "#" in raw:
            sec = raw.split("#", 1)[1]
            if sec and sec not in tokens:
                tokens.append(sec)
    return tokens


def _match_step_evidence_snippet(
    tokens: Sequence[str], steps: Sequence[Mapping[str, Any]]
) -> str:
    if not tokens:
        return ""
    for step in steps:
        raw_out = str(step.get("output") or step.get("preview") or "").strip()
        if not raw_out or not any(tok in raw_out for tok in tokens):
            continue
        try:
            parsed = json.loads(raw_out)
        except Exception:
            parsed = None
        if isinstance(parsed, Mapping):
            for list_key in ("diffs", "redlines", "clauses", "results", "items"):
                rows = parsed.get(list_key)
                if isinstance(rows, list):
                    for row in rows:
                        if isinstance(row, Mapping):
                            row_text = json.dumps(row, ensure_ascii=False)
                            if any(tok in row_text for tok in tokens):
                                return row_text[:360]
        return raw_out[:360]
    return ""


def normalize_evidence_sources(
    sources: Sequence[Any],
    *,
    facts: Sequence[Any] = (),
    steps: Sequence[Mapping[str, Any]] = (),
) -> list[dict[str, Any]]:
    """Normalize heterogeneous source items to platform ``EvidenceSourceItem`` and backfill previews."""
    normalized: list[dict[str, Any]] = []
    fact_dicts = [
        f.model_dump() if hasattr(f, "model_dump") else dict(f)
        for f in facts
        if hasattr(f, "model_dump") or isinstance(f, Mapping)
    ]
    for idx, item in enumerate(sources):
        if not isinstance(item, Mapping):
            continue
        source_ref = str(item.get("source_ref") or "").strip()
        title = str(
            item.get("title")
            or item.get("ref")
            or item.get("label")
            or source_ref
            or item.get("name")
            or item.get("tool")
            or f"证据来源 #{idx + 1}"
        ).strip()
        preview = str(
            item.get("preview")
            or item.get("detail")
            or item.get("summary")
            or item.get("description")
            or item.get("snippet")
            or item.get("excerpt")
            or item.get("content")
            or item.get("quote")
            or item.get("evidence_text")
            or item.get("value")
            or ""
        ).strip()
        if not preview:
            tokens = _extract_evidence_tokens(f"{source_ref} {title}")
            matched_parts: list[str] = []
            for f in fact_dicts:
                f_ref = str(f.get("source_ref") or "").strip()
                f_field = str(f.get("field") or "").strip()
                f_val = str(f.get("value") or "").strip()
                if not f_val:
                    continue
                exact = bool(source_ref and f_ref == source_ref)
                token_hit = any(
                    tok in f_ref or tok in f_field or tok in f_val for tok in tokens
                )
                if exact or token_hit:
                    part = f"{f_field}：{f_val}" if f_field else f_val
                    if part not in matched_parts:
                        matched_parts.append(part)
            if matched_parts:
                preview = "；".join(matched_parts)[:420]
        if not preview:
            tokens = _extract_evidence_tokens(f"{source_ref} {title}")
            preview = _match_step_evidence_snippet(tokens, steps)
        kind = str(item.get("kind") or item.get("type") or "subagent_fact").strip()
        entry = dict(item)
        entry["title"] = title
        entry["kind"] = kind
        if preview:
            entry["preview"] = preview
        if not entry.get("source_id"):
            entry["source_id"] = (
                f"sa_{idx}_{hashlib.sha1(title.encode('utf-8')).hexdigest()[:10]}"
            )
        normalized.append(entry)
    return normalized


def extract_subagent_steps(
    messages: Sequence[Any],
    *,
    max_steps: int = 24,
    preview_chars: int = 240,
    output_chars: int = 2400,
) -> list[dict[str, Any]]:
    """Extract expandable ``subagent_steps`` (args + preview + output) from a Sub-Agent transcript."""
    steps: list[dict[str, Any]] = []
    call_meta: dict[str, dict[str, Any]] = {}
    for msg in messages:
        if isinstance(msg, AIMessage):
            for call in getattr(msg, "tool_calls", None) or ():
                cid = str(call.get("id") or len(call_meta))
                call_meta[cid] = {
                    "call_id": cid,
                    "tool": call.get("name"),
                    "args": _normalize_step_args(call.get("args", {})),
                }
        elif isinstance(msg, ToolMessage):
            cid = str(getattr(msg, "tool_call_id", "") or "")
            meta = call_meta.get(
                cid, {"call_id": cid, "tool": getattr(msg, "name", "tool"), "args": {}}
            )
            status_val = getattr(msg, "status", None) or "ok"
            full_text = _extract_message_text(msg)
            steps.append(
                {
                    "call_id": meta.get("call_id") or cid,
                    "tool": meta.get("tool") or getattr(msg, "name", "tool"),
                    "status": "error" if status_val == "error" else "ok",
                    "args": meta.get("args", {}),
                    "preview": full_text[:preview_chars],
                    "output": full_text[:output_chars],
                }
            )
    return steps[:max_steps]


async def stream_subagent_with_progress(
    *,
    sub_agent: Any,
    sub_prompt: str,
    child_config: RunnableConfig,
    task_id: str,
    domain: str,
    entry_tool_name: str,
    run_id: str | None = None,
    summary_chars: int = 360,
) -> Any:
    """Run a compiled Sub-Agent via ``astream`` and emit concurrency-safe ``subagent_progress`` events."""
    step_index = 0
    final_state: Any = None
    seen_calls: set[str] = set()
    seen_results: set[str] = set()
    call_step_index: dict[str, int] = {}
    call_tool_name: dict[str, str] = {}

    if not hasattr(sub_agent, "astream"):
        return await sub_agent.ainvoke(
            {"messages": [HumanMessage(content=sub_prompt)]},
            config=child_config,
        )

    async for mode, chunk in sub_agent.astream(
        {"messages": [HumanMessage(content=sub_prompt)]},
        config=child_config,
        stream_mode=["updates", "values"],
    ):
        if mode == "values":
            final_state = chunk
            continue
        if mode != "updates" or not isinstance(chunk, Mapping):
            continue
        for node_update in chunk.values():
            if not isinstance(node_update, Mapping):
                continue
            for msg in node_update.get("messages") or ():
                if isinstance(msg, AIMessage):
                    for tc in getattr(msg, "tool_calls", None) or ():
                        cid = str(tc.get("id") or f"{step_index}:{tc.get('name')}")
                        if cid in seen_calls:
                            continue
                        seen_calls.add(cid)
                        step_index += 1
                        tool_label = str(tc.get("name") or "tool")
                        call_step_index[cid] = step_index
                        call_tool_name[cid] = tool_label
                        emit_subagent_progress(
                            task_id=task_id,
                            domain=domain,
                            tool_name=entry_tool_name,
                            status="step",
                            run_id=run_id,
                            step_index=step_index,
                            step_call_id=cid,
                            step_tool=tool_label,
                            step_status="running",
                            step_args=_normalize_step_args(tc.get("args", {})),
                        )
                elif isinstance(msg, ToolMessage):
                    cid = str(
                        getattr(msg, "tool_call_id", None)
                        or f"res:{step_index}:{msg.name}"
                    )
                    if cid in seen_results:
                        continue
                    seen_results.add(cid)
                    assigned_idx = call_step_index.get(cid)
                    if assigned_idx is None:
                        step_index += 1
                        assigned_idx = step_index
                    step_status = (
                        "error" if getattr(msg, "status", None) == "error" else "ok"
                    )
                    tool_label = call_tool_name.get(cid) or str(
                        getattr(msg, "name", None) or "tool"
                    )
                    emit_subagent_progress(
                        task_id=task_id,
                        domain=domain,
                        tool_name=entry_tool_name,
                        status="step",
                        run_id=run_id,
                        step_index=assigned_idx,
                        step_call_id=cid,
                        step_tool=tool_label,
                        step_status=step_status,
                        summary=_extract_message_text(msg)[:summary_chars],
                    )
    return final_state


__all__ = [
    "CUSTOM_GRAPH_INTERNAL_TAGS",
    "SUBAGENT_PROGRESS_EVENT_TYPE",
    "build_clarification_interrupt_payload",
    "build_hitl_interrupt_payload",
    "build_reply_ai_message",
    "emit_subagent_progress",
    "emit_tool_evidence_messages",
    "extract_subagent_steps",
    "normalize_evidence_sources",
    "probe_copy",
    "stream_subagent_with_progress",
    "with_internal_llm_tags",
]

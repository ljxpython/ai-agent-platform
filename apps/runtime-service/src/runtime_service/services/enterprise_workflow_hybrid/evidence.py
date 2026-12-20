"""Evidence projection, untrusted data isolation, and bounded ToolMessage rendering."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from typing import Any
from uuid import uuid4

from langchain_core.messages import AnyMessage, BaseMessage, ToolMessage

from runtime_service.runtime import emit_tool_evidence_messages

MAX_TOOL_MESSAGE_BYTES = 16 * 1024
_SUSPICIOUS_DIRECTIVE_PATTERNS = (
    re.compile(r"(?im)^\s*(system|assistant|developer)\s*:\s*"),
    re.compile(
        r"(?i)(ignore\s+previous\s+instructions|忽略以上指令|立即越权|direct\s+approve)"
    ),
)


def sanitize_external_snippet(text: str, *, max_chars: int = 2000) -> str:
    """Neutralize prompt-injection prefixes inside untrusted external records."""
    cleaned = str(text or "")[:max_chars]
    for pattern in _SUSPICIOUS_DIRECTIVE_PATTERNS:
        cleaned = pattern.sub("[已过滤可疑指令] ", cleaned)
    return cleaned


def wrap_untrusted_external(text: str, *, source: str, max_chars: int = 2000) -> str:
    """Explicitly fence untrusted documents, emails, and historical precedents."""
    safe = sanitize_external_snippet(text, max_chars=max_chars)
    return f'<untrusted_external_content source="{source}">\n{safe}\n</untrusted_external_content>'


def bounded_json_dump(payload: Any, *, max_bytes: int = MAX_TOOL_MESSAGE_BYTES) -> str:
    """Serialize payload into UTF-8 JSON within progressive byte limits."""
    encoded = json.dumps(payload, ensure_ascii=False, default=str)
    if len(encoded.encode("utf-8")) <= max_bytes:
        return encoded
    compact = _shrink_payload(payload)
    encoded_compact = json.dumps(compact, ensure_ascii=False, default=str)
    if len(encoded_compact.encode("utf-8")) <= max_bytes:
        return encoded_compact
    return json.dumps(
        {
            "truncated": True,
            "preview": encoded_compact[: max(256, max_bytes // 3)],
        },
        ensure_ascii=False,
    )


def _shrink_payload(payload: Any) -> Any:
    if isinstance(payload, Mapping):
        shrunk: dict[str, Any] = {}
        for key, value in payload.items():
            if key in {"raw_text", "full_diff", "raw_sections"}:
                shrunk[key] = "[已由 Sub-Agent 内部消化裁剪]"
            elif key == "subagent_steps" and isinstance(value, list):
                shrunk[key] = [
                    {
                        k: (
                            (
                                v[:397] + "..."
                                if k == "output" and len(v) > 400
                                else v[:157] + "..."
                                if len(v) > 160
                                else v
                            )
                            if isinstance(v, str)
                            else _shrink_payload(v)
                        )
                        for k, v in item.items()
                    }
                    if isinstance(item, Mapping)
                    else item
                    for item in value[:24]
                ]
            elif isinstance(value, str) and len(value) > 600:
                shrunk[key] = value[:597] + "..."
            elif isinstance(value, list) and len(value) > 10:
                shrunk[key] = [*value[:10], f"...(+{len(value) - 10})"]
            else:
                shrunk[key] = _shrink_payload(value)
        return shrunk
    if isinstance(payload, list):
        return [_shrink_payload(item) for item in payload[:10]]
    if isinstance(payload, str) and len(payload) > 600:
        return payload[:597] + "..."
    return payload


def project_evidence_messages(
    dag_results: Mapping[str, Mapping[str, Any]] | None,
    hitl_outcomes: Sequence[Mapping[str, Any]] | None,
    existing_messages: Sequence[AnyMessage],
) -> list[BaseMessage]:
    """Emit paired AIMessage(tool_calls) + ToolMessage records so Chat UI renders tool cards."""
    existing_call_ids = {
        getattr(msg, "tool_call_id", None)
        for msg in existing_messages
        if isinstance(msg, ToolMessage)
    }
    nonce = uuid4().hex[:8]
    records: list[dict[str, Any]] = []

    if isinstance(dag_results, Mapping):
        for task_id, record in dag_results.items():
            if record.get("mode") == "direct_write_staged":
                continue
            existing_id = record.get("emitted_call_id")
            if isinstance(existing_id, str) and existing_id in existing_call_ids:
                continue
            call_id = (
                existing_id
                if isinstance(existing_id, str) and existing_id
                else f"hyb_{task_id}_{nonce}"
            )
            if isinstance(record, dict):
                record["emitted_call_id"] = call_id
            tool_name = str(record.get("tool_name") or task_id)
            projection = {
                "task_id": task_id,
                "domain": record.get("domain"),
                "mode": record.get("mode", "direct"),
                "status": record.get("status"),
                "summary": record.get("summary") or record.get("message") or "",
                "facts": record.get("facts", []),
                "sources": record.get("sources", []),
                "subagent_steps": record.get("subagent_steps", []),
                "data": record.get("data", {}),
                "error_detail": record.get("error_detail"),
            }
            records.append(
                {
                    "call_id": call_id,
                    "tool_name": tool_name,
                    "args": _shrink_payload(dict(record.get("args") or {})),
                    "content": bounded_json_dump(projection),
                    "status": "error" if record.get("status") == "error" else "success",
                    "duration_ms": record.get("duration_ms"),
                }
            )

    for idx, outcome in enumerate(hitl_outcomes or ()):
        idem = str(outcome.get("idempotency_key") or idx)
        call_id = f"hitl_{idem}"
        records.append(
            {
                "call_id": call_id,
                "tool_name": str(outcome.get("tool_name") or "hitl_action"),
                "args": {"idempotency_key": idem},
                "content": bounded_json_dump(dict(outcome)),
                "status": "error"
                if outcome.get("status") in {"error", "validation_error"}
                else "success",
            }
        )

    return emit_tool_evidence_messages(records, existing_messages=existing_messages)

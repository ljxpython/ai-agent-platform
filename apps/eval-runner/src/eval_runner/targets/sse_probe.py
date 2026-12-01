"""SSE stream parser to measure real end-to-end TTFT (Time To First Token)."""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any


@dataclass
class SseProbeResult:
    ttft_ms: int | None
    duration_ms: int
    first_event_ms: int | None
    final_text: str
    terminal_status: str
    error_category: str = "none"
    run_id: str | None = None
    interrupts: list[dict[str, Any]] | None = None
    first_token_ms: int | None = None
    first_thinking_ms: int | None = None
    first_tool_call_ms: int | None = None
    error_message: str = ""


def normalize_interrupts(raw: Any) -> list[dict[str, Any]]:
    """Normalize LangGraph list or dict-keyed __interrupt__ entries into [{'id': ..., 'value': ...}]."""
    if isinstance(raw, dict):
        out: list[dict[str, Any]] = []
        for k, v in raw.items():
            if isinstance(v, dict):
                entry = dict(v)
                entry.setdefault("id", str(k))
                if "value" not in entry:
                    entry = {"id": str(k), "value": entry}
                out.append(entry)
        return out
    if isinstance(raw, list):
        return [dict(item) for item in raw if isinstance(item, dict)]
    return []


def _text_from_content(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            b.get("text", "")
            for b in content
            if isinstance(b, dict) and b.get("type") == "text"
        )
    return ""


def _has_nonempty_thinking_in_msg(item: dict[str, Any]) -> bool:
    ak = item.get("additional_kwargs")
    if isinstance(ak, dict):
        for k in ("reasoning_content", "reasoning"):
            if isinstance(ak.get(k), str) and ak[k].strip():
                return True
    for k in ("reasoning_content", "reasoning", "thinking"):
        if isinstance(item.get(k), str) and item[k].strip():
            return True
    content = item.get("content")
    if isinstance(content, list):
        for b in content:
            if isinstance(b, dict) and b.get("type") in {
                "thinking",
                "reasoning",
                "reasoning_content",
            }:
                for val_k in ("thinking", "reasoning", "text"):
                    if isinstance(b.get(val_k), str) and b[val_k].strip():
                        return True
    return False


def _has_tool_call_in_msg(item: dict[str, Any]) -> bool:
    for k in ("tool_calls", "tool_call_chunks"):
        val = item.get(k)
        if isinstance(val, list) and any(
            isinstance(tc, dict) and (tc.get("name") or tc.get("id") or tc.get("args"))
            for tc in val
        ):
            return True
    content = item.get("content")
    if isinstance(content, list):
        for b in content:
            if isinstance(b, dict) and b.get("type") in {
                "tool_use",
                "tool_call",
                "server_tool_use",
            }:
                return True
    return False


def _detect_assistant_signals(payload: Any) -> tuple[bool, bool]:
    """Detect (has_thinking, has_tool_call) in SSE message payload."""
    has_thinking = False
    has_tool_call = False
    items = payload if isinstance(payload, list) else ([payload] if isinstance(payload, dict) else [])
    for item in items:
        if not isinstance(item, dict):
            continue
        role = item.get("role", item.get("type"))
        if role not in {"assistant", "ai", None}:
            continue
        if role is None and item.get("event") in {"message-start"}:
            continue
        if _has_nonempty_thinking_in_msg(item):
            has_thinking = True
        if _has_tool_call_in_msg(item):
            has_tool_call = True
        delta = item.get("delta")
        if isinstance(delta, dict):
            d_type = str(delta.get("type") or "")
            if d_type in {"thinking", "reasoning", "reasoning_content"}:
                for val_k in ("thinking", "reasoning", "text"):
                    if isinstance(delta.get(val_k), str) and delta[val_k].strip():
                        has_thinking = True
            for k in ("reasoning_content", "reasoning", "thinking"):
                if isinstance(delta.get(k), str) and delta[k].strip():
                    has_thinking = True
            if d_type in {"tool_use", "tool_call", "tool_call_chunk", "tool-call-begin"}:
                has_tool_call = True
        ev_type = str(item.get("event") or "")
        if ev_type in {"reasoning-delta", "thinking-delta", "reasoning"}:
            has_thinking = True
        elif ev_type in {"tool-call", "tool-call-begin", "tool-call-delta"}:
            has_tool_call = True
    return has_thinking, has_tool_call


def _extract_assistant_text(payload: Any) -> str:
    if isinstance(payload, list) and payload:
        # Handle LangGraph message arrays or [AIMessage, metadata] tuples
        chunks: list[str] = []
        for item in reversed(payload):
            if not isinstance(item, dict):
                continue
            role = item.get("role", item.get("type"))
            if role in {"assistant", "ai"}:
                text = _text_from_content(item.get("content"))
                if text:
                    return text
        for item in payload:
            if not isinstance(item, dict):
                continue
            if item.get("event") == "message-start":
                continue
            delta = item.get("delta")
            if isinstance(delta, dict) and delta.get("type") == "text" and isinstance(delta.get("text"), str):
                chunks.append(delta["text"])
            elif isinstance(delta, str):
                chunks.append(delta)
            elif isinstance(item.get("text"), str):
                chunks.append(item["text"])
            elif item.get("content") and item.get("role", item.get("type")) in {"assistant", "ai", None}:
                chunks.append(_text_from_content(item["content"]))
        if chunks:
            return "".join(chunks)
    if isinstance(payload, dict):
        delta = payload.get("delta")
        if isinstance(delta, dict) and isinstance(delta.get("text"), str):
            return delta["text"]
        if isinstance(delta, str):
            return delta
        if isinstance(payload.get("text"), str):
            return payload["text"]
        if payload.get("role", payload.get("type")) in {"assistant", "ai"}:
            return _text_from_content(payload.get("content"))
    return ""


def _unwrap_frame(raw_event_name: str, raw_payload: Any) -> tuple[str, Any]:
    event_name = raw_event_name.partition("|")[0]
    if (
        isinstance(raw_payload, dict)
        and isinstance(raw_payload.get("method"), str)
        and isinstance(raw_payload.get("params"), dict)
    ):
        method = str(raw_payload["method"])
        data = raw_payload["params"].get("data", raw_payload["params"])
        return (event_name or method), data
    return event_name, raw_payload


def probe_sse_stream(
    lines: Iterable[str],
    *,
    started_monotonic: float,
    clock: Callable[[], float] = time.monotonic,
) -> SseProbeResult:
    """Parse platform SSE lines and compute real TTFT on first non-empty assistant text."""
    event_name = ""
    ttft_ms: int | None = None
    first_token_ms: int | None = None
    first_thinking_ms: int | None = None
    first_tool_call_ms: int | None = None
    error_message: str = ""
    first_event_ms: int | None = None
    final_text = ""
    terminal_status = "success"
    run_id: str | None = None
    interrupts: list[dict[str, Any]] | None = None

    def _record_first_token(ms: int) -> None:
        nonlocal first_token_ms
        if first_token_ms is None or ms < first_token_ms:
            first_token_ms = ms

    for raw in lines:
        line = raw.rstrip("\r\n")
        if not line or line.startswith(":"):
            continue
        if line.startswith("event:"):
            event_name = line[6:].strip()
            continue
        if not line.startswith("data:"):
            continue
        raw_data = line[5:].strip()
        if not raw_data:
            continue
        now_ms = int(round((clock() - started_monotonic) * 1000))
        if first_event_ms is None:
            first_event_ms = now_ms
        try:
            parsed = json.loads(raw_data)
        except json.JSONDecodeError:
            continue

        method, payload = _unwrap_frame(event_name, parsed)
        if method == "metadata" and isinstance(payload, dict):
            run_id = payload.get("run_id") or run_id
            continue
        if method == "lifecycle" and isinstance(payload, dict):
            if payload.get("run_id"):
                run_id = run_id or str(payload["run_id"])
            if payload.get("event") == "failed":
                terminal_status = "error"
            elif payload.get("event") in {"interrupted", "interrupt"}:
                terminal_status = "interrupted"
            continue
        if method == "error":
            terminal_status = "error"
            if isinstance(payload, dict):
                err_code = str(payload.get("code") or payload.get("error") or "").strip()
                err_msg = str(payload.get("message") or payload.get("detail") or "").strip()
                joined = f"{err_code}: {err_msg}" if (err_code and err_msg) else (err_msg or err_code)
                if joined and not error_message:
                    error_message = joined
            continue
        if isinstance(payload, dict) and payload.get("__interrupt__"):
            normalized = normalize_interrupts(payload["__interrupt__"])
            if normalized:
                interrupts = normalized
                terminal_status = "interrupted"
        if method in {"messages/partial", "messages/metadata", "messages"}:
            has_thinking, has_tool_call = _detect_assistant_signals(payload)
            if has_thinking and first_thinking_ms is None:
                first_thinking_ms = max(0, now_ms)
                _record_first_token(first_thinking_ms)
            if has_tool_call and first_tool_call_ms is None:
                first_tool_call_ms = max(0, now_ms)
                _record_first_token(first_tool_call_ms)
            text = _extract_assistant_text(payload)
            if text:
                if ttft_ms is None and text.strip():
                    ttft_ms = max(0, now_ms)
                    _record_first_token(ttft_ms)
                final_text = text if method == "messages/partial" else final_text + text
        elif method in {"values", "updates"} and isinstance(payload, dict):
            if payload.get("__interrupt__"):
                normalized = normalize_interrupts(payload["__interrupt__"])
                if normalized:
                    interrupts = normalized
                    terminal_status = "interrupted"
            msgs = payload.get("messages")
            if isinstance(msgs, list):
                last_ai = next(
                    (
                        m
                        for m in reversed(msgs)
                        if isinstance(m, dict)
                        and m.get("role", m.get("type")) in {"assistant", "ai"}
                    ),
                    None,
                )
                if last_ai is not None:
                    has_thinking, has_tool_call = _detect_assistant_signals(last_ai)
                    if has_thinking and first_thinking_ms is None:
                        first_thinking_ms = max(0, now_ms)
                        _record_first_token(first_thinking_ms)
                    if has_tool_call and first_tool_call_ms is None:
                        first_tool_call_ms = max(0, now_ms)
                        _record_first_token(first_tool_call_ms)
                text = _extract_assistant_text(msgs)
                if text.strip():
                    if ttft_ms is None:
                        ttft_ms = max(0, now_ms)
                        _record_first_token(ttft_ms)
                    final_text = text

    duration_ms = max(0, int(round((clock() - started_monotonic) * 1000)))
    return SseProbeResult(
        ttft_ms=ttft_ms,
        duration_ms=duration_ms,
        first_event_ms=first_event_ms,
        final_text=final_text,
        terminal_status=terminal_status,
        run_id=run_id,
        interrupts=interrupts,
        first_token_ms=first_token_ms,
        first_thinking_ms=first_thinking_ms,
        first_tool_call_ms=first_tool_call_ms,
        error_message=error_message,
    )

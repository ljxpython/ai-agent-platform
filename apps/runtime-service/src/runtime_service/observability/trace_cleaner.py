"""Deterministic MLflow span cleaner, sensitive redactor, and waterfall extractor."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

_REDACTION_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9._~+/=-]{8,}"), r"\1[REDACTED]"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{10,}\b"), "[REDACTED_API_KEY]"),
    (
        re.compile(
            r"(?i)([\"']?(?:api_?key|secret|token|password|authorization|x-eval-signature|x-assistant-signature)[\"']?\s*[:=]\s*[\"']?)([^\"'\s,;}{]{6,})"
        ),
        r"\1[REDACTED]",
    ),
    (
        re.compile(
            r"([?&](?:token|sig|signature|key|expires|x-amz-[a-z-]+)=)[^&\s]+", re.I
        ),
        r"\1[REDACTED]",
    ),
    (
        re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
        "[REDACTED_EMAIL]",
    ),
    (re.compile(r"(?<![A-Za-z0-9])1[3-9]\d{9}(?![A-Za-z0-9])"), "[REDACTED_PHONE]"),
    (re.compile(r"/Users/[A-Za-z0-9._-]+/"), "<local_home>/"),
    (re.compile(r"/home/[A-Za-z0-9._-]+/"), "<local_home>/"),
    (re.compile(r"[A-Za-z]:\\\\Users\\\\[A-Za-z0-9._-]+\\\\"), "<local_home>/"),
)

_SENSITIVE_KEY_RE = re.compile(
    r"(?:api_?key|secret|password|passwd|token|authorization|cookie|credential|private_key)",
    re.I,
)


def redact_sensitive_text(text: str) -> tuple[str, int]:
    """Redact credentials, PII, and host absolute paths from text."""
    if not text:
        return "", 0
    cleaned = text
    count = 0
    for pattern, repl in _REDACTION_PATTERNS:
        cleaned, hits = pattern.subn(repl, cleaned)
        count += hits
    return cleaned, count


def head_tail_truncate(text: str, max_chars: int = 1500) -> tuple[str, bool]:
    """Keep bounded head and tail slices when text exceeds max_chars."""
    if len(text) <= max_chars:
        return text, False
    head_len = max(120, int(max_chars * 0.6))
    tail_len = max(80, max_chars - head_len - 64)
    line_count = text.count("\n") + 1
    marker = f"\n... [已截断: 原文 {len(text)} 字符 / {line_count} 行] ...\n"
    return f"{text[:head_len]}{marker}{text[-tail_len:]}", True


def _sanitize_value(
    value: Any,
    *,
    max_chars: int = 1500,
    depth: int = 0,
    seen_message_hashes: set[str] | None = None,
) -> tuple[Any, int, int]:
    """Recursively redact sensitive fields, drop noise placeholders, and fold repeated messages.

    Returns (cleaned_value, redaction_count, folded_message_count).
    """
    redactions = 0
    folded = 0
    if depth > 6:
        return "[max_depth_truncated]", 0, 0
    if isinstance(value, str):
        redacted, r_cnt = redact_sensitive_text(value)
        truncated, _ = head_tail_truncate(redacted, max_chars=max_chars)
        return truncated, r_cnt, 0
    if isinstance(value, (int, float, bool)) or value is None:
        return value, 0, 0
    if isinstance(value, list):
        # Fold repeated message history across LLM spans when a list looks like chat messages.
        if (
            seen_message_hashes is not None
            and len(value) > 2
            and all(
                isinstance(x, dict) and ("role" in x or "type" in x or "content" in x)
                for x in value[:3]
            )
        ):
            new_msgs: list[Any] = []
            folded_here = 0
            for item in value:
                digest = hashlib.sha256(
                    json.dumps(
                        item, ensure_ascii=False, sort_keys=True, default=str
                    ).encode("utf-8")
                ).hexdigest()[:16]
                if digest in seen_message_hashes:
                    folded_here += 1
                    continue
                seen_message_hashes.add(digest)
                cleaned_item, r_c, f_c = _sanitize_value(
                    item, max_chars=max_chars, depth=depth + 1, seen_message_hashes=None
                )
                redactions += r_c
                folded += f_c
                new_msgs.append(cleaned_item)
            if folded_here:
                folded += folded_here
                return (
                    [
                        {"_folded_history": f"已折叠前 {folded_here} 条重复历史消息"},
                        *new_msgs[-12:],
                    ],
                    redactions,
                    folded,
                )
            return new_msgs[-12:], redactions, folded

        out_list: list[Any] = []
        for item in value[:20]:
            c_item, r_c, f_c = _sanitize_value(
                item,
                max_chars=max_chars,
                depth=depth + 1,
                seen_message_hashes=seen_message_hashes,
            )
            redactions += r_c
            folded += f_c
            out_list.append(c_item)
        if len(value) > 20:
            out_list.append(f"... [其余 {len(value) - 20} 项已省略]")
        return out_list, redactions, folded

    if isinstance(value, dict):
        if "_runtime_chain_state" in value:
            return {"_dropped_noise": "runtime_chain_state_ref"}, 0, 0
        out_dict: dict[str, Any] = {}
        for k, v in list(value.items())[:40]:
            ks = str(k)
            if _SENSITIVE_KEY_RE.search(ks):
                out_dict[ks] = "[REDACTED]"
                redactions += 1
                continue
            c_v, r_c, f_c = _sanitize_value(
                v,
                max_chars=max_chars,
                depth=depth + 1,
                seen_message_hashes=seen_message_hashes if ks == "messages" else None,
            )
            redactions += r_c
            folded += f_c
            out_dict[ks] = c_v
        return out_dict, redactions, folded

    text, r_cnt = redact_sensitive_text(str(value))
    truncated, _ = head_tail_truncate(text, max_chars=max_chars)
    return truncated, r_cnt, 0


def _span_token_usage(attrs: dict[str, Any]) -> dict[str, int] | None:
    usage = attrs.get("mlflow.chat.tokenUsage") or attrs.get("llm.token_usage")
    if isinstance(usage, str):
        try:
            usage = json.loads(usage)
        except ValueError:
            usage = None
    if not isinstance(usage, dict):
        return None
    out: dict[str, int] = {}
    for key, dest in (
        ("input_tokens", "input_tokens"),
        ("prompt_tokens", "input_tokens"),
        ("output_tokens", "output_tokens"),
        ("completion_tokens", "output_tokens"),
        ("total_tokens", "total_tokens"),
        ("cache_read_input_tokens", "cache_read_tokens"),
    ):
        val = usage.get(key)
        if isinstance(val, int) and dest not in out:
            out[dest] = val
    return out or None


def _is_noise_span(
    name: str,
    span_type: str,
    duration_ms: float,
    status: str,
    *,
    parent_id: str | None = None,
) -> bool:
    if status.upper() == "ERROR":
        return False
    if span_type.upper() != "CHAIN":
        return False
    if duration_ms < 2.0 and name in {
        "ChannelWrite",
        "RunnableSequence",
        "RunnableLambda",
        "RunnableCallable",
        "RunnablePassthrough",
        "_write",
    }:
        return True
    if parent_id is not None and (
        duration_ms < 15.0
        or (
            duration_ms < 50.0
            and any(
                marker in name
                for marker in (
                    "before_model",
                    "after_model",
                    "wrap_model_call",
                    "before_agent",
                    "after_agent",
                    "PatchToolCallsMiddleware",
                )
            )
        )
    ):
        return True
    return False


def clean_mlflow_spans(
    trace_info: Any,
    spans: list[Any],
    *,
    focus: str = "waterfall",
    span_id: str = "",
    offset: int = 0,
    limit: int = 12000,
) -> dict[str, Any]:
    """Transform raw MLflow trace spans into cleaned waterfall, error chain, or span detail."""
    trace_id = str(getattr(trace_info, "trace_id", "") or "")
    trace_state = str(
        getattr(
            getattr(trace_info, "state", None),
            "value",
            getattr(trace_info, "state", ""),
        )
        or ""
    )
    tags = dict(getattr(trace_info, "tags", None) or {})
    meta = dict(getattr(trace_info, "trace_metadata", None) or {})

    raw_spans = list(spans or [])
    start_times = [
        int(s.start_time_ns)
        for s in raw_spans
        if isinstance(getattr(s, "start_time_ns", None), int)
    ]
    end_times = [
        int(s.end_time_ns)
        for s in raw_spans
        if isinstance(getattr(s, "end_time_ns", None), int)
    ]
    min_start = min(start_times) if start_times else 0
    total_ms = (
        round((max(end_times) - min_start) / 1_000_000, 2)
        if start_times and end_times and max(end_times) >= min_start
        else float(getattr(trace_info, "execution_duration", None) or 0.0)
    )

    seen_message_hashes: set[str] = set()
    redacted_count = 0
    dropped_noise_count = 0
    folded_messages_count = 0
    waterfall: list[dict[str, Any]] = []
    error_spans: list[dict[str, Any]] = []
    token_turns: list[dict[str, Any]] = []
    tool_calls_seq: list[tuple[str, str]] = []
    events_summary: list[dict[str, Any]] = []

    ordered_spans = sorted(
        raw_spans,
        key=lambda s: int(getattr(s, "start_time_ns", 0) or 0),
    )

    if focus == "span_detail" and span_id:
        target = next(
            (s for s in ordered_spans if str(getattr(s, "span_id", "")) == span_id),
            None,
        )
        if target is None:
            return {
                "found": False,
                "trace_id": trace_id,
                "span_id": span_id,
                "error": "span_not_found",
            }
        attrs = dict(getattr(target, "attributes", None) or {})
        clean_in, r_in, f_in = _sanitize_value(
            getattr(target, "inputs", None), max_chars=6000
        )
        clean_out, r_out, f_out = _sanitize_value(
            getattr(target, "outputs", None), max_chars=6000
        )
        clean_attrs, r_at, _ = _sanitize_value(attrs, max_chars=1500)
        raw_ev = []
        for ev in getattr(target, "events", None) or ():
            ev_attrs, r_ev, _ = _sanitize_value(
                dict(getattr(ev, "attributes", None) or {}), max_chars=800
            )
            redacted_count += r_ev
            raw_ev.append({"name": getattr(ev, "name", ""), "attributes": ev_attrs})
        detail_obj = {
            "trace_id": trace_id,
            "span_id": span_id,
            "name": str(getattr(target, "name", "")),
            "span_type": str(getattr(target, "span_type", "")),
            "status": str(
                getattr(
                    getattr(target, "status", None),
                    "status_code",
                    getattr(target, "status", ""),
                )
            ),
            "inputs": clean_in,
            "outputs": clean_out,
            "attributes": clean_attrs,
            "events": raw_ev,
        }
        serialized = json.dumps(detail_obj, ensure_ascii=False, indent=2, default=str)
        slice_text = serialized[offset : offset + limit]
        return {
            "found": True,
            "trace_id": trace_id,
            "span_id": span_id,
            "offset": offset,
            "total_characters": len(serialized),
            "truncated": offset + limit < len(serialized),
            "redacted_count": redacted_count + r_in + r_out + r_at,
            "folded_messages_count": f_in + f_out,
            "content": slice_text,
        }

    for sp in ordered_spans:
        sid = str(getattr(sp, "span_id", "") or "")
        pid = str(getattr(sp, "parent_id", "") or "") or None
        name = str(getattr(sp, "name", "") or "")
        stype = str(getattr(sp, "span_type", "") or "")
        st_obj = getattr(sp, "status", None)
        status_code = str(getattr(st_obj, "status_code", st_obj) or "OK")
        status_desc = str(getattr(st_obj, "description", "") or "")
        s_ns = getattr(sp, "start_time_ns", None)
        e_ns = getattr(sp, "end_time_ns", None)
        dur_ms = (
            round((e_ns - s_ns) / 1_000_000, 2)
            if isinstance(s_ns, int) and isinstance(e_ns, int) and e_ns >= s_ns
            else 0.0
        )
        start_offset_ms = (
            round((s_ns - min_start) / 1_000_000, 2)
            if isinstance(s_ns, int) and min_start and s_ns >= min_start
            else 0.0
        )
        if _is_noise_span(name, stype, dur_ms, status_code, parent_id=pid):
            dropped_noise_count += 1
            continue

        attrs = dict(getattr(sp, "attributes", None) or {})
        tok_usage = _span_token_usage(attrs)
        pct = round((dur_ms / total_ms) * 100, 1) if total_ms > 0 else 0.0

        # Track LLM token trajectory and tool repetition patterns.
        if tok_usage or stype.upper() == "CHAT_MODEL" or "LLM" in stype.upper():
            clean_in_prev, r_i, f_i = _sanitize_value(
                getattr(sp, "inputs", None),
                max_chars=400,
                seen_message_hashes=seen_message_hashes,
            )
            redacted_count += r_i
            folded_messages_count += f_i
            if tok_usage:
                token_turns.append({"span_id": sid, "name": name, **tok_usage})
        else:
            clean_in_prev = None

        if stype.upper() == "TOOL":
            clean_tool_in, r_ti, _ = _sanitize_value(
                getattr(sp, "inputs", None), max_chars=240
            )
            redacted_count += r_ti
            arg_digest = hashlib.sha256(
                json.dumps(
                    clean_tool_in, ensure_ascii=False, sort_keys=True, default=str
                ).encode("utf-8")
            ).hexdigest()[:10]
            tool_calls_seq.append((name, arg_digest))

        for ev in getattr(sp, "events", None) or ():
            ev_name = str(getattr(ev, "name", "") or "")
            if ev_name and len(events_summary) < 15:
                ev_attrs, r_ev, _ = _sanitize_value(
                    dict(getattr(ev, "attributes", None) or {}), max_chars=200
                )
                redacted_count += r_ev
                events_summary.append(
                    {"span_id": sid, "event": ev_name, "attrs": ev_attrs}
                )

        err_msg = ""
        if "ERROR" in status_code.upper() or status_desc:
            red_desc, r_d = redact_sensitive_text(status_desc)
            redacted_count += r_d
            err_msg, _ = head_tail_truncate(red_desc, max_chars=400)

        entry = {
            "span_id": sid,
            **({"parent_id": pid} if pid else {}),
            "name": name,
            "span_type": stype,
            "status": status_code,
            "start_offset_ms": start_offset_ms,
            "duration_ms": dur_ms,
            "pct_of_total": pct,
            **({"token_usage": tok_usage} if tok_usage else {}),
            **({"error": err_msg} if err_msg else {}),
        }
        waterfall.append(entry)

        if "ERROR" in status_code.upper():
            c_in, r_ci, f_ci = _sanitize_value(
                getattr(sp, "inputs", None), max_chars=600
            )
            c_out, r_co, f_co = _sanitize_value(
                getattr(sp, "outputs", None), max_chars=600
            )
            redacted_count += r_ci + r_co
            folded_messages_count += f_ci + f_co
            error_spans.append(
                {**entry, "inputs_preview": c_in, "outputs_preview": c_out}
            )
        elif clean_in_prev is not None and focus == "errors":
            pass

    # Detect consecutive repeated identical tool calls (potential loop pattern).
    loop_patterns: list[dict[str, Any]] = []
    if tool_calls_seq:
        cur_pair = tool_calls_seq[0]
        streak = 1
        for pair in tool_calls_seq[1:]:
            if pair == cur_pair:
                streak += 1
            else:
                if streak >= 2:
                    loop_patterns.append(
                        {
                            "tool": cur_pair[0],
                            "args_digest": cur_pair[1],
                            "consecutive_count": streak,
                        }
                    )
                cur_pair = pair
                streak = 1
        if streak >= 2:
            loop_patterns.append(
                {
                    "tool": cur_pair[0],
                    "args_digest": cur_pair[1],
                    "consecutive_count": streak,
                }
            )

    slowest_spans = sorted(waterfall, key=lambda x: x["duration_ms"], reverse=True)[:5]

    return {
        "found": True,
        "trace_id": trace_id,
        "state": trace_state,
        "total_duration_ms": total_ms,
        "cleaning_stats": {
            "raw_span_count": len(raw_spans),
            "kept_span_count": len(waterfall),
            "dropped_noise_count": dropped_noise_count,
            "folded_messages_count": folded_messages_count,
            "redacted_count": redacted_count,
        },
        "trace_tags": {
            k: v
            for k, v in tags.items()
            if k
            in {
                "graph_id",
                "model_id",
                "platform_trace_id",
                "run_id",
                "mlflow.session_id",
            }
        },
        "platform_trace_id": meta.get("platform_trace_id")
        or tags.get("platform_trace_id"),
        "execution_request_id": meta.get("request_id"),
        "slowest_spans": slowest_spans,
        "error_spans": error_spans[:15],
        "loop_patterns": loop_patterns,
        "token_turns": token_turns[:30],
        "events": events_summary[:15],
        "waterfall": waterfall[:50] if focus == "waterfall" else error_spans[:30],
    }

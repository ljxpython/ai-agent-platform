"""Deterministic trace/log cleaner, noise stripper, and run failure clusterer for eval_diagnosis."""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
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

_HIGH_RISK_LOG_RE = re.compile(
    r"(?i)(error|exception|traceback|timeout|timed out|failed|429|502|503|504|loop|oom|out of memory|rate limit|service unavailable|bad gateway)"
)

_INTERNAL_POLLING_200_RE = re.compile(
    r"(?i)(?:"
    r"(?:GET|HEAD)\s+/(?:internal/)?(?:threads|runs)/\S+.*?\b200(?:\s+OK)?\b"
    r"|httpx.*?(?:127\.0\.0\.1|localhost|0\.0\.0\.0)(?::\d+)?/\S+.*?HTTP/\d\.\d[^0-9]*\b200\b"
    r"|HTTP/\d\.\d[^0-9]*\b200\s+OK\b.*?(?:threads|runs|loki/api/v1/query)"
    r")"
)


def _is_noisy_internal_log(msg: str) -> bool:
    """Detect repetitive internal polling / health-check noise such as 200 OK thread status checks."""
    if not msg:
        return True
    if "loki/api/v1/query" in msg or ("httpx" in msg and "3100" in msg):
        return True
    if _INTERNAL_POLLING_200_RE.search(msg):
        return True
    return False


def redact_text(text: str) -> tuple[str, int]:
    """Mask secrets, PII, and absolute local paths."""
    if not text:
        return "", 0
    cleaned = text
    hits_total = 0
    for pattern, repl in _REDACTION_PATTERNS:
        cleaned, hits = pattern.subn(repl, cleaned)
        hits_total += hits
    return cleaned, hits_total


def head_tail_truncate(text: str, max_chars: int = 1500) -> tuple[str, bool]:
    """Preserve head and tail slices when text exceeds max_chars."""
    if len(text) <= max_chars:
        return text, False
    head_len = max(120, int(max_chars * 0.6))
    tail_len = max(80, max_chars - head_len - 64)
    lines = text.count("\n") + 1
    marker = f"\n... [已截断: 原文 {len(text)} 字符 / {lines} 行] ...\n"
    return f"{text[:head_len]}{marker}{text[-tail_len:]}", True


def head_tail_with_error_lines(text: str, max_chars: int = 1400) -> tuple[str, bool]:
    """Truncate long tool/trace text while preserving head, tail, and up to 3 middle error lines."""
    if len(text) <= max_chars:
        return text, False
    head_len = max(120, int(max_chars * 0.45))
    tail_len = max(100, int(max_chars * 0.30))
    head = text[:head_len]
    tail = text[-tail_len:]
    middle = text[head_len : len(text) - tail_len]
    err_lines: list[str] = []
    seen_lines: set[str] = set()
    for line in middle.splitlines():
        s = line.strip()
        if not s or not _HIGH_RISK_LOG_RE.search(s):
            continue
        compact = s[:180] + ("..." if len(s) > 180 else "")
        if compact not in seen_lines:
            seen_lines.add(compact)
            err_lines.append(compact)
            if len(err_lines) >= 3:
                break
    lines = text.count("\n") + 1
    err_block = (
        "\n[中间异常行摘要]\n" + "\n".join(f"- {ln}" for ln in err_lines) + "\n"
        if err_lines
        else "\n"
    )
    marker = f"\n... [已截断: 原文 {len(text)} 字符 / {lines} 行] ...{err_block}"
    combined = f"{head}{marker}{tail}"
    if len(combined) > max_chars + 240:
        return head_tail_truncate(text, max_chars=max_chars)
    return combined, True


def sanitize_structured(
    value: Any, *, max_chars: int = 1200, depth: int = 0
) -> tuple[Any, int]:
    """Recursively redact sensitive fields and truncate overly long strings."""
    if depth > 6:
        return "[max_depth_truncated]", 0
    if isinstance(value, str):
        red, cnt = redact_text(value)
        trunc, _ = head_tail_truncate(red, max_chars=max_chars)
        return trunc, cnt
    if isinstance(value, (int, float, bool)) or value is None:
        return value, 0
    if isinstance(value, list):
        out: list[Any] = []
        cnt = 0
        for item in value[:30]:
            c_item, c_cnt = sanitize_structured(
                item, max_chars=max_chars, depth=depth + 1
            )
            cnt += c_cnt
            out.append(c_item)
        if len(value) > 30:
            out.append(f"... [其余 {len(value) - 30} 项已省略]")
        return out, cnt
    if isinstance(value, dict):
        if "_runtime_chain_state" in value:
            return {"_dropped_noise": "runtime_chain_state_ref"}, 0
        out_dict: dict[str, Any] = {}
        cnt = 0
        for k, v in list(value.items())[:40]:
            ks = str(k)
            if _SENSITIVE_KEY_RE.search(ks):
                out_dict[ks] = "[REDACTED]"
                cnt += 1
                continue
            c_v, c_cnt = sanitize_structured(v, max_chars=max_chars, depth=depth + 1)
            cnt += c_cnt
            out_dict[ks] = c_v
        return out_dict, cnt
    red, cnt = redact_text(str(value))
    trunc, _ = head_tail_truncate(red, max_chars=max_chars)
    return trunc, cnt


def clean_runtime_logs(
    eval_logs: list[dict[str, Any]],
    loki_logs: list[dict[str, Any]],
    *,
    level: str = "WARN_ERROR",
    max_entries: int = 60,
) -> dict[str, Any]:
    """Merge, denoise, redact, and level-filter eval-runner and Loki/system logs."""
    raw_count = len(eval_logs) + len(loki_logs)
    dropped_noise = 0
    redacted_count = 0
    normalized: list[dict[str, Any]] = []
    seen_entries: dict[str, dict[str, Any]] = {}

    want_levels = (
        {"WARN", "WARNING", "ERROR", "CRITICAL"}
        if level.upper() == "WARN_ERROR"
        else None
    )

    def _accept(
        lvl: str, msg: str, source: str, ts: str, extra: dict[str, Any]
    ) -> None:
        nonlocal dropped_noise, redacted_count
        if _is_noisy_internal_log(msg):
            dropped_noise += 1
            return
        upper_lvl = (lvl or "INFO").upper()
        if want_levels and upper_lvl not in want_levels:
            # Always keep explicit exception / HTTP 4xx/5xx / timeout / OOM lines even if marked INFO.
            if not _HIGH_RISK_LOG_RE.search(msg):
                dropped_noise += 1
                return
        red_msg, r_cnt = redact_text(msg)
        redacted_count += r_cnt
        trunc_msg, _ = head_tail_truncate(red_msg, max_chars=400)
        dedup_key = hashlib.sha256(
            f"{source}:{upper_lvl}:{trunc_msg}".encode()
        ).hexdigest()[:16]
        existing = seen_entries.get(dedup_key)
        if existing is not None:
            dropped_noise += 1
            existing["repeat_count"] = int(existing.get("repeat_count") or 1) + 1
            return
        compact_extra = {k: v for k, v in extra.items() if v not in (None, "")}
        clean_extra, e_cnt = sanitize_structured(compact_extra, max_chars=200)
        redacted_count += e_cnt
        entry = {
            "timestamp": ts,
            "source": source,
            "level": upper_lvl,
            "message": trunc_msg,
            **clean_extra,
        }
        seen_entries[dedup_key] = entry
        normalized.append(entry)

    for row in eval_logs:
        _accept(
            str(row.get("level") or "INFO"),
            str(row.get("message") or ""),
            "eval_run_logs",
            str(row.get("created_at") or ""),
            {"seq": row.get("seq"), "case_key": row.get("case_key")},
        )

    for entry in loki_logs:
        raw_line = str(
            entry.get("summary") or entry.get("raw") or entry.get("event") or ""
        )
        _accept(
            str(entry.get("level") or "info"),
            raw_line,
            f"loki:{entry.get('service') or 'system'}",
            str(entry.get("timestamp") or ""),
            {
                "event": entry.get("event") or None,
                "span_id": entry.get("span_id") or None,
                "duration_ms": entry.get("duration_ms"),
            },
        )

    normalized.sort(key=lambda x: str(x.get("timestamp") or ""))
    kept = normalized[-max_entries:]
    return {
        "cleaning_stats": {
            "raw_count": raw_count,
            "kept_count": len(kept),
            "dropped_noise_count": dropped_noise,
            "redacted_count": redacted_count,
        },
        "entries": kept,
    }


def _strip_observation_ids(
    runtime_diagnostics: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Strip opaque internal observation_ids from runtime diagnostics before presenting to agents."""
    clean_diags: list[dict[str, Any]] = []
    for d in runtime_diagnostics:
        if not isinstance(d, dict):
            continue
        dc = dict(d)
        for key in (
            "graph_executions",
            "model_errors",
            "retries",
            "preparations",
            "workspace_executions",
            "loop_detections",
        ):
            items = dc.get(key)
            if isinstance(items, list):
                dc[key] = [
                    {k: v for k, v in it.items() if k != "observation_id"}
                    for it in items
                    if isinstance(it, dict)
                ]
        clean_diags.append(dc)
    return clean_diags


def _detect_fallback_tool_loops(clean_tools: list[Any]) -> list[dict[str, Any]]:
    """Detect consecutive identical tool call streaks as fallback loop evidence."""
    fallback_loops: list[dict[str, Any]] = []
    if not clean_tools:
        return fallback_loops
    prev_sig = None
    streak = 0
    for ev in clean_tools:
        if not isinstance(ev, dict):
            continue
        sig = f"{ev.get('name')}:{hashlib.sha256(json.dumps(ev.get('args') or {}, sort_keys=True, default=str).encode()).hexdigest()[:8]}"
        if sig == prev_sig:
            streak += 1
        else:
            if streak >= 2 and prev_sig:
                fallback_loops.append(
                    {"tool": prev_sig.split(":")[0], "consecutive_count": streak}
                )
            prev_sig = sig
            streak = 1
    if streak >= 2 and prev_sig:
        fallback_loops.append(
            {"tool": prev_sig.split(":")[0], "consecutive_count": streak}
        )
    return fallback_loops


def merge_cleaned_case_trace(
    *,
    case_record: dict[str, Any],
    mlflow_results: list[dict[str, Any]],
    runtime_diagnostics: list[dict[str, Any]],
    focus: str = "waterfall",
) -> dict[str, Any]:
    """Combine MLflow cleaned spans, runtime diagnostics, and whitebox tool/transcript fallback."""
    results = (
        case_record.get("results")
        if isinstance(case_record.get("results"), dict)
        else {}
    )
    tool_events = (
        results.get("tool_events")
        if isinstance(results.get("tool_events"), list)
        else []
    )
    clean_tools, red_tools = sanitize_structured(tool_events, max_chars=500)
    transcript = (
        results.get("transcript") if isinstance(results.get("transcript"), list) else []
    )
    clean_transcript, red_trans = sanitize_structured(transcript, max_chars=500)
    timing = (
        results.get("timing_breakdown")
        if isinstance(results.get("timing_breakdown"), dict)
        else {}
    )

    clean_diags = _strip_observation_ids(runtime_diagnostics)

    available_mlflow_traces = [
        t
        for tr in mlflow_results
        if isinstance(tr, dict)
        for t in (tr.get("traces") or [])
        if isinstance(t, dict)
    ]
    mlflow_availability = (
        "available"
        if available_mlflow_traces
        else (
            mlflow_results[0].get("availability", "not_recorded")
            if mlflow_results and isinstance(mlflow_results[0], dict)
            else "not_recorded"
        )
    )

    fallback_loops = _detect_fallback_tool_loops(clean_tools)

    return {
        "case_key": case_record.get("case_key"),
        "attempt_idx": case_record.get("attempt_idx"),
        "status": case_record.get("status"),
        "error_category": case_record.get("error_category"),
        "thread_id": case_record.get("thread_id"),
        "runtime_run_ids": case_record.get("trace_ids") or [],
        "focus": focus,
        "mlflow_availability": mlflow_availability,
        "mlflow_traces": available_mlflow_traces,
        "runtime_diagnostics": clean_diags,
        "whitebox_fallback": {
            "timing_breakdown": timing,
            "token_usage": case_record.get("token_usage") or {},
            "cost_usd": case_record.get("cost_usd"),
            "loop_signals": results.get("loop_signals", 0),
            "detected_tool_loops": fallback_loops,
            "tool_events": clean_tools,
            "transcript": clean_transcript,
            "redacted_count": red_tools + red_trans,
        },
    }


def _sanitize_packet_text(
    text: Any, *, max_chars: int, preserve_errors: bool = True
) -> tuple[str, int]:
    """Redact text and apply head+tail (optionally preserving middle error lines)."""
    raw = str(text or "")
    if not raw:
        return "", 0
    red, r_cnt = redact_text(raw)
    if preserve_errors:
        trunc, _ = head_tail_with_error_lines(red, max_chars=max_chars)
    else:
        trunc, _ = head_tail_truncate(red, max_chars=max_chars)
    return trunc, r_cnt


def _clean_transcript_items(
    transcript: list[Any], *, max_tool_output_chars: int
) -> tuple[list[dict[str, Any]], int]:
    """Normalize conversation turns chronologically while bounding oversized tool outputs."""
    items: list[dict[str, Any]] = []
    red_cnt = 0
    for idx, raw in enumerate(transcript):
        if not isinstance(raw, dict):
            txt, cnt = _sanitize_packet_text(raw, max_chars=max_tool_output_chars)
            red_cnt += cnt
            items.append({"seq": idx, "content": txt})
            continue
        role = str(raw.get("role") or "")
        is_tool = role == "tool" or bool(raw.get("tool_name") or raw.get("name"))
        max_len = max_tool_output_chars if is_tool else 2500
        cleaned_item: dict[str, Any] = {"seq": idx}
        for k, v in list(raw.items())[:20]:
            ks = str(k)
            if ks == "_runtime_chain_state":
                continue
            if _SENSITIVE_KEY_RE.search(ks):
                cleaned_item[ks] = "[REDACTED]"
                red_cnt += 1
            elif isinstance(v, str):
                txt, cnt = _sanitize_packet_text(v, max_chars=max_len)
                red_cnt += cnt
                cleaned_item[ks] = txt
            else:
                sv, cnt = sanitize_structured(v, max_chars=max_tool_output_chars)
                red_cnt += cnt
                cleaned_item[ks] = sv
        items.append(cleaned_item)
    return items, red_cnt


def _clean_tool_timeline(
    tool_events: list[Any], *, max_tool_output_chars: int
) -> tuple[list[dict[str, Any]], int]:
    """Build concise, redacted chronological tool events without bloated raw payloads."""
    timeline: list[dict[str, Any]] = []
    red_cnt = 0
    for idx, ev in enumerate(tool_events):
        if not isinstance(ev, dict):
            continue
        entry: dict[str, Any] = {
            "seq": idx,
            "name": ev.get("name"),
            "status": ev.get("status"),
        }
        if ev.get("duration_ms") is not None:
            entry["duration_ms"] = ev.get("duration_ms")
        if ev.get("args") is not None:
            args_clean, cnt = sanitize_structured(ev.get("args"), max_chars=600)
            red_cnt += cnt
            entry["args"] = args_clean
        raw_out = ev.get("output") or ev.get("output_preview") or ev.get("error") or ""
        if raw_out:
            out_clean, cnt = _sanitize_packet_text(
                raw_out, max_chars=max_tool_output_chars
            )
            red_cnt += cnt
            entry["output_or_error"] = out_clean
        timeline.append(entry)
    return timeline, red_cnt


def _fold_middle_sequence(
    seq_items: list[dict[str, Any]],
    *,
    budget_chars: int,
    label: str,
) -> tuple[list[dict[str, Any]], int]:
    """Keep first item + tail/error items when sequence exceeds budget_chars."""
    if not seq_items:
        return seq_items, 0
    cur_len = len(json.dumps(seq_items, ensure_ascii=False, default=str))
    if cur_len <= budget_chars or len(seq_items) <= 2:
        return seq_items, 0

    first = seq_items[0]
    rest = seq_items[1:]
    # Always prioritize tail entries and entries containing high-risk/error signals.
    selected_indices: set[int] = set()
    used = len(json.dumps(first, ensure_ascii=False, default=str)) + 160
    # Scan backwards from the end so recent failure turns are preserved first.
    for offset in range(len(rest) - 1, -1, -1):
        cand = rest[offset]
        cand_s = json.dumps(cand, ensure_ascii=False, default=str)
        is_recent = offset >= len(rest) - 3
        is_err = cand.get("status") in {"error", "blocked"} or bool(
            _HIGH_RISK_LOG_RE.search(cand_s)
        )
        if not (is_recent or is_err):
            continue
        if used + len(cand_s) + 4 <= budget_chars:
            selected_indices.add(offset)
            used += len(cand_s) + 4

    kept_tail = [rest[i] for i in sorted(selected_indices)]
    omitted = len(rest) - len(kept_tail)
    marker = {
        "_omitted_middle": True,
        "omitted_count": omitted,
        "note": f"为控制单题包 <= 24,000 字符已折叠中间 {omitted} 条{label}，保留首轮与关键/末轮记录。",
    }
    return [first, marker, *kept_tail], omitted


def build_case_diagnosis_packet(
    *,
    case_spec: dict[str, Any] | None,
    case_record: dict[str, Any],
    target_graph_id: str | None = None,
    target_graph_tools: list[str] | None = None,
    eval_logs: list[dict[str, Any]] | None = None,
    loki_logs: list[dict[str, Any]] | None = None,
    runtime_diagnostics: list[dict[str, Any]] | None = None,
    loki_availability: str = "skipped",
    max_tool_output_chars: int = 1400,
    max_packet_chars: int = 24000,
) -> dict[str, Any]:
    """Build a unified, denoised, 24k-bounded CaseDiagnosisPacket for a single case."""
    results = (
        case_record.get("results")
        if isinstance(case_record.get("results"), dict)
        else {}
    )
    spec = case_spec if isinstance(case_spec, dict) else {}
    red_count = 0

    # 1. eval_rubric: task specification, expectations, scores, and complete judge reasons.
    spec_turns, r_c = sanitize_structured(spec.get("turns") or [], max_chars=2500)
    red_count += r_c
    spec_sim, r_c = sanitize_structured(spec.get("simulation"), max_chars=2000)
    red_count += r_c
    spec_exp, r_c = sanitize_structured(spec.get("expectations") or {}, max_chars=2000)
    red_count += r_c

    raw_metrics = (
        results.get("metrics") if isinstance(results.get("metrics"), list) else []
    )
    clean_metrics: list[dict[str, Any]] = []
    for m in raw_metrics:
        if not isinstance(m, dict):
            continue
        reason_clean, r_c = _sanitize_packet_text(
            m.get("reason") or "", max_chars=2500, preserve_errors=True
        )
        red_count += r_c
        clean_metrics.append(
            {
                "name": m.get("name"),
                "passed": m.get("passed"),
                "score": m.get("score"),
                "reason": reason_clean,
            }
        )

    eval_rubric: dict[str, Any] = {
        "case_key": case_record.get("case_key"),
        "attempt_idx": case_record.get("attempt_idx"),
        "status": case_record.get("status"),
        "error_category": case_record.get("error_category"),
        "rule_passed": case_record.get("rule_passed"),
        "overall_score": case_record.get("overall_score"),
        "target_graph_id": target_graph_id,
        "target_graph_tools": list(target_graph_tools or []),
        "turns": spec_turns,
        "simulation": spec_sim,
        "expectations": spec_exp,
        "metrics": clean_metrics,
    }

    # 2. agent_execution_transcript: clean chronological turns + tool events (head+tail+error lines).
    raw_transcript = (
        results.get("transcript") if isinstance(results.get("transcript"), list) else []
    )
    raw_tools = (
        results.get("tool_events")
        if isinstance(results.get("tool_events"), list)
        else []
    )
    cleaned_transcript, r_c = _clean_transcript_items(
        raw_transcript, max_tool_output_chars=max_tool_output_chars
    )
    red_count += r_c
    cleaned_tools, r_c = _clean_tool_timeline(
        raw_tools, max_tool_output_chars=max_tool_output_chars
    )
    red_count += r_c
    final_answer, r_c = _sanitize_packet_text(
        results.get("final_answer") or "", max_chars=2500
    )
    red_count += r_c

    agent_execution_transcript: dict[str, Any] = {
        "turn_count": len(cleaned_transcript),
        "conversation_turns": cleaned_transcript,
        "tool_events": cleaned_tools,
        "final_answer": final_answer or None,
    }

    # 3. infra_and_error_signals: runtime model_errors/retries + high-risk logs (no 200 OK polling noise).
    clean_diags = _strip_observation_ids(runtime_diagnostics or [])
    model_errors: list[Any] = []
    retries: list[Any] = []
    loop_detections: list[Any] = []
    for d in clean_diags:
        model_errors.extend(d.get("model_errors") or [])
        retries.extend(d.get("retries") or [])
        loop_detections.extend(d.get("loop_detections") or [])
    clean_model_errors, r_c = sanitize_structured(model_errors, max_chars=1200)
    red_count += r_c
    clean_retries, r_c = sanitize_structured(retries, max_chars=800)
    red_count += r_c
    fallback_loops = _detect_fallback_tool_loops(cleaned_tools)

    raw_case_err = (
        results.get("error_message")
        or results.get("error")
        or results.get("safe_error_summary")
        or ""
    )
    case_error_clean, r_c = _sanitize_packet_text(
        raw_case_err, max_chars=max_tool_output_chars
    )
    red_count += r_c

    cleaned_logs = clean_runtime_logs(
        eval_logs or [], loki_logs or [], level="WARN_ERROR", max_entries=30
    )
    red_count += int(cleaned_logs.get("cleaning_stats", {}).get("redacted_count") or 0)
    high_risk_entries = list(cleaned_logs.get("entries") or [])
    has_infra_anomaly = bool(
        clean_model_errors
        or high_risk_entries
        or case_record.get("status") in {"error", "timeout"}
        or (case_error_clean and _HIGH_RISK_LOG_RE.search(case_error_clean))
    )

    infra_and_error_signals: dict[str, Any] = {
        "has_infra_anomaly": has_infra_anomaly,
        "case_error": case_error_clean or None,
        "model_errors": clean_model_errors,
        "retries": clean_retries,
        "loop_detections": loop_detections or fallback_loops,
        "loki_availability": loki_availability,
        "log_cleaning_stats": cleaned_logs.get("cleaning_stats"),
        "high_risk_logs": high_risk_entries,
    }

    # 4. compact_metrics_summary: high-signal numeric facts only (no 99k waterfall).
    compact_metrics_summary: dict[str, Any] = {
        "thread_id": case_record.get("thread_id"),
        "runtime_run_ids": case_record.get("trace_ids") or [],
        "total_duration_ms": case_record.get("duration_ms"),
        "ttft_ms": case_record.get("ttft_ms"),
        "token_usage": case_record.get("token_usage") or {},
        "cost_usd": case_record.get("cost_usd"),
        "loop_signals": results.get("loop_signals", 0),
        "timing_breakdown": results.get("timing_breakdown") or {},
    }

    packet: dict[str, Any] = {
        "eval_rubric": eval_rubric,
        "agent_execution_transcript": agent_execution_transcript,
        "infra_and_error_signals": infra_and_error_signals,
        "compact_metrics_summary": compact_metrics_summary,
    }

    # Bound total packet size to max_packet_chars (default 24,000), prioritizing rubric & infra signals.
    omitted_turns = 0
    omitted_tools = 0
    packet_truncated = False
    serialized_len = len(json.dumps(packet, ensure_ascii=False, default=str))
    if serialized_len > max_packet_chars:
        packet_truncated = True
        fixed_shell = {
            "eval_rubric": eval_rubric,
            "infra_and_error_signals": infra_and_error_signals,
            "compact_metrics_summary": compact_metrics_summary,
            "final_answer": final_answer or None,
        }
        shell_len = len(json.dumps(fixed_shell, ensure_ascii=False, default=str))
        remaining = max(2400, max_packet_chars - shell_len - 800)
        turn_budget = int(remaining * 0.6)
        tool_budget = max(800, remaining - turn_budget)
        folded_turns, omitted_turns = _fold_middle_sequence(
            cleaned_transcript, budget_chars=turn_budget, label="对话轮次"
        )
        folded_tools, omitted_tools = _fold_middle_sequence(
            cleaned_tools, budget_chars=tool_budget, label="工具调用"
        )
        agent_execution_transcript["conversation_turns"] = folded_turns
        agent_execution_transcript["tool_events"] = folded_tools
        serialized_len = len(json.dumps(packet, ensure_ascii=False, default=str))
        # Second-pass tighter truncation if first+tail items alone still blow budget.
        if serialized_len > max_packet_chars:
            for item in agent_execution_transcript["conversation_turns"]:
                for k, v in list(item.items()):
                    if isinstance(v, str) and len(v) > 650:
                        item[k], _ = head_tail_truncate(v, max_chars=650)
            for item in agent_execution_transcript["tool_events"]:
                for k, v in list(item.items()):
                    if isinstance(v, str) and len(v) > 650:
                        item[k], _ = head_tail_truncate(v, max_chars=650)
            serialized_len = len(json.dumps(packet, ensure_ascii=False, default=str))

    packet["packet_meta"] = {
        "max_packet_chars": max_packet_chars,
        "actual_chars": serialized_len,
        "truncated": packet_truncated,
        "omitted_turns": omitted_turns,
        "omitted_tool_events": omitted_tools,
        "redacted_count": red_count,
    }
    return packet


def cluster_run_failures(
    run_dict: dict[str, Any], cases: list[dict[str, Any]]
) -> dict[str, Any]:
    """Aggregate global failure distribution, failing metrics, error tools, and latency/token outliers."""
    status_counts = Counter(str(c.get("status") or "unknown") for c in cases)
    err_cat_counts = Counter(
        str(c.get("error_category") or "none")
        for c in cases
        if c.get("status") != "completed"
        or (c.get("error_category") and c.get("error_category") != "none")
    )
    failed_metric_counts: Counter[str] = Counter()
    failed_metric_samples: dict[str, list[str]] = {}
    failing_tool_counts: Counter[str] = Counter()
    failing_cases_brief: list[dict[str, Any]] = []
    loop_cases: list[str] = []

    for c in cases:
        res = c.get("results") if isinstance(c.get("results"), dict) else {}
        metrics = res.get("metrics") if isinstance(res.get("metrics"), list) else []
        tool_events = (
            res.get("tool_events") if isinstance(res.get("tool_events"), list) else []
        )
        case_key = str(c.get("case_key") or "")
        bad_metrics: list[str] = []
        bad_metric_details: list[dict[str, Any]] = []
        for m in metrics:
            if isinstance(m, dict) and m.get("passed") is False:
                mname = str(m.get("name") or "unknown")
                bad_metrics.append(mname)
                failed_metric_counts[mname] += 1
                failed_metric_samples.setdefault(mname, [])
                if (
                    case_key not in failed_metric_samples[mname]
                    and len(failed_metric_samples[mname]) < 5
                ):
                    failed_metric_samples[mname].append(case_key)
                if len(bad_metric_details) < 3:
                    raw_reason = str(m.get("reason") or "").strip()
                    red_reason, _ = redact_text(raw_reason)
                    trunc_reason, _ = head_tail_truncate(red_reason, max_chars=180)
                    detail_item: dict[str, Any] = {"metric": mname}
                    if m.get("score") is not None:
                        detail_item["score"] = m.get("score")
                    if trunc_reason:
                        detail_item["reason"] = trunc_reason
                    bad_metric_details.append(detail_item)
        first_err_tool = ""
        for ev in tool_events:
            if isinstance(ev, dict) and ev.get("status") in {"error", "blocked"}:
                failing_tool_counts[f"{ev.get('name')}[{ev.get('status')}]"] += 1
                if not first_err_tool:
                    preview = str(
                        ev.get("output_preview") or ev.get("error") or ""
                    ).strip()
                    first_err_tool = (
                        f"{ev.get('name')}[{ev.get('status')}]: {preview}"
                        if preview
                        else f"{ev.get('name')}[{ev.get('status')}]"
                    )
        if (res.get("loop_signals") or 0) > 0:
            loop_cases.append(case_key)
        if c.get("status") != "completed" or c.get("rule_passed") is False:
            raw_err = str(
                res.get("error_message")
                or res.get("error")
                or res.get("safe_error_summary")
                or first_err_tool
                or ""
            ).strip()
            red_err, _ = redact_text(raw_err)
            err_summary, _ = head_tail_truncate(red_err, max_chars=180)
            est_packet_chars = min(
                24000,
                max(
                    1200,
                    len(json.dumps(res, ensure_ascii=False, default=str))
                    + len(
                        json.dumps(bad_metric_details, ensure_ascii=False, default=str)
                    )
                    + 900,
                ),
            )
            brief_item: dict[str, Any] = {
                "case_key": case_key,
                "attempt_idx": c.get("attempt_idx"),
                "status": c.get("status"),
                "error_category": c.get("error_category"),
                "overall_score": c.get("overall_score"),
                "ttft_ms": c.get("ttft_ms"),
                "duration_ms": c.get("duration_ms"),
                "failed_metrics": bad_metrics,
                "failed_metric_reasons": bad_metric_details,
                "loop_signals": res.get("loop_signals", 0),
                "has_trace": bool(c.get("thread_id") and (c.get("trace_ids") or [])),
                "estimated_packet_chars": est_packet_chars,
            }
            if err_summary:
                brief_item["error_summary"] = err_summary
            failing_cases_brief.append(brief_item)

    ttft_outliers = sorted(
        [
            {
                "case_key": c.get("case_key"),
                "ttft_ms": c.get("ttft_ms"),
                "duration_ms": c.get("duration_ms"),
            }
            for c in cases
            if isinstance(c.get("ttft_ms"), (int, float))
        ],
        key=lambda x: x["ttft_ms"],
        reverse=True,
    )[:5]
    token_outliers = sorted(
        [
            {
                "case_key": c.get("case_key"),
                "total_tokens": (c.get("token_usage") or {}).get("total_tokens"),
                "cost_usd": c.get("cost_usd"),
            }
            for c in cases
            if isinstance(
                (c.get("token_usage") or {}).get("total_tokens"), (int, float)
            )
        ],
        key=lambda x: x["total_tokens"],
        reverse=True,
    )[:5]

    result: dict[str, Any] = {
        "run_id": run_dict.get("id"),
        "suite_id": run_dict.get("suite_id"),
        "suite_name": run_dict.get("suite_name"),
        "target_graph_id": run_dict.get("target_graph_id"),
        "target_model_name": run_dict.get("target_model_name"),
        "status": run_dict.get("status"),
        "total_case_attempts": len(cases),
        "status_distribution": dict(status_counts),
        "error_category_distribution": dict(err_cat_counts),
        "failed_metrics_cluster": [
            {"metric": k, "count": v, "sample_cases": failed_metric_samples.get(k, [])}
            for k, v in failed_metric_counts.most_common(12)
        ],
        "failing_or_blocked_tools": [
            {"tool_status": k, "count": v}
            for k, v in failing_tool_counts.most_common(10)
        ],
        "loop_detected_cases": loop_cases[:20],
        "ttft_outliers_top5": ttft_outliers,
        "token_outliers_top5": token_outliers,
        "failing_cases": [],
    }
    raw_items = failing_cases_brief[:40]
    compact_items = [
        {
            **{
                k: v
                for k, v in item.items()
                if k not in {"failed_metric_reasons", "error_summary"}
            },
            "reasons_omitted_for_budget": True,
        }
        for item in raw_items
    ]
    base_len = len(json.dumps(result, ensure_ascii=False, default=str))
    compact_lens = [
        len(json.dumps(ci, ensure_ascii=False, default=str)) + 2 for ci in compact_items
    ]
    detail_budget = max(0, 13400 - base_len - sum(compact_lens))
    bounded_failing_cases: list[dict[str, Any]] = []
    for item, compact_item, compact_len in zip(
        raw_items, compact_items, compact_lens, strict=False
    ):
        full_len = len(json.dumps(item, ensure_ascii=False, default=str)) + 2
        extra = max(0, full_len - compact_len)
        if extra <= detail_budget:
            bounded_failing_cases.append(item)
            detail_budget -= extra
        else:
            bounded_failing_cases.append(compact_item)
    result["failing_cases"] = bounded_failing_cases
    return result

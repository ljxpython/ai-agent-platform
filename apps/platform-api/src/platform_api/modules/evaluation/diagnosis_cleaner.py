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
    max_entries: int = 100,
) -> dict[str, Any]:
    """Merge, denoise, redact, and level-filter eval-runner and Loki/system logs."""
    raw_count = len(eval_logs) + len(loki_logs)
    dropped_noise = 0
    redacted_count = 0
    normalized: list[dict[str, Any]] = []
    seen_hashes: set[str] = set()

    want_levels = (
        {"WARN", "WARNING", "ERROR", "CRITICAL"}
        if level.upper() == "WARN_ERROR"
        else None
    )

    def _accept(
        lvl: str, msg: str, source: str, ts: str, extra: dict[str, Any]
    ) -> None:
        nonlocal dropped_noise, redacted_count
        upper_lvl = (lvl or "INFO").upper()
        if want_levels and upper_lvl not in want_levels:
            # Always keep explicit exception / HTTP 4xx/5xx / timeout lines even if marked INFO.
            if not re.search(
                r"(?i)(error|exception|timeout|failed|429|502|503|504|loop)", msg
            ):
                dropped_noise += 1
                return
        if "loki/api/v1/query" in msg or ("httpx" in msg and "3100" in msg):
            dropped_noise += 1
            return
        red_msg, r_cnt = redact_text(msg)
        redacted_count += r_cnt
        trunc_msg, _ = head_tail_truncate(red_msg, max_chars=600)
        dedup_key = hashlib.sha256(
            f"{source}:{upper_lvl}:{trunc_msg}".encode()
        ).hexdigest()[:16]
        if dedup_key in seen_hashes:
            dropped_noise += 1
            return
        seen_hashes.add(dedup_key)
        clean_extra, e_cnt = sanitize_structured(extra, max_chars=240)
        redacted_count += e_cnt
        normalized.append(
            {
                "timestamp": ts,
                "source": source,
                "level": upper_lvl,
                "message": trunc_msg,
                **clean_extra,
            }
        )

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

    # Strip opaque internal observation_ids from runtime diagnostics before presenting to agent.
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

    # Detect consecutive tool loops even from whitebox tool_events as fallback.
    fallback_loops: list[dict[str, Any]] = []
    if clean_tools:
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
        for ev in tool_events:
            if isinstance(ev, dict) and ev.get("status") in {"error", "blocked"}:
                failing_tool_counts[f"{ev.get('name')}[{ev.get('status')}]"] += 1
        if (res.get("loop_signals") or 0) > 0:
            loop_cases.append(case_key)
        if c.get("status") != "completed" or c.get("rule_passed") is False:
            failing_cases_brief.append(
                {
                    "case_key": case_key,
                    "attempt_idx": c.get("attempt_idx"),
                    "status": c.get("status"),
                    "error_category": c.get("error_category"),
                    "overall_score": c.get("overall_score"),
                    "ttft_ms": c.get("ttft_ms"),
                    "duration_ms": c.get("duration_ms"),
                    "failed_metrics": bad_metrics,
                    "loop_signals": res.get("loop_signals", 0),
                    "has_trace": bool(
                        c.get("thread_id") and (c.get("trace_ids") or [])
                    ),
                }
            )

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

    return {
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
        "failing_cases": failing_cases_brief[:40],
    }

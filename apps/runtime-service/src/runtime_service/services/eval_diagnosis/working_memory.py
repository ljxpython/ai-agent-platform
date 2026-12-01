"""Working memory state and configuration for eval_diagnosis."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Annotated, Any, NotRequired

from deepagents.graph import DeepAgentState
from langchain.agents.middleware.types import PrivateStateAttr
from langchain_core.messages import ToolMessage

from runtime_service.middlewares.working_memory import (
    WorkingMemoryMiddleware as _BaseWorkingMemoryMiddleware,
)
from runtime_service.middlewares.working_memory import (
    WorkingMemoryProfile,
    append_unique,
    compact_text,
    message_text,
)

_CASE_KEY_RE = re.compile(r"case_key[:=\s`\"'\uFF1A]+([a-zA-Z0-9_.-]{1,128})")
_LAYER_RE = re.compile(
    r"\b(infra_error|eval_artifact_issue|data_gap|retrieval_gap|reasoning_gap)\b"
)


class EvalDiagnosisState(DeepAgentState):
    """Shared state for eval_diagnosis preserving DeltaChannel."""

    diagnosis_working_memory: NotRequired[Annotated[dict[str, Any], PrivateStateAttr]]


def _extract_diagnosis_tool_fact(
    message: ToolMessage,
    facts: list[str],
    gaps: list[str],
    pinned: dict[str, list[str]],
) -> None:
    raw = message_text(message).strip()
    if not raw or not raw.startswith("{"):
        return
    try:
        payload = json.loads(raw)
    except ValueError:
        return
    if not isinstance(payload, Mapping):
        return

    tool_name = getattr(message, "name", "") or "tool"
    if payload.get("ok") is False and payload.get("error"):
        append_unique(
            gaps, f"{tool_name}: {compact_text(str(payload['error']), 90)}", limit=4
        )
        return

    for key in (
        "run_id",
        "baseline_run_id",
        "candidate_run_id",
        "case_key",
        "trace_id",
    ):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            append_unique(pinned.setdefault(key, []), val.strip(), limit=3)

    if tool_name == "emit_optimization_plan":
        plan = payload.get("optimization_plan")
        if isinstance(plan, Mapping):
            layer = str(plan.get("root_cause_layer") or "").strip()
            title = str(plan.get("title") or "").strip()
            if layer:
                append_unique(pinned.setdefault("root_cause_layer", []), layer, limit=3)
            if title:
                append_unique(
                    facts, f"已输出优化方案: {compact_text(title, 60)}", limit=6
                )

    if tool_name == "read_case_diagnosis_packet":
        rubric = payload.get("eval_rubric")
        if isinstance(rubric, Mapping):
            ck = str(rubric.get("case_key") or "").strip()
            if ck:
                append_unique(pinned.setdefault("case_key", []), ck, limit=6)
        infra = payload.get("infra_and_error_signals")
        if isinstance(infra, Mapping) and infra.get("has_infra_anomaly"):
            case_err = str(infra.get("case_error") or "").strip()
            m_errs = infra.get("model_errors")
            err_hint = case_err or (
                str(m_errs[0])
                if isinstance(m_errs, list) and m_errs
                else "infra_anomaly"
            )
            append_unique(
                facts,
                f"诊断包异常[{rubric.get('case_key') if isinstance(rubric, Mapping) else '?'}]: {compact_text(err_hint, 70)}",
                limit=6,
            )
    elif tool_name == "fetch_cleaned_agent_trace":
        diag = payload.get("runtime_diagnostics")
        if isinstance(diag, Mapping):
            model_errors = diag.get("model_errors")
            if isinstance(model_errors, list) and model_errors:
                first = model_errors[0]
                if isinstance(first, Mapping):
                    stage = str(first.get("error_stage") or "").strip()
                    summary = str(first.get("safe_error_summary") or "").strip()
                    if stage or summary:
                        append_unique(
                            facts,
                            f"Trace 异常 stage={stage or 'unknown'} summary={compact_text(summary, 70)}",
                            limit=6,
                        )
    elif tool_name == "analyze_run_failures" and payload.get("total_cases") is not None:
        append_unique(
            facts,
            f"失败聚类 total={payload.get('total_cases')} failed={payload.get('failed_cases')}",
            limit=6,
        )


DIAGNOSIS_MEMORY_PROFILE = WorkingMemoryProfile(
    state_key="diagnosis_working_memory",
    extra_patterns=(
        ("case_key", _CASE_KEY_RE),
        ("root_cause_layer", _LAYER_RE),
    ),
    fact_extractor=_extract_diagnosis_tool_fact,
    anchor_header=(
        "诊断工作记忆锚点（持久保留初始排查目标、评测/用例编号及已查实 Trace/Log 证据；即使对话历史已被压缩，后续优化建议与权衡仍须紧扣以下上下文）：\n"
    ),
)


class DiagnosisWorkingMemoryMiddleware(_BaseWorkingMemoryMiddleware):
    """Working memory middleware bound to EvalDiagnosisState."""

    def __init__(self) -> None:
        super().__init__(DIAGNOSIS_MEMORY_PROFILE, state_schema=EvalDiagnosisState)

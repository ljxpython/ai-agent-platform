"""Schemas and normalized DTO builders for eval_diagnosis."""

from __future__ import annotations

import json
import re
from typing import Any, Literal, TypedDict

from pydantic import BaseModel, Field, field_validator

ROOT_CAUSE_LAYERS: frozenset[str] = frozenset(
    {
        "eval_artifact_issue",
        "infra_error",
        "data_gap",
        "retrieval_gap",
        "reasoning_gap",
    }
)
JUDGE_VALIDITIES: frozenset[str] = frozenset(
    {"accurate", "too_strict", "standard_mismatch"}
)


class CaseAuditReport(TypedDict):
    """Structured per-case audit contract returned by case_auditor subagents."""

    case_key: str
    root_cause_layer: Literal[
        "eval_artifact_issue",
        "infra_error",
        "data_gap",
        "retrieval_gap",
        "reasoning_gap",
    ]
    judge_validity: Literal["accurate", "too_strict", "standard_mismatch"]
    broken_turn: str
    evidence_quotes: list[str]
    minimal_fix_target: str


class CaseAuditReportSchema(BaseModel):
    """Pydantic schema backing StructuredOutputGuardMiddleware on case_auditor."""

    case_key: str = Field(..., min_length=1)
    root_cause_layer: Literal[
        "eval_artifact_issue",
        "infra_error",
        "data_gap",
        "retrieval_gap",
        "reasoning_gap",
    ]
    judge_validity: Literal["accurate", "too_strict", "standard_mismatch"]
    broken_turn: str = Field(..., min_length=1)
    evidence_quotes: list[str] = Field(..., min_length=1)
    minimal_fix_target: str = Field(..., min_length=1)

    @field_validator("case_key", "broken_turn", "minimal_fix_target")
    @classmethod
    def _strip_non_empty(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("must not be empty")
        return cleaned

    @field_validator("evidence_quotes")
    @classmethod
    def _clean_quotes(cls, values: list[str]) -> list[str]:
        cleaned = [str(item).strip() for item in values if str(item).strip()][:5]
        if not cleaned:
            raise ValueError("must contain at least one non-empty quote")
        return cleaned


def build_case_audit_fallback(
    raw_text: str, errors: list[dict[str, str]]
) -> dict[str, Any]:
    """Produce a schema-valid fallback report if case_auditor fails all JSON repair attempts."""
    err_summary = (
        "; ".join(
            f"{item.get('loc', '<root>')}: {item.get('msg', 'invalid')}"
            for item in errors[:3]
        )
        or "structured output validation exhausted"
    )
    snippet = re.sub(r"\s+", " ", raw_text or "").strip()[:180]
    quotes = [f"structured_output_guard_fallback: {err_summary}"]
    if snippet:
        quotes.append(f"raw_excerpt: {snippet}")
    return {
        "case_key": "unknown",
        "root_cause_layer": "reasoning_gap",
        "judge_validity": "standard_mismatch",
        "broken_turn": "case_auditor 输出未通过结构化校验，已触发安全降级",
        "evidence_quotes": quotes,
        "minimal_fix_target": "复核该 case 的原始诊断 packet 并检查结构化输出提示词",
    }


def parse_case_audit_report(raw: str | dict[str, Any]) -> CaseAuditReport:
    """Parse and validate a JSON CaseAuditReport string or dict emitted by case_auditor."""
    data: Any
    if isinstance(raw, dict):
        data = raw
    else:
        text = str(raw or "").strip()
        fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
        if fenced:
            text = fenced.group(1)
        elif "{" in text and "}" in text:
            text = text[text.find("{") : text.rfind("}") + 1]
        data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("CaseAuditReport must be a JSON object")
    case_key = str(data.get("case_key") or "").strip()
    if not case_key:
        raise ValueError("CaseAuditReport missing case_key")
    layer = str(data.get("root_cause_layer") or "").strip()
    if layer not in ROOT_CAUSE_LAYERS:
        raise ValueError(f"Invalid root_cause_layer: {layer!r}")
    validity = str(data.get("judge_validity") or "").strip()
    if validity not in JUDGE_VALIDITIES:
        raise ValueError(f"Invalid judge_validity: {validity!r}")
    broken_turn = str(data.get("broken_turn") or "").strip()
    quotes_raw = data.get("evidence_quotes")
    quotes = (
        [str(q).strip() for q in quotes_raw if str(q).strip()]
        if isinstance(quotes_raw, list)
        else []
    )
    if not broken_turn or not quotes:
        raise ValueError("CaseAuditReport missing broken_turn or evidence_quotes")
    minimal_fix = str(data.get("minimal_fix_target") or "").strip()
    if not minimal_fix:
        raise ValueError("CaseAuditReport missing minimal_fix_target")
    return {
        "case_key": case_key,
        "root_cause_layer": layer,  # type: ignore[typeddict-item]
        "judge_validity": validity,  # type: ignore[typeddict-item]
        "broken_turn": broken_turn,
        "evidence_quotes": quotes[:5],
        "minimal_fix_target": minimal_fix,
    }


class OptimizationActionItem(TypedDict, total=False):
    area: str
    change: str
    diff: str


def normalize_optimization_action_items(
    action_items: list[OptimizationActionItem],
) -> list[dict[str, str]]:
    """Normalize LLM-emitted action items into canonical {area, change, diff?} dicts."""
    normalized: list[dict[str, str]] = []
    for raw_item in action_items[:8]:
        if not isinstance(raw_item, dict):
            continue
        area = str(
            raw_item.get("area")
            or raw_item.get("category")
            or raw_item.get("module")
            or raw_item.get("priority")
            or raw_item.get("优先级")
            or raw_item.get("归属")
            or "agent"
        )
        change = str(
            raw_item.get("change")
            or raw_item.get("action")
            or raw_item.get("description")
            or raw_item.get("summary")
            or raw_item.get("title")
            or raw_item.get("动作")
            or raw_item.get("改法")
            or raw_item.get("描述")
            or ""
        )
        diff = str(
            raw_item.get("diff")
            or raw_item.get("example")
            or raw_item.get("before_after")
            or ""
        )
        if not change and raw_item:
            change = "；".join(
                f"{k}: {v}"
                for k, v in raw_item.items()
                if k not in {"area", "diff"} and v
            )
        normalized.append(
            {"area": area, "change": change, **({"diff": diff} if diff else {})}
        )
    return normalized

"""Outer Critic checking KB grounding, unified clarification, and cross-domain fact conflicts."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from runtime_service.services.enterprise_workflow_hybrid.schemas import (
    ClarificationRequest,
    CriticConflict,
    CriticReport,
    KbStatus,
)

_ORAL_ASSURANCE_MARKERS = (
    "未动",
    "未修改",
    "未调整",
    "没有变更",
    "保持不变",
    "已全部完成",
    "收尾完成",
)
_HIGH_RISK_FACT_MARKERS = (
    "LAW-RED",
    "赔偿",
    "转包",
    "风险",
    "blocked",
    "阻塞",
    "超支",
    "violation",
)


def _evaluate_kb_status(
    dag_results: Mapping[str, Mapping[str, Any]], require_kb: bool
) -> KbStatus:
    kb_records = [
        rec for rec in dag_results.values() if rec.get("domain") == "knowledge"
    ]
    if not kb_records:
        return "unbound" if require_kb else "unbound"
    statuses = {str(rec.get("status") or "") for rec in kb_records}
    if "ok" in statuses:
        return "ok"
    if "error" in statuses:
        return "error"
    if "unbound" in statuses:
        return "unbound"
    return "no_hit"


def _collect_clarifications(
    dag_results: Mapping[str, Mapping[str, Any]],
) -> ClarificationRequest | None:
    prompts: list[str] = []
    options: list[str] = []
    task_ids: list[str] = []

    for tid, rec in dag_results.items():
        status = str(rec.get("status") or "")
        data = rec.get("data") if isinstance(rec.get("data"), Mapping) else {}
        ambiguous = bool(isinstance(data, Mapping) and data.get("ambiguous"))
        if status != "needs_clarification" and not ambiguous:
            continue
        task_ids.append(tid)
        prompt = str(
            rec.get("clarification_prompt")
            or (data.get("clarification_prompt") if isinstance(data, Mapping) else "")
            or rec.get("message")
            or ""
        ).strip()
        if prompt:
            prompts.append(prompt)
        raw_opts = rec.get("clarification_options") or (
            data.get("clarification_options") if isinstance(data, Mapping) else []
        )
        if isinstance(raw_opts, list):
            for opt in raw_opts:
                text = str(opt).strip()
                if text and text not in options:
                    options.append(text)

    if not task_ids:
        return None
    merged_prompt = (
        "；".join(dict.fromkeys(prompts)) or "请进一步确认歧义对象或缺失关键参数。"
    )
    return ClarificationRequest(
        prompt=merged_prompt[:500],
        options=options[:10],
        source_task_ids=task_ids[:8],
    )


def _detect_cross_domain_conflicts(
    dag_results: Mapping[str, Mapping[str, Any]],
    pending_writes: Sequence[Mapping[str, Any]],
) -> list[CriticConflict]:
    conflicts: list[CriticConflict] = []

    oral_claims: list[tuple[str, str]] = []
    high_risk_facts: list[tuple[str, str]] = []
    calendar_conflicts: list[tuple[str, str]] = []

    for tid, rec in dag_results.items():
        domain = str(rec.get("domain") or "")
        data = rec.get("data") if isinstance(rec.get("data"), Mapping) else {}
        blob = f"{rec.get('summary', '')} {rec.get('message', '')} {data}"
        if domain in {"email", "meeting"} and any(
            m in blob for m in _ORAL_ASSURANCE_MARKERS
        ):
            oral_claims.append((tid, blob[:160]))
        if (
            domain == "meeting"
            and isinstance(data, Mapping)
            and data.get("has_conflict")
        ):
            calendar_conflicts.append(
                (tid, str(data.get("conflict_summary") or "会议时间冲突"))
            )

        facts = rec.get("facts") or []
        if isinstance(facts, list):
            for fact in facts:
                if not isinstance(fact, Mapping):
                    continue
                fact_text = (
                    f"{fact.get('entity_id')} {fact.get('field')}={fact.get('value')} "
                    f"[{fact.get('source_ref')}]"
                )
                if any(marker in fact_text for marker in _HIGH_RISK_FACT_MARKERS):
                    high_risk_facts.append((tid, fact_text[:180]))
        if isinstance(data, Mapping) and (
            data.get("blocked") is True or str(data.get("risk_level") or "") == "high"
        ):
            high_risk_facts.append(
                (tid, f"{domain}:{data.get('block_reason') or 'high_risk'}")
            )

    if oral_claims and high_risk_facts:
        conflicts.append(
            CriticConflict(
                code="cross_system_fact_mismatch",
                severity="blocking",
                message=(
                    f"跨系统事实时序/表述冲突：沟通记录称“{oral_claims[0][1][:80]}”，"
                    f"但结构化核验事实指出：{high_risk_facts[0][1][:100]}"
                ),
                evidence_refs=[oral_claims[0][0], high_risk_facts[0][0]],
            )
        )

    for tid, reason in calendar_conflicts:
        if any(pw.get("tool_name") == "schedule_meeting" for pw in pending_writes):
            conflicts.append(
                CriticConflict(
                    code="calendar_conflict",
                    severity="warning",
                    message=f"日程冲突提醒：{reason}",
                    evidence_refs=[tid],
                )
            )

    for pw in pending_writes:
        args = pw.get("args") if isinstance(pw.get("args"), Mapping) else {}
        applicant = str(args.get("applicant_emp_id") or "").strip()
        approver = str(args.get("approver_emp_id") or "").strip()
        if applicant and approver and applicant == approver:
            conflicts.append(
                CriticConflict(
                    code="self_approval_conflict",
                    severity="blocking",
                    message=f"合规利益冲突：申请人与审批人不可为同一员工（{applicant}）。",
                    evidence_refs=[str(pw.get("task_id") or pw.get("tool_name"))],
                )
            )

    return conflicts


def audit_hybrid_execution(
    *,
    dag_results: Mapping[str, Mapping[str, Any]],
    pending_writes: Sequence[Mapping[str, Any]],
    require_kb_grounding: bool,
    replan_count: int,
    clarification_count: int,
) -> CriticReport:
    """Run deterministic Critic verification over direct results and SubAgentResult.facts."""
    kb_status = _evaluate_kb_status(dag_results, require_kb_grounding)
    if require_kb_grounding and kb_status != "ok":
        return CriticReport(
            verdict="kb_blocked",
            kb_status=kb_status,
            summary_notes=[
                f"知识库接地校验未通过（kb_status={kb_status}），已拒绝生成无依据制度结论。"
            ],
        )

    clarification = _collect_clarifications(dag_results)
    if clarification is not None and clarification_count < 2:
        return CriticReport(
            verdict="clarify",
            kb_status=kb_status,
            clarification=clarification,
        )

    conflicts = _detect_cross_domain_conflicts(dag_results, pending_writes)
    notes: list[str] = []
    for tid, rec in dag_results.items():
        if rec.get("status") == "error":
            notes.append(
                f"任务 {tid}（{rec.get('tool_name')}）执行失败：{rec.get('error_detail') or 'unknown'}"
            )
        if rec.get("blocked_write_notes"):
            notes.extend(str(item) for item in rec["blocked_write_notes"])

    _ = replan_count
    return CriticReport(
        verdict="pass",
        kb_status=kb_status,
        conflicts=conflicts,
        summary_notes=notes[:8],
    )

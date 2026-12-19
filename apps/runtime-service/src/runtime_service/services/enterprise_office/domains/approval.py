"""Approval workflow vertical domain: DOA validation, history query, and HITL submission."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, Field

from runtime_service.services.enterprise_office.domain_registry import (
    DomainSpec,
    DomainToolSpec,
)
from runtime_service.services.enterprise_office.domains._helpers import (
    decode_json_dict,
    next_record_id,
    utc_now_iso,
    validate_args,
)
from runtime_service.services.enterprise_office.mock_store import get_mock_store

_CATEGORY_REQUIRED_FIELDS: dict[str, tuple[str, ...]] = {
    "project_change": ("project_id", "delay_days", "reason", "approver_emp_id"),
    "travel_expense": ("amount", "city", "reason", "approver_emp_id"),
    "leave_override": (
        "project_id",
        "leave_days",
        "backup_emp_id",
        "reason",
        "approver_emp_id",
    ),
    "security_exception": ("project_id", "reason", "approver_emp_id"),
    "external_comm": ("reason", "approver_emp_id"),
}


class QueryApprovalsInput(BaseModel):
    applicant_emp_id: str | None = None
    status: str | None = None


class ValidateApprovalPayloadInput(BaseModel):
    category: str = Field(min_length=1, max_length=64)
    payload: dict[str, Any] = Field(default_factory=dict)


class SubmitApprovalInput(BaseModel):
    category: str = Field(min_length=1, max_length=64)
    project_id: str | None = None
    applicant_emp_id: str = Field(min_length=1, max_length=64)
    approver_emp_id: str = Field(min_length=1, max_length=64)
    reason: str = Field(min_length=1, max_length=2000)
    payload: dict[str, Any] = Field(default_factory=dict)


async def query_approvals_handler(
    args: Mapping[str, Any], context: Mapping[str, Any]
) -> dict[str, Any]:
    parsed, err = validate_args(QueryApprovalsInput, args)
    if err is not None or parsed is None:
        return err or {"status": "error", "error": "invalid_args"}

    clauses: list[str] = []
    params: list[Any] = []
    if parsed.applicant_emp_id:
        clauses.append("applicant_emp_id = ?")
        params.append(parsed.applicant_emp_id.strip())
    if parsed.status:
        clauses.append("status = ?")
        params.append(parsed.status.strip())
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""

    store = get_mock_store(context)
    with store.session() as conn:
        rows = conn.execute(
            f"""
            SELECT approval_id, project_id, applicant_emp_id, approver_emp_id,
                   category, payload_json, status, created_at
            FROM approval_requests
            {where}
            ORDER BY created_at DESC
            """,
            params,
        ).fetchall()

    approvals = [
        {
            "approval_id": r["approval_id"],
            "project_id": r["project_id"],
            "applicant_emp_id": r["applicant_emp_id"],
            "approver_emp_id": r["approver_emp_id"],
            "category": r["category"],
            "payload": decode_json_dict(r["payload_json"]),
            "status": r["status"],
            "created_at": r["created_at"],
        }
        for r in rows
    ]
    return {"status": "ok", "count": len(approvals), "approvals": approvals}


async def validate_approval_payload_handler(
    args: Mapping[str, Any], context: Mapping[str, Any]
) -> dict[str, Any]:
    parsed, err = validate_args(ValidateApprovalPayloadInput, args)
    if err is not None or parsed is None:
        return err or {"status": "error", "error": "invalid_args"}

    category = parsed.category.strip()
    required = _CATEGORY_REQUIRED_FIELDS.get(category, ("reason", "approver_emp_id"))
    missing: list[str] = []
    for field_name in required:
        val = parsed.payload.get(field_name)
        if val is None or (isinstance(val, str) and not val.strip()):
            missing.append(field_name)

    warnings: list[str] = []
    approver_id = parsed.payload.get("approver_emp_id")
    if isinstance(approver_id, str) and approver_id.strip():
        store = get_mock_store(context)
        with store.session() as conn:
            row = conn.execute(
                "SELECT emp_id, name, role_title FROM employees WHERE emp_id = ?",
                (approver_id.strip(),),
            ).fetchone()
            if row is None:
                missing.append("approver_emp_id(不存在)")
            elif category == "project_change" and "P5" in row["role_title"]:
                warnings.append("审批人职级过低，请确认是否满足 DOA 项目变更矩阵。")

    return {
        "status": "ok",
        "category": category,
        "valid": not missing,
        "missing_fields": missing,
        "warnings": warnings,
    }


async def submit_approval_handler(
    args: Mapping[str, Any], context: Mapping[str, Any]
) -> dict[str, Any]:
    parsed, err = validate_args(SubmitApprovalInput, args)
    if err is not None or parsed is None:
        return err or {"status": "error", "error": "invalid_args"}

    applicant = parsed.applicant_emp_id.strip()
    approver = parsed.approver_emp_id.strip()
    if applicant == approver:
        return {
            "status": "error",
            "error": "doa_conflict_of_interest: applicant and approver cannot be identical",
        }

    store = get_mock_store(context)
    idem_key = str(context.get("idempotency_key") or "") or None

    def _write(conn):
        app_row = conn.execute(
            "SELECT emp_id, name FROM employees WHERE emp_id = ?", (applicant,)
        ).fetchone()
        apr_row = conn.execute(
            "SELECT emp_id, name, role_title FROM employees WHERE emp_id = ?",
            (approver,),
        ).fetchone()
        if app_row is None or apr_row is None:
            return {
                "status": "error",
                "error": f"unknown_employee: applicant={applicant}, approver={approver}",
            }

        approval_id = next_record_id("APR")
        now = utc_now_iso()
        merged_payload = dict(parsed.payload)
        merged_payload.setdefault("reason", parsed.reason.strip())
        if parsed.project_id:
            merged_payload.setdefault("project_id", parsed.project_id.strip())

        conn.execute(
            """
            INSERT INTO approval_requests (
                approval_id, project_id, applicant_emp_id, approver_emp_id,
                category, payload_json, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)
            """,
            (
                approval_id,
                parsed.project_id.strip() if parsed.project_id else None,
                applicant,
                approver,
                parsed.category.strip(),
                json.dumps(merged_payload, ensure_ascii=False),
                now,
            ),
        )
        return {
            "status": "ok",
            "approval_id": approval_id,
            "category": parsed.category.strip(),
            "project_id": parsed.project_id,
            "applicant_name": app_row["name"],
            "approver_name": apr_row["name"],
            "approver_role": apr_row["role_title"],
            "approval_status": "pending",
            "created_at": now,
        }

    return store.run_idempotent_write(
        idempotency_key=idem_key, tool_name="submit_approval", fn=_write
    )


def build_approval_domain_spec() -> DomainSpec:
    return DomainSpec(
        domain="approval",
        description="审批域：查询历史审批单据、校验审批必填要素、按 DOA 发起审批申请。",
        l0_utterances=(
            "查看我的审批进度",
            "有待审批的单子吗",
        ),
        default_l0_tool="query_approvals",
        tools=(
            DomainToolSpec(
                name="query_approvals",
                domain="approval",
                action_kind="read",
                description="查询审批单列表与当前审批状态。",
                handler=query_approvals_handler,
                required_args=(),
                cacheable=True,
            ),
            DomainToolSpec(
                name="validate_approval_payload",
                domain="approval",
                action_kind="read",
                description="确定性校验发起审批单所需的必填字段与审批人合法性。",
                handler=validate_approval_payload_handler,
                required_args=("category", "payload"),
                cacheable=True,
            ),
            DomainToolSpec(
                name="submit_approval",
                domain="approval",
                action_kind="write",
                description="正式提交审批流程单（强校验申请人/审批人与回避原则，需人工确认后落库）。",
                handler=submit_approval_handler,
                required_args=(
                    "category",
                    "applicant_emp_id",
                    "approver_emp_id",
                    "reason",
                ),
                cacheable=False,
            ),
        ),
    )

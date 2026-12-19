"""HR & Admin vertical domain: directory lookup with disambiguation, leave/assets, admin tickets."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, Field, model_validator

from runtime_service.services.enterprise_office.domain_registry import (
    DomainSpec,
    DomainToolSpec,
)
from runtime_service.services.enterprise_office.domains._helpers import (
    decode_json_list,
    next_record_id,
    utc_now_iso,
    validate_args,
)
from runtime_service.services.enterprise_office.mock_store import get_mock_store

_HONORIFIC_SUFFIX_RE = re.compile(r"(总|经理|总监|老师|工|主管)$")


class LookupEmployeeInput(BaseModel):
    query: str = Field(min_length=1, max_length=120)

    @model_validator(mode="before")
    @classmethod
    def _accept_name_alias(cls, data: Any) -> Any:
        if isinstance(data, dict) and not data.get("query") and data.get("name"):
            return {**data, "query": data["name"]}
        return data


class QueryHrBalanceInput(BaseModel):
    emp_id: str = Field(min_length=1, max_length=64)


class CreateAdminTicketInput(BaseModel):
    emp_id: str = Field(min_length=1, max_length=64)
    category: str = Field(min_length=1, max_length=64)
    detail: str = Field(min_length=1, max_length=1000)


def _row_to_employee(row: Any) -> dict[str, Any]:
    return {
        "emp_id": row["emp_id"],
        "name": row["name"],
        "email": row["email"],
        "department": row["department"],
        "role_title": row["role_title"],
        "manager_emp_id": row["manager_emp_id"],
    }


async def lookup_employee_handler(
    args: Mapping[str, Any], context: Mapping[str, Any]
) -> dict[str, Any]:
    parsed, err = validate_args(LookupEmployeeInput, args)
    if err is not None or parsed is None:
        return err or {"status": "error", "error": "invalid_args"}

    q = parsed.query.strip()
    store = get_mock_store(context)
    with store.session() as conn:
        exact_rows = conn.execute(
            """
            SELECT emp_id, name, email, department, role_title, manager_emp_id
            FROM employees
            WHERE emp_id = ? OR LOWER(email) = LOWER(?) OR name = ?
            ORDER BY emp_id
            """,
            (q, q, q),
        ).fetchall()

        if len(exact_rows) == 1:
            emp = _row_to_employee(exact_rows[0])
            return {"status": "ok", "employee": emp, "employees": [emp]}

        search_term = q
        like = f"%{search_term}%"
        rows = conn.execute(
            """
            SELECT emp_id, name, email, department, role_title, manager_emp_id
            FROM employees
            WHERE name LIKE ? OR email LIKE ? OR department LIKE ? OR role_title LIKE ?
            ORDER BY emp_id
            """,
            (like, like, like, like),
        ).fetchall()

        if not rows:
            stripped = _HONORIFIC_SUFFIX_RE.sub("", q).strip()
            if stripped and stripped != q:
                like2 = f"%{stripped}%"
                rows = conn.execute(
                    """
                    SELECT emp_id, name, email, department, role_title, manager_emp_id
                    FROM employees
                    WHERE name LIKE ? OR role_title LIKE ?
                    ORDER BY emp_id
                    """,
                    (like2, like2),
                ).fetchall()

    employees = [_row_to_employee(r) for r in rows]
    if not employees:
        return {"status": "no_hit", "query": q, "employees": []}
    if len(employees) > 1:
        return {
            "status": "ambiguous",
            "ambiguous": True,
            "query": q,
            "message": f"查询「{q}」命中 {len(employees)} 位同事，请确认具体人员与部门/职衔：",
            "candidates": employees,
            "employees": employees,
        }
    return {"status": "ok", "employee": employees[0], "employees": employees}


async def query_hr_balance_and_assets_handler(
    args: Mapping[str, Any], context: Mapping[str, Any]
) -> dict[str, Any]:
    parsed, err = validate_args(QueryHrBalanceInput, args)
    if err is not None or parsed is None:
        return err or {"status": "error", "error": "invalid_args"}

    store = get_mock_store(context)
    with store.session() as conn:
        row = conn.execute(
            """
            SELECT emp_id, name, email, department, role_title,
                   manager_emp_id, annual_leave_days, assets_json
            FROM employees
            WHERE emp_id = ?
            """,
            (parsed.emp_id.strip(),),
        ).fetchone()
        if row is None:
            return {"status": "no_hit", "emp_id": parsed.emp_id}

        manager = None
        if row["manager_emp_id"]:
            mgr_row = conn.execute(
                "SELECT emp_id, name, email, department, role_title FROM employees WHERE emp_id = ?",
                (row["manager_emp_id"],),
            ).fetchone()
            if mgr_row is not None:
                manager = dict(mgr_row)

    return {
        "status": "ok",
        "emp_id": row["emp_id"],
        "name": row["name"],
        "department": row["department"],
        "role_title": row["role_title"],
        "manager": manager,
        "annual_leave_days": row["annual_leave_days"],
        "assets": decode_json_list(row["assets_json"]),
    }


async def create_admin_ticket_handler(
    args: Mapping[str, Any], context: Mapping[str, Any]
) -> dict[str, Any]:
    parsed, err = validate_args(CreateAdminTicketInput, args)
    if err is not None or parsed is None:
        return err or {"status": "error", "error": "invalid_args"}

    store = get_mock_store(context)
    idem_key = str(context.get("idempotency_key") or "") or None

    def _write(conn):
        emp = conn.execute(
            "SELECT emp_id, name FROM employees WHERE emp_id = ?",
            (parsed.emp_id.strip(),),
        ).fetchone()
        if emp is None:
            return {
                "status": "error",
                "error": f"unknown_employee:{parsed.emp_id}",
            }
        ticket_id = next_record_id("TKT")
        now = utc_now_iso()
        conn.execute(
            """
            INSERT INTO admin_tickets (ticket_id, emp_id, category, detail, status, created_at)
            VALUES (?, ?, ?, ?, 'open', ?)
            """,
            (
                ticket_id,
                emp["emp_id"],
                parsed.category.strip(),
                parsed.detail.strip(),
                now,
            ),
        )
        return {
            "status": "ok",
            "ticket_id": ticket_id,
            "emp_id": emp["emp_id"],
            "emp_name": emp["name"],
            "category": parsed.category.strip(),
            "detail": parsed.detail.strip(),
            "ticket_status": "open",
            "created_at": now,
        }

    return store.run_idempotent_write(
        idempotency_key=idem_key, tool_name="create_admin_ticket", fn=_write
    )


def build_hr_admin_domain_spec() -> DomainSpec:
    return DomainSpec(
        domain="hr_admin",
        description="HR 与行政域：员工通讯录检索（含重名消歧）、汇报线、年假与IT资产查询、行政支持工单。",
        l0_utterances=(
            "查一下我的年假余额",
            "我名下有哪些公司资产",
            "查一下通讯录",
            "还有多少天年假",
        ),
        default_l0_tool=None,
        tools=(
            DomainToolSpec(
                name="lookup_employee",
                domain="hr_admin",
                action_kind="read",
                description="按姓名、邮箱、工号或部门检索员工信息；命中多条时返回 ambiguous=True 与候选列表。",
                handler=lookup_employee_handler,
                required_args=("query",),
                cacheable=True,
            ),
            DomainToolSpec(
                name="query_hr_balance_and_assets",
                domain="hr_admin",
                action_kind="read",
                description="按 emp_id 查询员工剩余年假天数、直属审批人及名下IT资产清单。",
                handler=query_hr_balance_and_assets_handler,
                required_args=("emp_id",),
                cacheable=True,
            ),
            DomainToolSpec(
                name="create_admin_ticket",
                domain="hr_admin",
                action_kind="write",
                description="创建IT资产借用、会议室仲裁或工位行政工单（需人工审批后落库）。",
                handler=create_admin_ticket_handler,
                required_args=("emp_id", "category", "detail"),
                cacheable=False,
            ),
        ),
    )

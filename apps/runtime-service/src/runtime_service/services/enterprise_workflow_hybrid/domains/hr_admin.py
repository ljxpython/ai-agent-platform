"""Direct domain: HR & Admin (lookup_employee, query_hr_balance_and_assets, create_admin_ticket)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from runtime_service.services.enterprise_workflow_hybrid.backends.protocol import (
    DomainBackend,
)
from runtime_service.services.enterprise_workflow_hybrid.domain_registry import (
    DomainSpec,
    DomainToolSpec,
)
from runtime_service.services.enterprise_workflow_hybrid.domains._helpers import (
    idem_key_from,
)


class LookupEmployeeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name_or_id: str = Field(min_length=1, max_length=100)


class QueryHrBalanceInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    emp_id: str = Field(min_length=1, max_length=64)


class CreateAdminTicketInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    requester_emp_id: str = Field(min_length=1, max_length=64)
    category: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=2, max_length=200)


def _lookup_employee(args: dict[str, Any], backend: DomainBackend) -> dict[str, Any]:
    return backend.lookup_employee(args["name_or_id"])


def _query_hr_balance(args: dict[str, Any], backend: DomainBackend) -> dict[str, Any]:
    return backend.query_hr_balance_and_assets(args["emp_id"])


def _create_admin_ticket(
    args: dict[str, Any], backend: DomainBackend
) -> dict[str, Any]:
    return backend.create_admin_ticket(
        requester_emp_id=args["requester_emp_id"],
        category=args["category"],
        title=args["title"],
        idempotency_key=idem_key_from(args),
    )


def build_hr_admin_domain() -> DomainSpec:
    return DomainSpec(
        domain="hr_admin",
        description="员工组织架构查询、年假与资产台账查询、行政工单创建",
        execution_mode="direct",
        tools=(
            DomainToolSpec(
                domain="hr_admin",
                name="lookup_employee",
                description="按姓名或工号检索员工（同名时返回歧义列表供澄清）",
                input_model=LookupEmployeeInput,
                handler=_lookup_employee,
                action_kind="read",
            ),
            DomainToolSpec(
                domain="hr_admin",
                name="query_hr_balance_and_assets",
                description="按工号查询年假余额及名下资产",
                input_model=QueryHrBalanceInput,
                handler=_query_hr_balance,
                action_kind="read",
            ),
            DomainToolSpec(
                domain="hr_admin",
                name="create_admin_ticket",
                description="提交行政/IT 工单（经 HITL 确认后执行）",
                input_model=CreateAdminTicketInput,
                handler=_create_admin_ticket,
                action_kind="write",
                risk_level="medium",
            ),
        ),
    )

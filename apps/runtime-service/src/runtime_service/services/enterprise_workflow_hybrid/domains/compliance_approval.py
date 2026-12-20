"""Complex Domain A: Dynamic DOA Compliance Approval Read-Only Sub-Agent."""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from runtime_service.services.enterprise_workflow_hybrid.backends.protocol import (
    DomainBackend,
)
from runtime_service.services.enterprise_workflow_hybrid.domain_registry import (
    DomainSpec,
    DomainToolSpec,
    SubAgentSpec,
)
from runtime_service.services.enterprise_workflow_hybrid.domains._helpers import (
    fence_text,
    idem_key_from,
)

COMPLIANCE_SUBAGENT_PROMPT = """你是合规与高风险特批审计子代理（compliance_approval Sub-Agent），严格运行在只读隔离模式：
1. 禁止编造任何工号、预算数字、代理人或先例编号；
2. 若入口参数缺少 project_id / requested_budget_delta，或申请人信息存在歧义，立即停止深挖并输出 status="needs_clarification"（附 clarification_prompt 与 clarification_options）；
3. 为控制延迟在 3 轮工具内走完，**务必并发打包调用**：
   - 第 1 轮同时并发调用已知参数可直接查的工具：`inspect_project_risk_profile`、`compute_budget_variance`、`query_org_reporting_chain`、`check_compliance_blacklist`、`search_special_waiver_precedents(category="budget_override", risk_level="high")`；
   - 第 2 轮根据汇报线同时并发检查在假与 DOA：`check_employee_leave_status`、`query_doa_matrix_rules`（若发现总监在假立即同轮/下轮调用 `lookup_doa_delegate`）；
   - 第 3 轮调用 `validate_compliance_draft` 完成校验后立即收口；
4. 绝不直接调用写工具，也不能发起 interrupt()；将合规写提案填入 pending_writes（若需配套提交 `register_risk_mitigation_plan`，其 `args` 必须严格包含且仅包含 `{"project_id","owner_emp_id","mitigation_actions":["措施1"],"deadline":"YYYY-MM-DD"}`，禁止使用 `category`/`reason`/`payload` 等未定义字段），将精确工号、超支率、代理关系、先例要求、风险黑名单条目写入 facts；
5. 最终只输出符合 SubAgentResult Schema 的合法 JSON（禁止额外字段）：
{"status":"ok|no_hit|needs_clarification|error","summary":"不超过800字的核查总结","facts":[{"entity_id":"PRJ-FIN-2026","field":"字段名","value":"值","source_ref":"工具或依据来源"}],"sources":[{"title":"DOA审批规则/预算超支依据","source_ref":"PRJ-FIN-2026","kind":"compliance","preview":"具体的超支率/规则条件/先例要求"}],"pending_writes":[{"domain":"compliance_approval","tool_name":"submit_compliance_approval","args":{"category":"budget_override","project_id":"PRJ-FIN-2026","applicant_emp_id":"EMP-001","approver_emp_id":"EMP-VP-02","countersign_emp_ids":["EMP-LEGAL-01"],"reason":"RISK-2026-088 ...","payload":{}},"rationale":"原因"}],"clarification_prompt":null,"clarification_options":[],"error_detail":null}"""


class ComplianceEntryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: str | None = Field(default=None, max_length=64)
    applicant_query: str = Field(min_length=1, max_length=120)
    change_summary: str = Field(min_length=1, max_length=400)
    requested_budget_delta: float | None = Field(default=None)


class InspectProjectInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: str = Field(min_length=1, max_length=64)


class ComputeVarianceInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: str = Field(min_length=1, max_length=64)
    delta_amount: float


class OrgChainInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    emp_id: str = Field(min_length=1, max_length=64)


class CheckLeaveInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    emp_id: str = Field(min_length=1, max_length=64)
    target_date: str = Field(default="", max_length=32)


class LookupDelegateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    emp_id: str = Field(min_length=1, max_length=64)


class QueryDoaRulesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    category: str = Field(default="budget_override", max_length=64)
    risk_level: str = Field(min_length=1, max_length=32)
    variance_pct: float


class SearchPrecedentsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    category: str = Field(default="budget_override", max_length=64)
    risk_level: str = Field(min_length=1, max_length=32)


class CheckBlacklistInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: str = Field(min_length=1, max_length=64)
    vendor_or_scope: str = Field(default="", max_length=120)


class ValidateDraftInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    category: str = Field(min_length=1, max_length=64)
    payload: dict[str, Any] = Field(default_factory=dict)


class SubmitComplianceApprovalInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    category: str = Field(min_length=1, max_length=64)
    project_id: str = Field(min_length=1, max_length=64)
    applicant_emp_id: str = Field(min_length=1, max_length=64)
    approver_emp_id: str = Field(min_length=1, max_length=64)
    countersign_emp_ids: list[str] = Field(default_factory=list, max_length=10)
    reason: str = Field(min_length=4, max_length=500)
    payload: dict[str, Any] = Field(default_factory=dict)


class RegisterMitigationPlanInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: str = Field(min_length=1, max_length=64)
    owner_emp_id: str = Field(min_length=1, max_length=64)
    mitigation_actions: list[str] = Field(min_length=1, max_length=10)
    deadline: str = Field(min_length=4, max_length=40)


def _validate_draft(args: dict[str, Any], _backend: DomainBackend) -> dict[str, Any]:
    payload = dict(args.get("payload") or {})
    missing = [
        key
        for key in ("project_id", "applicant_emp_id", "approver_emp_id", "reason")
        if not str(payload.get(key) or "").strip()
    ]
    errors: list[str] = []
    if missing:
        errors.append(f"缺少必填字段: {', '.join(missing)}")
    if payload.get("applicant_emp_id") and payload.get(
        "applicant_emp_id"
    ) == payload.get("approver_emp_id"):
        errors.append("违反利益回避原则：applicant_emp_id 不可等于 approver_emp_id")
    if str(args.get("category")) == "budget_override":
        reason_text = str(payload.get("reason") or "")
        if not re.search(r"RISK-\d+-\d+|风控编号", reason_text):
            errors.append(
                "高风险预算特批须在 reason 中包含风控编号（例如 RISK-2026-088）"
            )
    return {
        "status": "ok" if not errors else "invalid",
        "valid": not errors,
        "errors": errors,
    }


def _search_precedents(args: dict[str, Any], backend: DomainBackend) -> dict[str, Any]:
    res = backend.search_special_waiver_precedents(
        category=args["category"], risk_level=args["risk_level"]
    )
    for item in res.get("precedents") or []:
        pid = item.get("precedent_id", "unknown")
        item["summary"] = fence_text(item.get("summary", ""), source=f"precedent:{pid}")
        item["extra_requirements"] = fence_text(
            item.get("extra_requirements", ""), source=f"precedent:{pid}"
        )
    return res


def _noop_entry(_args: dict[str, Any], _backend: DomainBackend) -> dict[str, Any]:
    return {"status": "delegated_to_subagent"}


def build_compliance_approval_domain() -> DomainSpec:
    read_tools = (
        DomainToolSpec(
            domain="compliance_approval",
            name="inspect_project_risk_profile",
            description="查询项目风险等级、基线预算、已用预算与阻塞标记",
            input_model=InspectProjectInput,
            handler=lambda a, b: b.inspect_project_risk_profile(a["project_id"]),
            action_kind="read",
        ),
        DomainToolSpec(
            domain="compliance_approval",
            name="compute_budget_variance",
            description="计算预算追加后的变更幅度与超支百分比",
            input_model=ComputeVarianceInput,
            handler=lambda a, b: b.compute_budget_variance(
                project_id=a["project_id"], delta_amount=a["delta_amount"]
            ),
            action_kind="read",
        ),
        DomainToolSpec(
            domain="compliance_approval",
            name="query_org_reporting_chain",
            description="沿汇报线向上查询直属主管、总监与 VP 链条",
            input_model=OrgChainInput,
            handler=lambda a, b: b.query_org_reporting_chain(a["emp_id"]),
            action_kind="read",
        ),
        DomainToolSpec(
            domain="compliance_approval",
            name="check_employee_leave_status",
            description="检查指定审批人是否处于休假状态及休假起止日期",
            input_model=CheckLeaveInput,
            handler=lambda a, b: b.check_employee_leave_status(
                emp_id=a["emp_id"], target_date=a["target_date"]
            ),
            action_kind="read",
        ),
        DomainToolSpec(
            domain="compliance_approval",
            name="lookup_doa_delegate",
            description="当审批人在假时查询授权代理人及其代理权限范围",
            input_model=LookupDelegateInput,
            handler=lambda a, b: b.lookup_doa_delegate(a["emp_id"]),
            action_kind="read",
        ),
        DomainToolSpec(
            domain="compliance_approval",
            name="query_doa_matrix_rules",
            description="根据申请类别、风险等级与超支比例查询 DOA 终审职级与会签人",
            input_model=QueryDoaRulesInput,
            handler=lambda a, b: b.query_doa_matrix_rules(
                category=a["category"],
                risk_level=a["risk_level"],
                variance_pct=a["variance_pct"],
            ),
            action_kind="read",
        ),
        DomainToolSpec(
            domain="compliance_approval",
            name="search_special_waiver_precedents",
            description="检索历史特批先例与附加风控要求（外部先例已做数据边界隔离）",
            input_model=SearchPrecedentsInput,
            handler=_search_precedents,
            action_kind="read",
        ),
        DomainToolSpec(
            domain="compliance_approval",
            name="check_compliance_blacklist",
            description="核查项目或关联供应商是否存在未结审计整改黑名单项",
            input_model=CheckBlacklistInput,
            handler=lambda a, b: b.check_compliance_blacklist(
                project_id=a["project_id"], vendor_or_scope=a["vendor_or_scope"]
            ),
            action_kind="read",
        ),
        DomainToolSpec(
            domain="compliance_approval",
            name="validate_compliance_draft",
            description="确定性校验待提交合规审批提案的参数完整性与回避原则",
            input_model=ValidateDraftInput,
            handler=_validate_draft,
            action_kind="read",
            cacheable=False,
        ),
    )

    write_tools = (
        DomainToolSpec(
            domain="compliance_approval",
            name="submit_compliance_approval",
            description="提交高风险或超预算合规特批申请（必须经外层 HITL 确认）",
            input_model=SubmitComplianceApprovalInput,
            handler=lambda a, b: b.submit_compliance_approval(
                category=a["category"],
                project_id=a["project_id"],
                applicant_emp_id=a["applicant_emp_id"],
                approver_emp_id=a["approver_emp_id"],
                countersign_emp_ids=list(a["countersign_emp_ids"]),
                reason=a["reason"],
                payload=dict(a["payload"]),
                idempotency_key=idem_key_from(a),
            ),
            action_kind="write",
            risk_level="high",
        ),
        DomainToolSpec(
            domain="compliance_approval",
            name="register_risk_mitigation_plan",
            description="登记项目合规风险缓解计划与关单期限（必须经外层 HITL 确认）",
            input_model=RegisterMitigationPlanInput,
            handler=lambda a, b: b.register_risk_mitigation_plan(
                project_id=a["project_id"],
                owner_emp_id=a["owner_emp_id"],
                mitigation_actions=list(a["mitigation_actions"]),
                deadline=a["deadline"],
                idempotency_key=idem_key_from(a),
            ),
            action_kind="write",
            risk_level="high",
        ),
    )

    return DomainSpec(
        domain="compliance_approval",
        description="高复杂度合规特批审计域（动态 DOA 汇报线、在假代理人穿透、先例与黑名单核验）",
        execution_mode="subagent",
        subagent_spec=SubAgentSpec(
            domain="compliance_approval",
            entry_tool_name="run_compliance_approval_audit",
            entry_description="运行动态合规特批穿透只读子代理，完成预算/汇报线/休假代理/DOA/先例探测并返回结构化事实与写提案",
            entry_input_model=ComplianceEntryInput,
            system_prompt=COMPLIANCE_SUBAGENT_PROMPT,
            read_tools=read_tools,
            allowed_write_tools=(
                "submit_compliance_approval",
                "register_risk_mitigation_plan",
            ),
        ),
        write_tools=write_tools,
    )

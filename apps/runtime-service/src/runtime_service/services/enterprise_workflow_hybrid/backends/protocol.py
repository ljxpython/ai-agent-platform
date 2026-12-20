"""Pluggable storage protocol allowing drop-in swap from SQLite mock to real ERP/PG/HTTP."""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class DomainBackend(Protocol):
    """Storage & external integration boundary injected into all 7 vertical domains."""

    # --- hr_admin ---
    def lookup_employee(self, name_or_id: str) -> dict[str, Any]: ...
    def query_hr_balance_and_assets(self, emp_id: str) -> dict[str, Any]: ...
    def create_admin_ticket(
        self, *, requester_emp_id: str, category: str, title: str, idempotency_key: str
    ) -> dict[str, Any]: ...

    # --- meeting ---
    def search_meetings(self, query: str) -> dict[str, Any]: ...
    def check_calendar_conflicts(
        self, *, start_time: str, end_time: str
    ) -> dict[str, Any]: ...
    def save_meeting_minutes(
        self, *, meeting_id: str, minutes: str, idempotency_key: str
    ) -> dict[str, Any]: ...
    def schedule_meeting(
        self,
        *,
        title: str,
        start_time: str,
        end_time: str,
        participants: list[str],
        idempotency_key: str,
    ) -> dict[str, Any]: ...

    # --- email ---
    def search_emails(self, query: str) -> dict[str, Any]: ...
    def send_email(
        self, *, to: str, subject: str, body: str, idempotency_key: str
    ) -> dict[str, Any]: ...

    # --- data ---
    def query_business_metrics(self, metric_topic: str) -> dict[str, Any]: ...

    # --- knowledge (async lazy MCP) ---
    async def query_knowledge(
        self, tool_name: str, args: dict[str, Any]
    ) -> dict[str, Any]: ...

    # --- compliance_approval ---
    def inspect_project_risk_profile(self, project_id: str) -> dict[str, Any]: ...
    def compute_budget_variance(
        self, *, project_id: str, delta_amount: float
    ) -> dict[str, Any]: ...
    def query_org_reporting_chain(self, emp_id: str) -> dict[str, Any]: ...
    def check_employee_leave_status(
        self, *, emp_id: str, target_date: str
    ) -> dict[str, Any]: ...
    def lookup_doa_delegate(self, emp_id: str) -> dict[str, Any]: ...
    def query_doa_matrix_rules(
        self, *, category: str, risk_level: str, variance_pct: float
    ) -> dict[str, Any]: ...
    def search_special_waiver_precedents(
        self, *, category: str, risk_level: str
    ) -> dict[str, Any]: ...
    def check_compliance_blacklist(
        self, *, project_id: str, vendor_or_scope: str
    ) -> dict[str, Any]: ...
    def submit_compliance_approval(
        self,
        *,
        category: str,
        project_id: str,
        applicant_emp_id: str,
        approver_emp_id: str,
        countersign_emp_ids: list[str],
        reason: str,
        payload: dict[str, Any],
        idempotency_key: str,
    ) -> dict[str, Any]: ...
    def register_risk_mitigation_plan(
        self,
        *,
        project_id: str,
        owner_emp_id: str,
        mitigation_actions: list[str],
        deadline: str,
        idempotency_key: str,
    ) -> dict[str, Any]: ...

    # --- contract_audit ---
    def list_contract_versions(self, contract_id: str) -> dict[str, Any]: ...
    def read_contract_section(
        self, *, contract_id: str, version: str, section_no: str
    ) -> dict[str, Any]: ...
    def diff_contract_versions(
        self,
        *,
        contract_id: str,
        base_version: str,
        target_version: str,
        section_filter: str | None,
    ) -> dict[str, Any]: ...
    def search_legal_redlines(self, topic_keywords: str) -> dict[str, Any]: ...
    def query_vendor_qualification(self, vendor_name: str) -> dict[str, Any]: ...
    def check_contract_budget_cap(
        self, *, contract_id: str, total_amount: float
    ) -> dict[str, Any]: ...
    def export_contract_audit_memo(
        self,
        *,
        contract_id: str,
        base_version: str,
        target_version: str,
        risk_findings_md: str,
        target_folder: str,
        idempotency_key: str,
    ) -> dict[str, Any]: ...

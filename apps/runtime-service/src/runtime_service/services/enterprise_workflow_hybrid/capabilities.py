"""Tool declarations for enterprise_workflow_hybrid (direct + sub-agent domains)."""

from __future__ import annotations

# Read-only tools across 5 direct domains (hr_admin, meeting, email, data, knowledge MCP).
HYBRID_DIRECT_READ_TOOLS: tuple[str, ...] = (
    "lookup_employee",
    "query_hr_balance_and_assets",
    "search_meetings",
    "check_calendar_conflicts",
    "search_emails",
    "query_business_metrics",
)

# High-level read-only sub-agent entry tools visible to L2 Planner.
HYBRID_SUBAGENT_ENTRY_TOOLS: tuple[str, ...] = (
    "run_compliance_approval_audit",
    "run_contract_audit",
)

# Internal read-only tools scoped exclusively inside compliance_approval Sub-Agent.
COMPLIANCE_SUBAGENT_READ_TOOLS: tuple[str, ...] = (
    "inspect_project_risk_profile",
    "compute_budget_variance",
    "query_org_reporting_chain",
    "check_employee_leave_status",
    "lookup_doa_delegate",
    "query_doa_matrix_rules",
    "search_special_waiver_precedents",
    "check_compliance_blacklist",
    "validate_compliance_draft",
)

# Internal read-only tools scoped exclusively inside contract_audit Sub-Agent.
CONTRACT_SUBAGENT_READ_TOOLS: tuple[str, ...] = (
    "list_contract_versions",
    "read_contract_section",
    "diff_contract_versions",
    "search_legal_redlines",
    "query_vendor_qualification",
    "check_contract_budget_cap",
    "verify_clause_compliance",
)

# Mutating tools across direct + sub-agent domains; always gated by outer single HITL.
HYBRID_WRITE_TOOLS: tuple[str, ...] = (
    "create_admin_ticket",
    "save_meeting_minutes",
    "schedule_meeting",
    "send_email",
    "submit_compliance_approval",
    "register_risk_mitigation_plan",
    "export_contract_audit_memo",
)

HYBRID_READ_TOOLS: tuple[str, ...] = (
    *HYBRID_DIRECT_READ_TOOLS,
    *HYBRID_SUBAGENT_ENTRY_TOOLS,
)

LOCAL_TOOL_NAMES: tuple[str, ...] = (
    *HYBRID_READ_TOOLS,
    *HYBRID_WRITE_TOOLS,
)

__all__ = [
    "COMPLIANCE_SUBAGENT_READ_TOOLS",
    "CONTRACT_SUBAGENT_READ_TOOLS",
    "HYBRID_DIRECT_READ_TOOLS",
    "HYBRID_READ_TOOLS",
    "HYBRID_SUBAGENT_ENTRY_TOOLS",
    "HYBRID_WRITE_TOOLS",
    "LOCAL_TOOL_NAMES",
]

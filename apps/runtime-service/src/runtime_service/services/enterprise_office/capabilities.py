"""Tool declarations for all 8 vertical domains of enterprise_office_assistant."""

# Read-only office tools across all 8 domains.
OFFICE_READ_TOOLS = (
    "lookup_employee",
    "query_hr_balance_and_assets",
    "search_meetings",
    "check_calendar_conflicts",
    "query_project_tasks",
    "query_approvals",
    "validate_approval_payload",
    "search_emails",
    "read_office_doc",
    "diff_office_docs",
    "query_business_metrics",
)

# Mutating office tools guarded by HITL approval.
OFFICE_WRITE_TOOLS = (
    "create_admin_ticket",
    "save_meeting_minutes",
    "schedule_meeting",
    "update_project_task",
    "submit_approval",
    "send_email",
    "export_office_doc",
)

LOCAL_TOOL_NAMES = (*OFFICE_READ_TOOLS, *OFFICE_WRITE_TOOLS)

PHASE1_LOCAL_TOOLS = (
    "lookup_employee",
    "query_hr_balance_and_assets",
    "create_admin_ticket",
    "search_meetings",
    "check_calendar_conflicts",
    "save_meeting_minutes",
    "schedule_meeting",
    "query_project_tasks",
    "update_project_task",
    "query_approvals",
    "validate_approval_payload",
    "submit_approval",
    "search_emails",
    "send_email",
)

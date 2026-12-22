"""Tool declarations for eval_copilot."""

TOOL_NAMES = (
    "list_authoring_skills",
    "read_authoring_skill",
    "list_uploaded_materials",
    "read_material_file",
    "calculate",
    "list_project_suites",
    "fetch_suite_context",
    "list_target_capabilities",
    "list_trial_targets",
    "read_session_snapshot",
    "fetch_recent_failures",
    "validate_case",
    "create_new_eval_cases",
    "update_existing_eval_cases",
    "launch_trial_run",
    "get_run_progress_and_evidence",
    "cancel_own_trial_run",
    "cancel_external_eval_run",
)

# Keep read_file/write_file declared for uploaded material workspace compatibility.
DECLARED_GRAPH_TOOLS = ("read_file", "write_file", *TOOL_NAMES)

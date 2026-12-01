"""Static capability and tool declarations for eval_diagnosis."""

from __future__ import annotations

TOOL_NAMES: tuple[str, ...] = (
    "list_diagnosis_skills",
    "read_diagnosis_skill",
    "read_case_diagnosis_packet",
    "read_evidence",
    "analyze_run_failures",
    "summarize_group_runs",
    "fetch_cleaned_agent_trace",
    "fetch_agent_runtime_logs",
    "inspect_case_definition_and_capabilities",
    "compare_eval_runs",
    "list_suite_run_history",
    "calculate",
    "emit_optimization_plan",
    "task",
)

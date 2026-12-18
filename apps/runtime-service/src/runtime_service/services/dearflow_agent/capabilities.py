"""Dear Agent capability declarations."""

from importlib.resources import files

from runtime_service.runtime.planning import PLAN_TOOL_NAMES

CHART_NAMES = tuple(
    sorted(
        p.stem
        for p in files("runtime_service.services.dearflow_agent")
        .joinpath("skills/chart-visualization/references")
        .iterdir()
        if p.name.endswith(".md")
    )
)

WORK_TOOLS = ("ls", "read_file", "glob", "grep", "write_file", "edit_file", "execute")
MEMORY_READ_TOOLS = ("search_memory",)
MEMORY_WRITE_TOOLS = ("manage_memory",)
SKILL_READ_TOOLS = ("list_skills", "review_skill_package", "find_skills")
SKILL_WRITE_TOOLS = (
    "upload_skill",
    "update_skill",
    "set_skill_enabled",
    "delete_skill",
    "import_skill",
)
MEDIA_TOOLS = ("generate_image", "edit_image", "get_media_task")
DEAR_TOOLS = (
    *PLAN_TOOL_NAMES,
    *WORK_TOOLS,
    "background_execute",
    "background_task",
    "cancel_background_task",
    *CHART_NAMES,
    *MEDIA_TOOLS,
    *MEMORY_READ_TOOLS,
    *MEMORY_WRITE_TOOLS,
    *SKILL_READ_TOOLS,
    *SKILL_WRITE_TOOLS,
    "deploy_preview",
    "fetch_web_guidelines",
    "request_information",
    "present_artifacts",
    "parse_document",
    "search_web",
    "fetch_page",
    "github_query",
    "arxiv_search",
    "write_todos",
    "task",
)


def graph_capabilities(graph_id: str) -> dict:
    """Compatibility shim; canonical implementation lives in runtime_service.runtime.capabilities."""
    from runtime_service.runtime.capabilities import (
        graph_capabilities as _runtime_graph_capabilities,
    )

    return _runtime_graph_capabilities(graph_id)

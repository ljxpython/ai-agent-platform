"""Side-effect-free declarations for deployed graphs, never user grants."""

import json
import os
from importlib.resources import files

from runtime_service.background_tasks.capabilities import query_enabled, start_enabled
from runtime_service.runtime.mcp_config import configured_mcp_names
from runtime_service.runtime.planning import PLAN_GRAPHS, PLAN_TOOL_NAMES
from runtime_service.runtime.sandbox_profiles import (  # noqa: F401
    SandboxGraphProfile,
    sandbox_graph_profile,
)
from runtime_service.services.dearflow_agent.capabilities import (
    DEAR_TOOLS,
    WORK_TOOLS,
)
from runtime_service.services.enterprise_office.capabilities import (
    LOCAL_TOOL_NAMES as ENTERPRISE_OFFICE_LOCAL_TOOLS,
)
from runtime_service.services.enterprise_workflow_hybrid.capabilities import (
    LOCAL_TOOL_NAMES as ENTERPRISE_HYBRID_LOCAL_TOOLS,
)
from runtime_service.services.eval_copilot.capabilities import (
    DECLARED_GRAPH_TOOLS as EVAL_COPILOT_TOOLS,
)
from runtime_service.services.eval_diagnosis.capabilities import (
    TOOL_NAMES as EVAL_DIAGNOSIS_TOOLS,
)
from runtime_service.services.platform_assistant.capabilities import (
    TOOL_NAMES as PLATFORM_ASSISTANT_TOOLS,
)
from runtime_service.tools.knowledge import (
    KNOWLEDGE_GRAPH_TOOL,
    KNOWLEDGE_LIST_DOCS_TOOL,
    KNOWLEDGE_STATS_TOOL,
    KNOWLEDGE_TOOL,
)
from runtime_service.workspace.artifact_refs import ARTIFACT_MIMES

REFERENCE_TOOLS = ("read_reference", *PLAN_TOOL_NAMES)

_RESILIENT_GRAPHS = frozenset(
    {
        "reference_agent",
        "workflow_demo",
        "showcase_demo",
        "dearflow_agent",
        "enterprise_office_assistant",
        "enterprise_workflow_hybrid",
    }
)

_SYNC_DURABILITY_GRAPHS = frozenset(
    {
        "reference_agent",
        "showcase_demo",
        "dearflow_agent",
        "enterprise_office_assistant",
        "enterprise_workflow_hybrid",
    }
)

_MESSAGE_QUEUE_GRAPHS = frozenset(
    {
        "reference_agent",
        "showcase_demo",
        "dearflow_agent",
        "platform_assistant",
        "enterprise_office_assistant",
        "enterprise_workflow_hybrid",
    }
)

_EVALUABLE_GRAPHS = frozenset(
    {
        "dearflow_agent",
        "showcase_demo",
        "reference_agent",
        "workflow_demo",
    }
)

_GRAPH_EXECUTION_MODES: dict[str, tuple[list[str], str | None]] = {
    "dearflow_agent": (["flash", "standard", "pro", "ultra"], "standard"),
    "enterprise_office_assistant": (["flash", "standard", "pro", "ultra"], "flash"),
    "enterprise_workflow_hybrid": (["flash", "standard", "pro", "ultra"], "flash"),
}


def graph_capabilities(graph_id: str) -> dict:
    """Return a fresh transport value; capabilities never grant permissions."""
    execution_modes, default_execution_mode = _GRAPH_EXECUTION_MODES.get(
        graph_id, ([], None)
    )
    return {
        "schema_version": 1,
        "graph_id": graph_id,
        "plan_mode": graph_id in PLAN_GRAPHS,
        "files": graph_id in {"showcase_demo", "dearflow_agent", "eval_copilot"},
        "workspace": graph_id in {"showcase_demo", "dearflow_agent"},
        "background_tasks": graph_id in {"showcase_demo", "dearflow_agent"}
        and query_enabled(),
        "background_tasks_start_enabled": graph_id
        in {"showcase_demo", "dearflow_agent"}
        and start_enabled(),
        "terminal": graph_id in {"showcase_demo", "dearflow_agent"}
        and os.name == "posix"
        and os.getenv("RUNTIME_TERMINAL_ENABLED", "0") == "1",
        "images": graph_id in {"showcase_demo", "dearflow_agent"},
        "message_queue": graph_id in _MESSAGE_QUEUE_GRAPHS,
        "model_resilience": graph_id in _RESILIENT_GRAPHS,
        "sync_durability": graph_id in _SYNC_DURABILITY_GRAPHS,
        "evaluable": graph_id in _EVALUABLE_GRAPHS,
        "conversation_offloading": graph_id in {"showcase_demo", "dearflow_agent"}
        and os.environ.get("AGENT_CONTEXT_MANAGEMENT_ENABLED") == "1",
        "execution_modes": list(execution_modes),
        "default_execution_mode": default_execution_mode,
        "clarification_field_types": [
            "text",
            "textarea",
            "number",
            "select",
            "multi_select",
            "checkbox",
            "date",
        ]
        if graph_id == "dearflow_agent"
        else [],
        "research": bool(os.environ.get("TAVILY_API_KEY"))
        if graph_id in {"dearflow_agent", "platform_assistant"}
        else False,
        "artifacts": sorted(set(ARTIFACT_MIMES.values()))
        if graph_id in {"dearflow_agent", "showcase_demo"}
        else [],
        "independent_subagent_cancel": False,
        "memory": graph_id == "dearflow_agent"
        and os.environ.get("RUNTIME_DEAR_GOVERNANCE_ENABLED") == "1",
        "skill_management": graph_id == "dearflow_agent"
        and os.environ.get("RUNTIME_DEAR_GOVERNANCE_ENABLED") == "1",
    }


SHOWCASE_TOOLS = (
    *PLAN_TOOL_NAMES,
    *WORK_TOOLS,
    "background_execute",
    "background_task",
    "cancel_background_task",
    "task",
    "write_todos",
    "fetch_documentation",
    "present_artifacts",
    "generate_image",
    "edit_image",
    "analyze_image",
    "parse_document",
    *(
        item["name"]
        for item in json.loads(
            files("runtime_service.tools").joinpath("chart-schemas.json").read_text()
        )
        if item["name"] != "generate_spreadsheet"
    ),
)


def _graph_tools_map() -> dict[str, tuple[str, ...]]:
    knowledge_mcp = tuple(
        n
        for n in configured_mcp_names()
        if n
        in {
            KNOWLEDGE_TOOL,
            KNOWLEDGE_GRAPH_TOOL,
            KNOWLEDGE_LIST_DOCS_TOOL,
            KNOWLEDGE_STATS_TOOL,
        }
    )
    return {
        "reference_agent": REFERENCE_TOOLS,
        "workflow_demo": REFERENCE_TOOLS,
        "showcase_demo": (*SHOWCASE_TOOLS, *configured_mcp_names()),
        "dearflow_agent": (*DEAR_TOOLS, *configured_mcp_names()),
        "platform_assistant": PLATFORM_ASSISTANT_TOOLS,
        "eval_copilot": EVAL_COPILOT_TOOLS,
        "eval_diagnosis": EVAL_DIAGNOSIS_TOOLS,
        "enterprise_office_assistant": (
            *ENTERPRISE_OFFICE_LOCAL_TOOLS,
            *knowledge_mcp,
        ),
        "enterprise_workflow_hybrid": (
            *ENTERPRISE_HYBRID_LOCAL_TOOLS,
            *knowledge_mcp,
        ),
    }


def graph_tools(graph_id: str) -> tuple[str, ...]:
    return _graph_tools_map()[graph_id]


def tool_catalog() -> dict:
    tools: dict[str, dict] = {}
    for graph, declared in _graph_tools_map().items():
        for name in declared:
            item = tools.setdefault(
                name,
                {
                    "tool_key": name,
                    "name": name,
                    "source": "runtime",
                    "description": name,
                    "graph_ids": [],
                },
            )
            item["graph_ids"].append(graph)
    return {"tools": [tools[name] for name in sorted(tools)]}

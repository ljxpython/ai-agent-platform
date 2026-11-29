"""Side-effect-free declarations for deployed graphs, never user grants."""

import json
from importlib.resources import files

from runtime_service.runtime.mcp_config import configured_mcp_names
from runtime_service.runtime.planning import PLAN_TOOL_NAMES
from runtime_service.services.dearflow_agent.capabilities import (
    DEAR_TOOLS,
    WORK_TOOLS,
    graph_capabilities,  # noqa: F401 - public compatibility export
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

REFERENCE_TOOLS = ("read_reference", *PLAN_TOOL_NAMES)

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


def graph_tools(graph_id: str) -> tuple[str, ...]:
    return {
        "reference_agent": REFERENCE_TOOLS,
        "workflow_demo": REFERENCE_TOOLS,
        "showcase_demo": (*SHOWCASE_TOOLS, *configured_mcp_names()),
        "dearflow_agent": (*DEAR_TOOLS, *configured_mcp_names()),
        "platform_assistant": PLATFORM_ASSISTANT_TOOLS,
        "eval_copilot": EVAL_COPILOT_TOOLS,
        "eval_diagnosis": EVAL_DIAGNOSIS_TOOLS,
    }[graph_id]


def tool_catalog() -> dict:
    tools: dict[str, dict] = {}
    for graph in (
        "reference_agent",
        "workflow_demo",
        "showcase_demo",
        "dearflow_agent",
        "platform_assistant",
    ):
        for name in graph_tools(graph):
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

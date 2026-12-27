"""Deterministic R6 probe for a Thread-bound MCP resource."""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Mapping
from typing import TypedDict

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from langchain_mcp_adapters.client import MultiServerMCPClient
from langgraph.graph import END, START, StateGraph
from langgraph.pregel import Pregel

from runtime_service.error_redaction import redact_error_text
from runtime_service.runtime import (
    AgentDefaults,
    RuntimeErrorBase,
    RuntimePrincipal,
    RuntimeResolutionError,
    parse_runtime_context,
    resolve_resource_binding,
    resolve_runtime_config,
    verified_delegation_from_user,
)

logger = logging.getLogger(__name__)


async def load_mcp_tools(
    *,
    allowed_names: tuple[str, ...] = ("mcp_read",),
    config: Mapping[str, object] | None = None,
    principal: RuntimePrincipal | None = None,
) -> list[BaseTool]:
    """Load tools through the official MCP adapter, then enforce local policy."""

    if config is None or principal is None:
        raise RuntimeResolutionError(
            "runtime.mcp.context_missing",
            stage="mcp.config",
            message="MCP probe missing runtime config or principal",
            safe_public=True,
        )
    binding = resolve_resource_binding(config, principal, "mcp")
    if binding.provider != "mcp_http":
        raise RuntimeResolutionError(
            "runtime.mcp.provider_unsupported",
            "provider",
            stage="mcp.binding",
            message=f"Unsupported MCP provider: {binding.provider}",
            safe_public=True,
        )
    try:
        configured = json.loads(os.environ.get("RUNTIME_MCP_CONNECTIONS_JSON", "{}"))
        connection = configured[binding.resource_id]
        if (
            not isinstance(connection, dict)
            or connection.get("transport") != "streamable_http"
        ):
            raise ValueError("MCP connection must be streamable_http")
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        logger.warning(
            "mcp_probe_config_invalid resource_id=%s error_type=%s summary=%s",
            binding.resource_id,
            type(exc).__name__,
            redact_error_text(exc),
        )
        raise RuntimeResolutionError(
            "runtime.mcp.config_invalid",
            "connection",
            stage="mcp.config",
            message="MCP connection configuration is invalid",
            safe_public=True,
        ) from exc

    client = MultiServerMCPClient({"runtime": connection}, tool_name_prefix=False)
    try:
        tools = await client.get_tools()
    except Exception as exc:
        logger.warning(
            "mcp_probe_connect_failed resource_id=%s error_type=%s summary=%s",
            binding.resource_id,
            type(exc).__name__,
            redact_error_text(exc),
        )
        raise RuntimeResolutionError(
            "runtime.mcp.connect_failed",
            stage="mcp.discover",
            message="Failed to discover tools from MCP server",
            safe_public=True,
        ) from exc
    names = [tool.name for tool in tools]
    if len(names) != len(set(names)):
        raise RuntimeResolutionError("runtime.tool.name_conflict", "tool_name")
    if any(name not in allowed_names for name in names):
        raise RuntimeResolutionError("runtime.tool.not_allowed", "tool_name")
    return tools


class MCPProbeState(TypedDict, total=False):
    topic: str
    observed: str


_DEFAULTS = AgentDefaults(
    model_id="deepseek:DeepSeek-V4-Flash",
    system_prompt="R6 MCP resource probe.",
    prompt_version="mcp-probe-v1",
    optional_tool_names=("mcp_read",),
)


def _result_text(result: object) -> str:
    if isinstance(result, list):
        text_parts = [
            item["text"]
            for item in result
            if isinstance(item, Mapping) and isinstance(item.get("text"), str)
        ]
        if text_parts:
            return "\n".join(text_parts)
    return str(result)


async def mcp_probe(state: MCPProbeState, config: RunnableConfig) -> MCPProbeState:
    """Reconnect the server-owned binding, discover exactly one tool, and call it."""

    try:
        configurable = config.get("configurable") or {}
        if not isinstance(configurable, Mapping):
            raise RuntimeResolutionError(
                "runtime.mcp.context_missing",
                stage="mcp.config",
                message="MCP probe configurable context is invalid",
                safe_public=True,
            )
        facts = verified_delegation_from_user(configurable.get("langgraph_auth_user"))
        resolved = resolve_runtime_config(
            principal=facts.principal,
            context=parse_runtime_context(config.get("context")),
            policy=facts.policy,
            defaults=_DEFAULTS,
        )
        tools = await load_mcp_tools(
            allowed_names=resolved.optional_tool_names,
            config=config,
            principal=facts.principal,
        )
        tool = next(
            (candidate for candidate in tools if candidate.name == "mcp_read"), None
        )
        if tool is None:
            raise RuntimeResolutionError(
                "runtime.mcp.tool_missing",
                "mcp_read",
                stage="mcp.discover",
                message="Required MCP tool 'mcp_read' not found",
                safe_public=True,
            )
        result = await tool.ainvoke({"topic": state.get("topic", "GraphHarbor")})
        return {"observed": _result_text(result)}
    except RuntimeErrorBase:
        raise
    except Exception as exc:
        logger.warning(
            "mcp_probe_invoke_failed error_type=%s summary=%s",
            type(exc).__name__,
            redact_error_text(exc),
        )
        raise RuntimeResolutionError(
            "runtime.mcp.invoke_failed",
            stage="mcp.invoke",
            message="MCP probe tool invocation failed",
            safe_public=True,
        ) from exc


_builder = StateGraph(MCPProbeState)
_builder.add_node("mcp_probe", mcp_probe)
_builder.add_edge(START, "mcp_probe")
_builder.add_edge("mcp_probe", END)
_graph = _builder.compile()


async def get_agent(_config: RunnableConfig) -> Pregel:
    return _graph


__all__ = ["get_agent", "mcp_probe"]

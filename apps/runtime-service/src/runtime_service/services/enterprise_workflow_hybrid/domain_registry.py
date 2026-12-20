"""Domain & tool registry separating direct tools, sub-agent entrypoints, and HITL write tools."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

from runtime_service.services.enterprise_workflow_hybrid.schemas import (
    ActionKind,
    HybridDomain,
    RiskLevel,
)

ToolHandler = Callable[
    [dict[str, Any], Any], dict[str, Any] | Awaitable[dict[str, Any]]
]


@dataclass(frozen=True, slots=True)
class DomainToolSpec:
    """Single executable tool contract inside a hybrid domain."""

    domain: HybridDomain
    name: str
    description: str
    input_model: type[BaseModel]
    handler: ToolHandler
    action_kind: ActionKind = "read"
    risk_level: RiskLevel = "low"
    cacheable: bool = True


@dataclass(frozen=True, slots=True)
class SubAgentSpec:
    """Bounded read-only Sub-Agent specification exposed as one high-level entrypoint."""

    domain: HybridDomain
    entry_tool_name: str
    entry_description: str
    entry_input_model: type[BaseModel]
    system_prompt: str
    read_tools: tuple[DomainToolSpec, ...]
    allowed_write_tools: tuple[str, ...] = ()
    max_model_calls: int = 20
    max_tool_calls: int = 24


@dataclass(frozen=True, slots=True)
class DomainSpec:
    """Domain bundle registered into HybridDomainRegistry."""

    domain: HybridDomain
    description: str
    execution_mode: str = "direct"  # "direct" | "subagent"
    tools: tuple[DomainToolSpec, ...] = ()
    subagent_spec: SubAgentSpec | None = None
    write_tools: tuple[DomainToolSpec, ...] = ()


@dataclass(slots=True)
class HybridDomainRegistry:
    """Central domain registry hiding internal Sub-Agent read tools from top-level Planner."""

    domains: dict[HybridDomain, DomainSpec] = field(default_factory=dict)
    _visible_tools: dict[str, DomainToolSpec | SubAgentSpec] = field(
        default_factory=dict, init=False
    )
    _write_tools: dict[str, DomainToolSpec] = field(default_factory=dict, init=False)
    _subagents_by_entry: dict[str, SubAgentSpec] = field(
        default_factory=dict, init=False
    )
    _subagents_by_domain: dict[str, SubAgentSpec] = field(
        default_factory=dict, init=False
    )

    def register_domain(self, spec: DomainSpec) -> None:
        if spec.domain in self.domains:
            raise ValueError(f"Duplicate domain registered: {spec.domain}")
        self.domains[spec.domain] = spec

        for tool in spec.tools:
            self._register_visible_tool(tool)
            if tool.action_kind == "write":
                self._register_write_tool(tool)

        for write_tool in spec.write_tools:
            self._register_write_tool(write_tool)

        if spec.execution_mode == "subagent":
            if spec.subagent_spec is None:
                raise ValueError(
                    f"Sub-Agent domain requires subagent_spec: {spec.domain}"
                )
            entry_name = spec.subagent_spec.entry_tool_name
            if (
                entry_name in self._visible_tools
                or entry_name in self._subagents_by_entry
            ):
                raise ValueError(f"Duplicate subagent entrypoint: {entry_name}")
            self._visible_tools[entry_name] = spec.subagent_spec
            self._subagents_by_entry[entry_name] = spec.subagent_spec
            self._subagents_by_domain[spec.domain] = spec.subagent_spec

    def _register_visible_tool(self, tool: DomainToolSpec) -> None:
        if tool.name in self._visible_tools:
            raise ValueError(f"Duplicate visible tool: {tool.name}")
        self._visible_tools[tool.name] = tool

    def _register_write_tool(self, tool: DomainToolSpec) -> None:
        if tool.action_kind != "write":
            raise ValueError(f"Write registry rejects read tool: {tool.name}")
        if tool.name in self._write_tools and self._write_tools[tool.name] is not tool:
            raise ValueError(f"Duplicate write tool: {tool.name}")
        self._write_tools[tool.name] = tool

    def get_visible_tool(self, name: str) -> DomainToolSpec | SubAgentSpec | None:
        return self._visible_tools.get(name)

    def get_write_tool(self, domain: HybridDomain, name: str) -> DomainToolSpec | None:
        tool = self._write_tools.get(name)
        if tool is None or tool.domain != domain:
            return None
        return tool

    def get_subagent(self, entry_or_domain: str) -> SubAgentSpec | None:
        return self._subagents_by_entry.get(
            entry_or_domain
        ) or self._subagents_by_domain.get(entry_or_domain)

    def visible_tool_names(self) -> tuple[str, ...]:
        return tuple(self._visible_tools.keys())

    def all_write_tool_names(self) -> tuple[str, ...]:
        return tuple(self._write_tools.keys())

    def cacheable_direct_read_tools(self) -> tuple[str, ...]:
        return tuple(
            tool.name
            for tool in self._visible_tools.values()
            if isinstance(tool, DomainToolSpec)
            and tool.action_kind == "read"
            and tool.cacheable
        )

    def describe_catalog(
        self, target_domains: Iterable[HybridDomain] | None = None
    ) -> str:
        """Render concise tool catalog for L2 Planner without expanding internal Sub-Agent tools."""
        allowed = set(target_domains) if target_domains else None
        lines: list[str] = []
        for domain, spec in self.domains.items():
            if allowed is not None and domain not in allowed:
                continue
            lines.append(f"[{domain}] ({spec.execution_mode}) {spec.description}")
            if spec.execution_mode == "subagent" and spec.subagent_spec is not None:
                sa = spec.subagent_spec
                fields = ", ".join(sa.entry_input_model.model_fields.keys())
                lines.append(
                    f"  - {sa.entry_tool_name}({fields}) [subagent_read]: {sa.entry_description}"
                )
                continue
            for tool in spec.tools:
                fields = ", ".join(tool.input_model.model_fields.keys())
                lines.append(
                    f"  - {tool.name}({fields}) [{tool.action_kind}]: {tool.description}"
                )
        return "\n".join(lines)

"""Domain tool registry decoupling orchestration core from vertical domain plugins."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from runtime_service.services.enterprise_office.schemas import OfficeDomain

ToolHandler = Callable[
    [Mapping[str, Any], Mapping[str, Any]], Awaitable[dict[str, Any]]
]


@dataclass(frozen=True, slots=True)
class DomainToolSpec:
    """Declarative specification for one vertical office tool."""

    name: str
    domain: OfficeDomain
    action_kind: Literal["read", "write"]
    description: str
    handler: ToolHandler
    required_args: tuple[str, ...] = ()
    cacheable: bool = True


@dataclass(slots=True)
class DomainSpec:
    """Declarative specification for one vertical office domain."""

    domain: OfficeDomain
    description: str
    l0_utterances: tuple[str, ...] = ()
    default_l0_tool: str | None = None
    tools: tuple[DomainToolSpec, ...] = ()


@dataclass(slots=True)
class DomainRegistry:
    """Lookup registry for 8-domain tools, routing anchors, and action kinds."""

    _domains: dict[OfficeDomain, DomainSpec] = field(default_factory=dict)
    _tools: dict[str, DomainToolSpec] = field(default_factory=dict)

    def register_domain(self, spec: DomainSpec) -> None:
        self._domains[spec.domain] = spec
        for tool_spec in spec.tools:
            if tool_spec.domain != spec.domain:
                raise ValueError(
                    f"Tool {tool_spec.name} domain {tool_spec.domain} != {spec.domain}"
                )
            self._tools[tool_spec.name] = tool_spec

    def get_tool(self, name: str) -> DomainToolSpec | None:
        return self._tools.get(name)

    def get_domain(self, domain: OfficeDomain) -> DomainSpec | None:
        return self._domains.get(domain)

    def has_tool(self, domain: OfficeDomain, name: str) -> bool:
        spec = self._tools.get(name)
        return spec is not None and spec.domain == domain

    def list_tools(
        self, domain: OfficeDomain | None = None
    ) -> tuple[DomainToolSpec, ...]:
        if domain is None:
            return tuple(self._tools.values())
        spec = self._domains.get(domain)
        return spec.tools if spec is not None else ()

    def describe_catalog(self) -> str:
        lines: list[str] = []
        for domain, spec in self._domains.items():
            lines.append(f"[{domain}] {spec.description}")
            for t in spec.tools:
                req = f" required={list(t.required_args)}" if t.required_args else ""
                lines.append(f"  - {t.name} ({t.action_kind}){req}: {t.description}")
        return "\n".join(lines)

    def l0_routes(self) -> dict[str, tuple[str, ...]]:
        return {
            domain: spec.l0_utterances
            for domain, spec in self._domains.items()
            if spec.l0_utterances
        }

    @classmethod
    def from_domains(cls, specs: Iterable[DomainSpec]) -> DomainRegistry:
        reg = cls()
        for spec in specs:
            reg.register_domain(spec)
        return reg

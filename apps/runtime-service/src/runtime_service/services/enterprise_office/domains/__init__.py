"""Vertical domain registry builders for enterprise_office_assistant."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Collection, Sequence
from dataclasses import replace
from typing import Any

from runtime_service.services.enterprise_office.domain_registry import (
    DomainRegistry,
    DomainSpec,
)
from runtime_service.services.enterprise_office.domains.approval import (
    build_approval_domain_spec,
)
from runtime_service.services.enterprise_office.domains.data import (
    build_data_domain_spec,
)
from runtime_service.services.enterprise_office.domains.document import (
    build_document_domain_spec,
)
from runtime_service.services.enterprise_office.domains.email import (
    build_email_domain_spec,
)
from runtime_service.services.enterprise_office.domains.hr_admin import (
    build_hr_admin_domain_spec,
)
from runtime_service.services.enterprise_office.domains.knowledge import (
    build_knowledge_domain_spec,
)
from runtime_service.services.enterprise_office.domains.meeting import (
    build_meeting_domain_spec,
)
from runtime_service.services.enterprise_office.domains.project import (
    build_project_domain_spec,
)


def _filter_denied(spec: DomainSpec, denied: Collection[str]) -> DomainSpec:
    if not denied:
        return spec
    kept = tuple(t for t in spec.tools if t.name not in denied)
    default_l0 = spec.default_l0_tool if spec.default_l0_tool not in denied else None
    return replace(spec, tools=kept, default_l0_tool=default_l0)


def build_office_domain_registry(
    *,
    mcp_tools: Sequence[Any] | None = None,
    mcp_loader: Callable[[], Awaitable[Sequence[Any]]] | None = None,
    denied_tool_names: Collection[str] = (),
) -> DomainRegistry:
    """Assemble the active vertical office domains into a unified DomainRegistry."""
    denied = set(denied_tool_names)
    specs = [
        build_hr_admin_domain_spec(),
        build_knowledge_domain_spec(mcp_tools, mcp_loader=mcp_loader),
        build_meeting_domain_spec(),
        build_project_domain_spec(),
        build_approval_domain_spec(),
        build_email_domain_spec(),
        build_document_domain_spec(),
        build_data_domain_spec(),
    ]
    return DomainRegistry.from_domains(_filter_denied(spec, denied) for spec in specs)


__all__ = [
    "build_approval_domain_spec",
    "build_data_domain_spec",
    "build_document_domain_spec",
    "build_email_domain_spec",
    "build_hr_admin_domain_spec",
    "build_knowledge_domain_spec",
    "build_meeting_domain_spec",
    "build_office_domain_registry",
    "build_project_domain_spec",
]

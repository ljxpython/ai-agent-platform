"""Vertical domain assembly for enterprise_workflow_hybrid (5 direct + 2 sub-agent)."""

from __future__ import annotations

from runtime_service.services.enterprise_workflow_hybrid.domain_registry import (
    HybridDomainRegistry,
)
from runtime_service.services.enterprise_workflow_hybrid.domains.compliance_approval import (
    build_compliance_approval_domain,
)
from runtime_service.services.enterprise_workflow_hybrid.domains.contract_audit import (
    build_contract_audit_domain,
)
from runtime_service.services.enterprise_workflow_hybrid.domains.data import (
    build_data_domain,
)
from runtime_service.services.enterprise_workflow_hybrid.domains.email import (
    build_email_domain,
)
from runtime_service.services.enterprise_workflow_hybrid.domains.hr_admin import (
    build_hr_admin_domain,
)
from runtime_service.services.enterprise_workflow_hybrid.domains.knowledge import (
    build_knowledge_domain,
)
from runtime_service.services.enterprise_workflow_hybrid.domains.meeting import (
    build_meeting_domain,
)


def build_hybrid_registry() -> HybridDomainRegistry:
    """Register all 7 enterprise domains (direct read/write + read-only sub-agents)."""
    registry = HybridDomainRegistry()
    for builder in (
        build_hr_admin_domain,
        build_meeting_domain,
        build_email_domain,
        build_data_domain,
        build_knowledge_domain,
        build_compliance_approval_domain,
        build_contract_audit_domain,
    ):
        registry.register_domain(builder())
    return registry


__all__ = ["build_hybrid_registry"]

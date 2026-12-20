"""LangGraph entrypoint for the enterprise workflow hybrid assistant."""

from runtime_service.services.enterprise_workflow_hybrid.agent import get_agent

__all__ = ["get_agent"]

"""LangGraph entrypoint for the enterprise office assistant."""

from runtime_service.services.enterprise_office.agent import get_agent

__all__ = ["get_agent"]

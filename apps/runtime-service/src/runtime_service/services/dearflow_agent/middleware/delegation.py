"""Re-export shared DelegationConcurrencyMiddleware for dearflow_agent compatibility."""

from runtime_service.middlewares.delegation import DelegationConcurrencyMiddleware

__all__ = ["DelegationConcurrencyMiddleware"]

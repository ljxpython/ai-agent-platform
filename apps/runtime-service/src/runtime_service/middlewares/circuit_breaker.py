"""Re-export shared sliding-window circuit breaker primitives from runtime.model_caller."""

from runtime_service.runtime.model_caller import (
    BreakerState,
    CircuitDecision,
    ModelCircuitBreaker,
    circuit_breaker_enabled,
    default_model_circuit_breaker,
)

__all__ = [
    "BreakerState",
    "CircuitDecision",
    "ModelCircuitBreaker",
    "circuit_breaker_enabled",
    "default_model_circuit_breaker",
]

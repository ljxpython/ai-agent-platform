"""Public Runtime contracts and pure resolution entrypoints."""

from runtime_service.errors import (
    RuntimeAuthError,
    RuntimeErrorBase,
    RuntimePrivacyError,
    RuntimeResolutionError,
)
from runtime_service.runtime.access_policy import interrupts_for_access_policy
from runtime_service.runtime.auth import (
    RuntimeScope,
    VerifiedDelegation,
    verified_delegation_from_user,
    verify_delegation_claims,
    verify_delegation_token,
)
from runtime_service.runtime.contracts import (
    AgentDefaults,
    ModelConnectionBundle,
    ModelResiliencePolicy,
    ResolvedRuntimeConfig,
    RuntimeContext,
    RuntimePolicy,
    RuntimePrincipal,
)
from runtime_service.runtime.http_pool import (
    close_shared_async_clients,
    get_shared_async_client,
    maybe_shared_async_client,
)
from runtime_service.runtime.model_caller import (
    BreakerState,
    CircuitDecision,
    ModelCallOutcome,
    ModelCircuitBreaker,
    ResilientModelCaller,
    circuit_breaker_enabled,
    default_model_circuit_breaker,
    invoke_resilient_model,
)
from runtime_service.runtime.modeling import (
    build_fallback_model,
    build_model,
    fetch_model_bundle,
    fetch_model_connection,
)
from runtime_service.runtime.modes import (
    MODES,
    AgentMode,
    ModeName,
    apply_reasoning,
    resolve_mode,
)
from runtime_service.runtime.resolver import (
    parse_runtime_context,
    parse_runtime_policy,
    parse_runtime_principal,
    reject_untrusted_configurable,
    resolve_runtime_config,
    resolved_runtime_config_from_snapshot,
    runtime_config_snapshot,
    runtime_context_hash,
)
from runtime_service.runtime.resource_bindings import (
    RuntimeResourceBinding,
    resolve_resource_binding,
    thread_resource_metadata,
)
from runtime_service.runtime.sandbox_profiles import (
    SandboxGraphProfile,
    sandbox_graph_profile,
)
from runtime_service.runtime.static_deps import StaticRunDepsStore

__all__ = [
    "AgentDefaults",
    "BreakerState",
    "CircuitDecision",
    "ModelCallOutcome",
    "ModelCircuitBreaker",
    "ModelConnectionBundle",
    "ModelResiliencePolicy",
    "ResilientModelCaller",
    "ResolvedRuntimeConfig",
    "RuntimeAuthError",
    "RuntimeContext",
    "RuntimeErrorBase",
    "RuntimePrivacyError",
    "RuntimePolicy",
    "RuntimePrincipal",
    "RuntimeScope",
    "VerifiedDelegation",
    "verified_delegation_from_user",
    "RuntimeResolutionError",
    "build_model",
    "build_fallback_model",
    "fetch_model_bundle",
    "fetch_model_connection",
    "verify_delegation_token",
    "verify_delegation_claims",
    "parse_runtime_context",
    "parse_runtime_policy",
    "parse_runtime_principal",
    "resolve_runtime_config",
    "resolved_runtime_config_from_snapshot",
    "runtime_config_snapshot",
    "runtime_context_hash",
    "reject_untrusted_configurable",
    "RuntimeResourceBinding",
    "resolve_resource_binding",
    "thread_resource_metadata",
    "interrupts_for_access_policy",
    "AgentMode",
    "MODES",
    "ModeName",
    "SandboxGraphProfile",
    "StaticRunDepsStore",
    "apply_reasoning",
    "circuit_breaker_enabled",
    "close_shared_async_clients",
    "default_model_circuit_breaker",
    "get_shared_async_client",
    "invoke_resilient_model",
    "maybe_shared_async_client",
    "resolve_mode",
    "sandbox_graph_profile",
]

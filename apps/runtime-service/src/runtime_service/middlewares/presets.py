"""Transparent middleware slice helpers preserving explicit graph composition and order."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from typing import Any

from langchain.agents.middleware import AgentMiddleware

from runtime_service.middlewares.circuit_breaker import (
    ModelCircuitBreaker,
    circuit_breaker_enabled,
    default_model_circuit_breaker,
)
from runtime_service.middlewares.in_memory_summarization import (
    build_in_memory_summarization,
)
from runtime_service.middlewares.loop_detection import (
    LoopDetectionMiddleware,
    loop_detection_enabled,
    loop_observation_enabled,
)
from runtime_service.middlewares.message_queue import MessageQueueMiddleware
from runtime_service.middlewares.model_call_timeout import ModelCallTimeoutMiddleware
from runtime_service.middlewares.model_errors import ModelErrorMiddleware
from runtime_service.middlewares.model_resilience import (
    ModelResilienceMiddleware,
    ModelResilienceSummarizationMiddleware,
)
from runtime_service.middlewares.pii_redaction import (
    PiiRedactionMiddleware,
    PiiSummarizationMiddleware,
)
from runtime_service.middlewares.retry import RuntimeModelRetryMiddleware
from runtime_service.middlewares.runtime_config import RuntimeConfigMiddleware
from runtime_service.middlewares.token_budget import TokenBudgetMiddleware
from runtime_service.middlewares.tool_output_pruning import (
    ToolOutputPruningMiddleware,
    resolve_pruning_trigger_tokens,
)
from runtime_service.runtime.contracts import (
    AgentDefaults,
    ModelResiliencePolicy,
    RuntimePolicy,
    RuntimePrincipal,
)
from runtime_service.runtime.pii import PiiRedactionConfig

_UNSET_BREAKER = object()


def build_model_resilience_middlewares(
    *,
    policy: ModelResiliencePolicy,
    fallback_model: Any,
    primary_model_id: str,
    retry_metadata: Mapping[str, Any],
    error_metadata: Mapping[str, Any] | None = None,
    delegated: bool,
    context_recovery: bool = False,
    scope: str = "primary",
    circuit_breaker: ModelCircuitBreaker | None | object = _UNSET_BREAKER,
) -> list[AgentMiddleware]:
    """Assemble resilience, retry, error normalization, and per-attempt timeout in fixed order."""

    err_meta = retry_metadata if error_metadata is None else error_metadata
    breaker = (
        (default_model_circuit_breaker() if circuit_breaker_enabled() else None)
        if circuit_breaker is _UNSET_BREAKER
        else circuit_breaker
    )
    return [
        *(
            [
                ModelResilienceMiddleware(
                    policy,
                    fallback_model,
                    primary_model_id=primary_model_id,
                    context_recovery=context_recovery,
                    circuit_breaker=breaker,  # type: ignore[arg-type]
                )
            ]
            if policy.enabled
            else []
        ),
        RuntimeModelRetryMiddleware(retry_metadata, delegated=delegated),
        ModelErrorMiddleware(err_meta, scope=scope),
        ModelCallTimeoutMiddleware(
            policy.attempt_timeout_seconds if policy.enabled else None
        ),
    ]


def build_loop_detection_middlewares(
    tool_names: Iterable[str],
    *,
    observed_tools: Iterable[str] | None = None,
    scope: str = "primary",
    graph_key: str = "agent",
    metadata: Mapping[str, Any] | None = None,
    consecutive_error_warn: int | None = 3,
    consecutive_error_hard: int | None = 5,
) -> list[AgentMiddleware]:
    """Attach LoopDetectionMiddleware when detection or observation env flag is enabled."""

    if not (loop_detection_enabled() or loop_observation_enabled()):
        return []
    return [
        LoopDetectionMiddleware(
            tool_names,
            observed_tools=observed_tools,
            scope=scope,
            graph_key=graph_key,
            metadata=metadata,
            observe_only=not loop_detection_enabled(),
            consecutive_error_warn=consecutive_error_warn,
            consecutive_error_hard=consecutive_error_hard,
        )
    ]


def build_summarization_middlewares(
    *,
    auxiliary_model: Any,
    backend: Any,
    policy_enabled: bool,
    offloading: bool,
    pii_config: PiiRedactionConfig | None = None,
    executing: bool = True,
) -> list[AgentMiddleware]:
    """Select resilience-aware or PII-aware summarization when offloading is inactive."""

    if policy_enabled and not offloading:
        return [
            ModelResilienceSummarizationMiddleware(
                auxiliary_model, backend, pii_config=pii_config
            )
        ]
    if pii_config is not None and pii_config.enabled and executing and not offloading:
        return [
            PiiSummarizationMiddleware(auxiliary_model, backend, pii_config=pii_config)
        ]
    return []


def build_in_memory_context_head_middlewares(
    *,
    summary_model: Any,
    summary_prompt: str,
    pii_config: PiiRedactionConfig | None,
    principal: RuntimePrincipal,
    policy: RuntimePolicy,
    defaults: AgentDefaults,
    base_model: Any,
    model_builder: Callable[[Any], Any],
) -> list[AgentMiddleware]:
    """Assemble token cap, non-mutating summarization, and runtime config resolution."""

    active_pii = pii_config if pii_config is not None and pii_config.enabled else None
    return [
        TokenBudgetMiddleware(exit_behavior="end"),
        build_in_memory_summarization(
            summary_model,
            summary_prompt=summary_prompt,
            pii_config=active_pii,
        ),
        RuntimeConfigMiddleware(
            principal=principal,
            policy=policy,
            defaults=defaults,
            base_model=base_model,
            model_builder=model_builder,
        ),
    ]


def build_in_memory_context_tail_middlewares(
    *,
    model: Any,
    pii_config: PiiRedactionConfig | None,
    keep_recent: int = 4,
    min_chars: int = 4096,
) -> list[AgentMiddleware]:
    """Assemble queue consumption, optional PII redaction, and virtual tool pruning."""

    return [
        MessageQueueMiddleware(),
        *(
            [PiiRedactionMiddleware(pii_config)]
            if pii_config is not None and pii_config.enabled
            else []
        ),
        ToolOutputPruningMiddleware(
            keep_recent=keep_recent,
            min_chars=min_chars,
            trigger_tokens=resolve_pruning_trigger_tokens(model),
        ),
    ]


__all__ = [
    "build_in_memory_context_head_middlewares",
    "build_in_memory_context_tail_middlewares",
    "build_loop_detection_middlewares",
    "build_model_resilience_middlewares",
    "build_summarization_middlewares",
]

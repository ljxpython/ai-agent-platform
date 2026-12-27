"""Unified resilient model caller & circuit breaker for Typed StateGraphs and middlewares."""

from __future__ import annotations

import asyncio
import logging
import math
import os
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any, Literal

import anthropic
import httpx
import openai
from langchain_core.exceptions import ContextOverflowError, ModelError
from langchain_core.messages import BaseMessage
from langgraph.errors import GraphBubbleUp

from runtime_service.errors import RuntimeErrorBase, RuntimeResolutionError
from runtime_service.observability.errors import classify_exception
from runtime_service.runtime.contracts import ModelResiliencePolicy
from runtime_service.runtime.pii import PiiRedactionConfig, redact_messages
from runtime_service.runtime.run_budget import RunBudget

logger = logging.getLogger(__name__)

BreakerState = Literal["closed", "open", "half_open"]

_STATUS_CODES = {408, 429, 500, 502, 503, 504, 529}
_SDK_ERRORS = (openai.APIError, anthropic.APIError)
_QUOTA_CODES = {"insufficient_quota", "billing_hard_limit_reached", "billing_error"}
_INCOMPATIBLE_CODES = {
    "unsupported_parameter",
    "unsupported_value",
    "unsupported_content_type",
    "unsupported_image",
    "unsupported_tool",
    "model_not_supported",
}
_TRANSPORT_ERRORS = (
    TimeoutError,
    ConnectionError,
    httpx.TimeoutException,
    httpx.NetworkError,
    httpx.RemoteProtocolError,
    openai.APIConnectionError,
    anthropic.APIConnectionError,
)


def circuit_breaker_enabled() -> bool:
    value = os.getenv("RUNTIME_MODEL_CIRCUIT_BREAKER_ENABLED", "1")
    if value not in {"0", "1"}:
        raise ValueError("RUNTIME_MODEL_CIRCUIT_BREAKER_ENABLED must be 0 or 1")
    return value == "1"


@dataclass(frozen=True, slots=True)
class CircuitDecision:
    allowed: bool
    probe: bool
    state: BreakerState


@dataclass(slots=True)
class _BreakerEntry:
    window: deque[bool]
    consecutive_failures: int = 0
    state: BreakerState = "closed"
    opened_at: float = 0.0
    cooldown_seconds: float = 0.0
    trip_count: int = 0
    half_open_in_flight: bool = False


class ModelCircuitBreaker:
    """Thread-safe in-process sliding-window circuit breaker keyed by model_id."""

    def __init__(
        self,
        *,
        window_size: int = 20,
        min_samples: int = 5,
        failure_rate_threshold: float = 0.5,
        consecutive_failure_threshold: int = 5,
        base_cooldown_seconds: float = 30.0,
        max_cooldown_seconds: float = 120.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if window_size < 1 or min_samples < 1 or consecutive_failure_threshold < 1:
            raise ValueError("circuit breaker thresholds must be positive")
        if not 0.0 <= failure_rate_threshold <= 1.0:
            raise ValueError("failure_rate_threshold must be between 0 and 1")
        if base_cooldown_seconds <= 0 or max_cooldown_seconds < base_cooldown_seconds:
            raise ValueError("invalid circuit breaker cooldown configuration")
        self.window_size = window_size
        self.min_samples = min_samples
        self.failure_rate_threshold = failure_rate_threshold
        self.consecutive_failure_threshold = consecutive_failure_threshold
        self.base_cooldown_seconds = base_cooldown_seconds
        self.max_cooldown_seconds = max_cooldown_seconds
        self.clock = clock
        self._lock = threading.Lock()
        self._entries: dict[str, _BreakerEntry] = {}

    def _entry(self, key: str) -> _BreakerEntry:
        entry = self._entries.get(key)
        if entry is None:
            entry = _BreakerEntry(window=deque(maxlen=self.window_size))
            self._entries[key] = entry
        return entry

    def _trip(self, entry: _BreakerEntry, now: float) -> None:
        entry.state = "open"
        entry.opened_at = now
        entry.trip_count += 1
        entry.cooldown_seconds = min(
            self.max_cooldown_seconds,
            self.base_cooldown_seconds * (2 ** (entry.trip_count - 1)),
        )
        entry.half_open_in_flight = False

    def acquire(self, model_id: str) -> CircuitDecision:
        if not model_id:
            return CircuitDecision(allowed=True, probe=False, state="closed")
        now = self.clock()
        with self._lock:
            entry = self._entry(model_id)
            if entry.state == "closed":
                return CircuitDecision(allowed=True, probe=False, state="closed")
            if entry.state == "open":
                if now - entry.opened_at < entry.cooldown_seconds:
                    return CircuitDecision(allowed=False, probe=False, state="open")
                entry.state = "half_open"
                entry.half_open_in_flight = True
                return CircuitDecision(allowed=True, probe=True, state="half_open")
            if entry.half_open_in_flight:
                return CircuitDecision(allowed=False, probe=False, state="half_open")
            entry.half_open_in_flight = True
            return CircuitDecision(allowed=True, probe=True, state="half_open")

    def record_success(self, model_id: str) -> None:
        if not model_id:
            return
        with self._lock:
            entry = self._entry(model_id)
            was_probing = entry.state != "closed"
            entry.state = "closed"
            entry.consecutive_failures = 0
            entry.trip_count = 0
            entry.cooldown_seconds = 0.0
            entry.half_open_in_flight = False
            if was_probing:
                entry.window.clear()
            entry.window.append(True)

    def record_failure(self, model_id: str, *, transient: bool) -> None:
        if not model_id:
            return
        now = self.clock()
        with self._lock:
            entry = self._entry(model_id)
            if not transient:
                if entry.state == "half_open":
                    entry.half_open_in_flight = False
                return
            if entry.state == "half_open":
                self._trip(entry, now)
                return
            if entry.state == "open":
                return
            entry.window.append(False)
            entry.consecutive_failures += 1
            failures = sum(1 for ok in entry.window if not ok)
            rate_tripped = (
                len(entry.window) >= self.min_samples
                and (failures / len(entry.window)) > self.failure_rate_threshold
            )
            if (
                entry.consecutive_failures >= self.consecutive_failure_threshold
                or rate_tripped
            ):
                self._trip(entry, now)

    def release_probe(self, model_id: str) -> None:
        if not model_id:
            return
        with self._lock:
            entry = self._entries.get(model_id)
            if entry is not None and entry.state == "half_open":
                entry.half_open_in_flight = False

    def snapshot(self, model_id: str) -> dict[str, object]:
        with self._lock:
            entry = self._entries.get(model_id)
            if entry is None:
                return {"state": "closed", "consecutive_failures": 0, "samples": 0}
            return {
                "state": entry.state,
                "consecutive_failures": entry.consecutive_failures,
                "samples": len(entry.window),
                "cooldown_seconds": entry.cooldown_seconds,
                "trip_count": entry.trip_count,
            }

    def reset(self) -> None:
        with self._lock:
            self._entries.clear()


_DEFAULT_BREAKER = ModelCircuitBreaker()


def default_model_circuit_breaker() -> ModelCircuitBreaker:
    return _DEFAULT_BREAKER


def _provider_error(exc: Exception) -> Exception:
    if isinstance(exc, ModelError) and isinstance(exc.__cause__, _SDK_ERRORS):
        return exc.__cause__
    return exc


def _provider_codes(exc: Exception) -> set[str]:
    body = getattr(_provider_error(exc), "body", None)
    detail = body.get("error", body) if isinstance(body, Mapping) else None
    if not isinstance(detail, Mapping):
        return set()
    return {
        value for key in ("code", "type") if isinstance(value := detail.get(key), str)
    }


def is_transient_model_error(exc: Exception) -> bool:
    if isinstance(exc, (RuntimeErrorBase, ContextOverflowError, GraphBubbleUp)):
        return False
    provider = _provider_error(exc)
    if isinstance(provider, _SDK_ERRORS):
        if _provider_codes(exc) & _QUOTA_CODES:
            return False
        status = getattr(provider, "status_code", None)
        if status is not None:
            return status in _STATUS_CODES
    if isinstance(exc, ModelError):
        return exc.is_retryable
    return isinstance(provider, _TRANSPORT_ERRORS)


def retry_after_seconds(exc: Exception) -> float:
    response = getattr(_provider_error(exc), "response", None)
    raw = (
        response.headers.get("retry-after")
        if isinstance(response, httpx.Response)
        else None
    )
    if not raw:
        return 0.0
    try:
        seconds = float(raw)
    except ValueError:
        try:
            value = parsedate_to_datetime(raw)
            seconds = (
                value.replace(tzinfo=value.tzinfo or UTC) - datetime.now(UTC)
            ).total_seconds()
        except (ValueError, TypeError, OverflowError):
            return 0.0
    return max(0.0, seconds) if math.isfinite(seconds) else 0.0


def model_failure_code(
    exc: BaseException,
    *,
    partial: bool = False,
    budget_expired: bool = False,
    fallback: bool = False,
) -> str | None:
    if isinstance(exc, (RuntimeErrorBase, GraphBubbleUp)):
        return None
    if isinstance(exc, ContextOverflowError):
        return (
            "runtime.model.stream_interrupted"
            if partial
            else "runtime.model.provider_rejected"
        )
    if not isinstance(exc, (*_SDK_ERRORS, *_TRANSPORT_ERRORS, ModelError)):
        return None
    if partial:
        return "runtime.model.stream_interrupted"
    if budget_expired:
        return "runtime.model.retry_budget_exceeded"
    if fallback and _provider_codes(exc) & _INCOMPATIBLE_CODES:
        return "runtime.model.fallback_incompatible"
    return (
        "runtime.model.retry_exhausted"
        if is_transient_model_error(exc)
        else "runtime.model.provider_rejected"
    )


@dataclass(frozen=True, slots=True)
class ModelCallOutcome:
    """Telemetry-rich output returned by ResilientModelCaller.ainvoke_with_outcome."""

    message: BaseMessage | Any
    model_used: Literal["primary", "fallback"]
    attempts: int
    fallback_used: bool
    circuit_state: BreakerState
    duration_ms: int


def _effective_attempt_timeout(
    requested: float,
    *,
    total_deadline: float | None,
) -> float:
    if total_deadline is None:
        return max(0.1, requested)
    remaining = total_deadline - time.monotonic()
    if remaining <= 0:
        raise RuntimeResolutionError("runtime.model.retry_budget_exceeded")
    return max(0.1, min(requested, remaining))


class ResilientModelCaller:
    """Direct async model invocation wrapper for Typed StateGraphs without create_agent overhead.

    Enforces outbound PII redaction, shared sliding-window circuit breaking, bounded
    transient retries, automatic fallback model failover, and RunBudget deadline clamping.
    """

    def __init__(
        self,
        *,
        primary_model: Any,
        fallback_model: Any = None,
        policy: ModelResiliencePolicy | None = None,
        primary_model_id: str = "",
        pii_config: PiiRedactionConfig | None = None,
        circuit_breaker: ModelCircuitBreaker | None = None,
        run_budget: RunBudget | None = None,
        default_attempt_timeout: float = 45.0,
    ) -> None:
        self.primary_model = primary_model
        self.fallback_model = fallback_model
        self.policy = policy
        self.primary_model_id = primary_model_id
        self.pii_config = pii_config
        self.circuit_breaker = circuit_breaker
        self.run_budget = run_budget
        self.default_attempt_timeout = float(default_attempt_timeout)

    def _prepare_outbound(self, messages: Sequence[BaseMessage]) -> list[BaseMessage]:
        raw = list(messages)
        if self.pii_config is not None and self.pii_config.enabled:
            return redact_messages(raw, self.pii_config)
        return raw

    def _deadline_monotonic(self, started: float) -> float | None:
        deadlines: list[float] = []
        if self.run_budget is not None:
            deadlines.append(self.run_budget.deadline_monotonic)
        if self.policy is not None and self.policy.enabled:
            deadlines.append(started + float(self.policy.total_timeout_seconds))
        return min(deadlines) if deadlines else None

    async def _invoke_once(
        self,
        model: Any,
        messages: list[BaseMessage],
        *,
        config: Mapping[str, Any] | None,
        timeout_seconds: float,
    ) -> Any:
        coro = (
            model.ainvoke(messages, config=config)
            if config is not None
            else model.ainvoke(messages)
        )
        return await asyncio.wait_for(coro, timeout=timeout_seconds)

    async def _invoke_fallback(
        self,
        outbound: list[BaseMessage],
        *,
        config: Mapping[str, Any] | None,
        base_timeout: float,
        total_deadline: float | None,
        started: float,
        attempts: int,
        circuit_state: BreakerState,
    ) -> ModelCallOutcome:
        if self.fallback_model is None:
            raise RuntimeResolutionError("runtime.model.retry_exhausted")
        attempts += 1
        eff_timeout = _effective_attempt_timeout(
            base_timeout, total_deadline=total_deadline
        )
        try:
            msg = await self._invoke_once(
                self.fallback_model,
                outbound,
                config=config,
                timeout_seconds=eff_timeout,
            )
        except (asyncio.CancelledError, GraphBubbleUp):
            raise
        except RuntimeResolutionError:
            raise
        except Exception as fb_exc:
            budget_expired = (
                total_deadline is not None and time.monotonic() >= total_deadline
            )
            code = model_failure_code(
                fb_exc, fallback=True, budget_expired=budget_expired
            )
            if code is None:
                raise
            from runtime_service.error_redaction import redact_error_text

            model_err_code = classify_exception(fb_exc)
            logger.warning(
                "model_caller_fallback_failed code=%s model_error_code=%s "
                "error_type=%s stage=runtime.model_call summary=%s",
                code,
                model_err_code,
                type(fb_exc).__name__,
                redact_error_text(fb_exc),
            )
            err = RuntimeResolutionError(code, stage="runtime.model_call")
            err.model_error_code = model_err_code  # type: ignore[attr-defined]
            raise err from fb_exc
        return ModelCallOutcome(
            message=msg,
            model_used="fallback",
            attempts=attempts,
            fallback_used=True,
            circuit_state=circuit_state,
            duration_ms=max(1, round((time.monotonic() - started) * 1000)),
        )

    async def ainvoke_with_outcome(
        self,
        messages: Sequence[BaseMessage],
        *,
        config: Mapping[str, Any] | None = None,
        timeout_seconds: float | None = None,
    ) -> ModelCallOutcome:
        started = time.monotonic()
        outbound = self._prepare_outbound(messages)
        policy_enabled = self.policy is not None and self.policy.enabled
        base_timeout = float(
            timeout_seconds
            if timeout_seconds is not None
            else (
                self.policy.attempt_timeout_seconds
                if policy_enabled and self.policy is not None
                else self.default_attempt_timeout
            )
        )
        total_deadline = self._deadline_monotonic(started)
        max_attempts = (
            max(1, min(self.policy.max_attempts, 3))
            if policy_enabled and self.policy is not None
            else 2
        )

        breaker = self.circuit_breaker
        probing = False
        circuit_state: BreakerState = "closed"
        if breaker is not None and self.primary_model_id:
            decision = breaker.acquire(self.primary_model_id)
            circuit_state = decision.state
            probing = decision.probe
            if not decision.allowed:
                if self.fallback_model is not None and (
                    self.policy is None or self.policy.enabled
                ):
                    return await self._invoke_fallback(
                        outbound,
                        config=config,
                        base_timeout=base_timeout,
                        total_deadline=total_deadline,
                        started=started,
                        attempts=0,
                        circuit_state=circuit_state,
                    )
                raise RuntimeResolutionError("runtime.model.retry_exhausted")

        attempts = 0
        last_exc: Exception | None = None
        try:
            while attempts < max_attempts:
                attempts += 1
                eff_timeout = _effective_attempt_timeout(
                    base_timeout, total_deadline=total_deadline
                )
                try:
                    msg = await self._invoke_once(
                        self.primary_model,
                        outbound,
                        config=config,
                        timeout_seconds=eff_timeout,
                    )
                    if breaker is not None and self.primary_model_id:
                        breaker.record_success(self.primary_model_id)
                        probing = False
                    return ModelCallOutcome(
                        message=msg,
                        model_used="primary",
                        attempts=attempts,
                        fallback_used=False,
                        circuit_state=circuit_state,
                        duration_ms=max(1, round((time.monotonic() - started) * 1000)),
                    )
                except (asyncio.CancelledError, GraphBubbleUp):
                    raise
                except Exception as exc:
                    last_exc = exc
                    transient = is_transient_model_error(exc)
                    if not transient or attempts >= max_attempts:
                        if breaker is not None and self.primary_model_id:
                            breaker.record_failure(
                                self.primary_model_id, transient=transient
                            )
                            probing = False
                        break
                    delay = min(
                        max(retry_after_seconds(exc), 0.25 * (2 ** (attempts - 1))),
                        2.0,
                    )
                    if total_deadline is not None:
                        remaining = total_deadline - time.monotonic()
                        if remaining <= 0:
                            break
                        delay = min(delay, remaining)
                    if delay > 0:
                        await asyncio.sleep(delay)
        finally:
            if breaker is not None and self.primary_model_id and probing:
                breaker.release_probe(self.primary_model_id)

        assert last_exc is not None
        budget_expired = (
            total_deadline is not None and time.monotonic() >= total_deadline
        )
        code = model_failure_code(last_exc, budget_expired=budget_expired)
        if (
            self.fallback_model is not None
            and code is not None
            and code != "runtime.model.retry_budget_exceeded"
            and (self.policy is None or self.policy.enabled)
        ):
            return await self._invoke_fallback(
                outbound,
                config=config,
                base_timeout=base_timeout,
                total_deadline=total_deadline,
                started=started,
                attempts=attempts,
                circuit_state=circuit_state,
            )
        if code is None:
            raise last_exc
        from runtime_service.error_redaction import redact_error_text

        model_err_code = classify_exception(last_exc)
        logger.warning(
            "model_caller_failed code=%s model_error_code=%s "
            "error_type=%s stage=runtime.model_call summary=%s",
            code,
            model_err_code,
            type(last_exc).__name__,
            redact_error_text(last_exc),
        )
        err = RuntimeResolutionError(code, stage="runtime.model_call")
        err.model_error_code = model_err_code  # type: ignore[attr-defined]
        raise err from last_exc

    def with_response_format(
        self, response_format: Mapping[str, Any]
    ) -> ResilientModelCaller:
        """Return a shallow caller binding response_format onto compatible chat models."""
        from langchain_deepseek import ChatDeepSeek
        from langchain_openai import ChatOpenAI

        fmt = dict(response_format)

        def _bind_fmt(m: Any) -> Any:
            if m is not None and isinstance(m, (ChatOpenAI, ChatDeepSeek)):
                return m.bind(response_format=fmt)
            return m

        return ResilientModelCaller(
            primary_model=_bind_fmt(self.primary_model),
            fallback_model=_bind_fmt(self.fallback_model),
            policy=self.policy,
            primary_model_id=self.primary_model_id,
            pii_config=self.pii_config,
            circuit_breaker=self.circuit_breaker,
            run_budget=self.run_budget,
            default_attempt_timeout=self.default_attempt_timeout,
        )

    async def ainvoke(
        self,
        messages: Sequence[BaseMessage],
        *,
        config: Mapping[str, Any] | None = None,
        timeout_seconds: float | None = None,
    ) -> BaseMessage | Any:
        outcome = await self.ainvoke_with_outcome(
            messages, config=config, timeout_seconds=timeout_seconds
        )
        return outcome.message


async def invoke_resilient_model(
    model: Any,
    messages: Sequence[BaseMessage],
    *,
    fallback_model: Any = None,
    policy: ModelResiliencePolicy | None = None,
    primary_model_id: str = "",
    pii_config: PiiRedactionConfig | None = None,
    circuit_breaker: ModelCircuitBreaker | None = None,
    run_budget: RunBudget | None = None,
    timeout_seconds: float | None = None,
    config: Mapping[str, Any] | None = None,
) -> ModelCallOutcome:
    """Convenience single-shot helper wrapping ResilientModelCaller."""
    return await ResilientModelCaller(
        primary_model=model,
        fallback_model=fallback_model,
        policy=policy,
        primary_model_id=primary_model_id,
        pii_config=pii_config,
        circuit_breaker=circuit_breaker,
        run_budget=run_budget,
    ).ainvoke_with_outcome(messages, config=config, timeout_seconds=timeout_seconds)


__all__ = [
    "BreakerState",
    "CircuitDecision",
    "ModelCallOutcome",
    "ModelCircuitBreaker",
    "ResilientModelCaller",
    "circuit_breaker_enabled",
    "default_model_circuit_breaker",
    "invoke_resilient_model",
    "is_transient_model_error",
    "model_failure_code",
    "retry_after_seconds",
]

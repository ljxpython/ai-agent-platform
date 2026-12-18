from __future__ import annotations

import asyncio

import httpx
import openai
import pytest
from langchain.agents.middleware import ModelRequest, ModelResponse
from langchain_core.messages import AIMessage, HumanMessage
from support import BindableFakeChatModel

from runtime_service.errors import RuntimeResolutionError
from runtime_service.middlewares.circuit_breaker import ModelCircuitBreaker
from runtime_service.middlewares.model_resilience import ModelResilienceMiddleware
from runtime_service.runtime.contracts import ModelResiliencePolicy

PRIMARY_ID = "00000000-0000-0000-0000-000000000011"
FALLBACK_ID = "00000000-0000-0000-0000-000000000022"


def _status_error(status: int, code: str = "overloaded") -> openai.APIStatusError:
    response = httpx.Response(
        status, request=httpx.Request("POST", "https://api.invalid")
    )
    return openai.APIStatusError(
        "upstream error", response=response, body={"error": {"code": code}}
    )


def test_circuit_breaker_state_transitions_rate_and_exponential_backoff():
    now = [100.0]
    breaker = ModelCircuitBreaker(
        window_size=10,
        min_samples=5,
        failure_rate_threshold=0.5,
        consecutive_failure_threshold=5,
        base_cooldown_seconds=30.0,
        max_cooldown_seconds=120.0,
        clock=lambda: now[0],
    )

    # Non-transient errors never trip the breaker.
    for _ in range(6):
        breaker.record_failure(PRIMARY_ID, transient=False)
    assert breaker.acquire(PRIMARY_ID).state == "closed"

    # Rate-based trip: 2 successes + 3 transient failures = 60% > 50% (5 samples).
    breaker.record_success(PRIMARY_ID)
    breaker.record_success(PRIMARY_ID)
    for _ in range(3):
        breaker.record_failure(PRIMARY_ID, transient=True)
    snap = breaker.snapshot(PRIMARY_ID)
    assert snap["state"] == "open"
    assert snap["cooldown_seconds"] == 30.0
    assert breaker.acquire(PRIMARY_ID).allowed is False

    # After 30s, exactly ONE half-open probe is allowed; concurrent caller is bypassed.
    now[0] += 30.0
    probe = breaker.acquire(PRIMARY_ID)
    concurrent = breaker.acquire(PRIMARY_ID)
    assert probe.allowed is True and probe.probe is True and probe.state == "half_open"
    assert concurrent.allowed is False and concurrent.state == "half_open"

    # Probe failure re-opens with doubled cooldown (60s -> capped at 120s).
    breaker.record_failure(PRIMARY_ID, transient=True)
    assert breaker.snapshot(PRIMARY_ID)["state"] == "open"
    assert breaker.snapshot(PRIMARY_ID)["cooldown_seconds"] == 60.0

    # Probe success restores closed state and clears old failure window.
    now[0] += 60.0
    assert breaker.acquire(PRIMARY_ID).allowed is True
    breaker.record_success(PRIMARY_ID)
    assert breaker.snapshot(PRIMARY_ID)["state"] == "closed"
    assert breaker.snapshot(PRIMARY_ID)["trip_count"] == 0


def test_resilience_middleware_bypasses_open_primary_with_zero_latency():
    now = [0.0]
    breaker = ModelCircuitBreaker(
        consecutive_failure_threshold=2,
        base_cooldown_seconds=30.0,
        clock=lambda: now[0],
    )
    primary = BindableFakeChatModel(responses=["primary"])
    backup = BindableFakeChatModel(responses=["backup"])
    policy = ModelResiliencePolicy(
        enabled=True, fallback_model_id=FALLBACK_ID, max_attempts=2
    )
    mw = ModelResilienceMiddleware(
        policy,
        backup,
        primary_model_id=PRIMARY_ID,
        circuit_breaker=breaker,
    )

    # Trip breaker via 2 transient failures on primary.
    breaker.record_failure(PRIMARY_ID, transient=True)
    breaker.record_failure(PRIMARY_ID, transient=True)
    assert breaker.snapshot(PRIMARY_ID)["state"] == "open"

    called_models: list[str] = []

    async def handler(candidate):
        called_models.append(
            "B" if getattr(candidate.model, "responses", None) == ["backup"] else "A"
        )
        return ModelResponse(result=[AIMessage(content="from-backup")])

    resp = asyncio.run(
        mw.awrap_model_call(
            ModelRequest(model=primary, messages=[HumanMessage("hi")]), handler
        )
    )
    assert called_models == ["B"]
    meta = resp.result[0].response_metadata["platform_model_resilience"]
    assert meta["effective_model_id"] == FALLBACK_ID
    assert meta["fallback_used"] is True
    assert meta["circuit_breaker_state"] == "open"

    # Without fallback, OPEN breaker fast-fails without touching upstream.
    mw_no_backup = ModelResilienceMiddleware(
        ModelResiliencePolicy(enabled=True, max_attempts=2),
        None,
        primary_model_id=PRIMARY_ID,
        circuit_breaker=breaker,
    )
    called_models.clear()
    with pytest.raises(RuntimeResolutionError, match="retry_exhausted"):
        asyncio.run(
            mw_no_backup.awrap_model_call(
                ModelRequest(model=primary, messages=[HumanMessage("hi")]), handler
            )
        )
    assert called_models == []


def test_cancelled_half_open_probe_releases_slot():
    now = [0.0]
    breaker = ModelCircuitBreaker(
        consecutive_failure_threshold=1,
        base_cooldown_seconds=10.0,
        clock=lambda: now[0],
    )
    breaker.record_failure(PRIMARY_ID, transient=True)
    now[0] += 10.0

    primary = BindableFakeChatModel(responses=["ok"])
    mw = ModelResilienceMiddleware(
        ModelResiliencePolicy(enabled=True, max_attempts=1),
        None,
        primary_model_id=PRIMARY_ID,
        circuit_breaker=breaker,
    )

    async def run():
        started = asyncio.Event()

        async def slow_handler(_candidate):
            started.set()
            await asyncio.sleep(1.0)

        task = asyncio.create_task(
            mw.awrap_model_call(
                ModelRequest(model=primary, messages=[HumanMessage("hi")]), slow_handler
            )
        )
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())
    # Probe slot was released cleanly rather than staying stuck.
    decision = breaker.acquire(PRIMARY_ID)
    assert decision.allowed is True and decision.probe is True

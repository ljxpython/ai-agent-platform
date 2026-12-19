from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime, timedelta

import httpx
import openai
import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langgraph.errors import GraphBubbleUp

from runtime_service.errors import RuntimeResolutionError
from runtime_service.runtime import (
    ModelCircuitBreaker,
    ModelResiliencePolicy,
    ResilientModelCaller,
    invoke_resilient_model,
)
from runtime_service.runtime.pii import PiiRedactionConfig
from runtime_service.runtime.run_budget import RunBudget


def _transient_503() -> openai.APIStatusError:
    request = httpx.Request("POST", "https://api.example.com/v1/chat/completions")
    response = httpx.Response(503, request=request)
    return openai.APIStatusError("overloaded", response=response, body=None)


class _DummyModel:
    def __init__(self, handler) -> None:
        self._handler = handler
        self.calls: list[list] = []

    async def ainvoke(self, messages, config=None):
        self.calls.append(list(messages))
        res = self._handler(len(self.calls), messages)
        if isinstance(res, BaseException):
            raise res
        return res


def test_resilient_model_caller_redacts_pii_and_succeeds() -> None:
    pii = PiiRedactionConfig(True, "secret-key-for-tests-1234", scope=("t", "p", "th"))
    model = _DummyModel(lambda _n, _msgs: AIMessage(content="ok"))
    caller = ResilientModelCaller(primary_model=model, pii_config=pii)

    outcome = asyncio.run(
        caller.ainvoke_with_outcome(
            [
                SystemMessage(content="system prompt"),
                HumanMessage(content="联系邮箱 alice@example.com 手机 13812345678"),
            ]
        )
    )
    assert outcome.model_used == "primary"
    assert outcome.attempts == 1
    assert not outcome.fallback_used
    sent_text = model.calls[0][1].content
    assert "alice@example.com" not in sent_text
    assert "13812345678" not in sent_text


def test_resilient_model_caller_retries_transient_then_fails_over_and_opens_breaker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _fast_sleep(_sec: float) -> None:
        return None

    monkeypatch.setattr(asyncio, "sleep", _fast_sleep)

    breaker = ModelCircuitBreaker(
        consecutive_failure_threshold=1,
        base_cooldown_seconds=30.0,
        max_cooldown_seconds=60.0,
    )
    primary = _DummyModel(lambda _n, _msgs: _transient_503())
    fallback = _DummyModel(lambda _n, _msgs: AIMessage(content="fallback ok"))
    policy = ModelResiliencePolicy(
        enabled=True,
        fallback_model_id="11111111-1111-1111-1111-111111111111",
        max_attempts=2,
        attempt_timeout_seconds=10,
        total_timeout_seconds=30,
    )
    caller = ResilientModelCaller(
        primary_model=primary,
        fallback_model=fallback,
        policy=policy,
        primary_model_id="primary-model",
        circuit_breaker=breaker,
    )

    first = asyncio.run(caller.ainvoke_with_outcome([HumanMessage(content="hi")]))
    assert first.model_used == "fallback"
    assert first.fallback_used is True
    assert first.attempts == 3  # 2 primary attempts + 1 fallback
    assert len(primary.calls) == 2
    assert breaker.snapshot("primary-model")["state"] == "open"

    # Second call sees open circuit breaker and skips primary directly to fallback.
    second = asyncio.run(caller.ainvoke_with_outcome([HumanMessage(content="hi 2")]))
    assert second.model_used == "fallback"
    assert second.attempts == 1
    assert second.circuit_state == "open"
    assert len(primary.calls) == 2
    assert len(fallback.calls) == 2


def test_resilient_model_caller_propagates_control_flow_and_enforces_budget() -> None:
    class _Interrupt(GraphBubbleUp):
        pass

    interrupter = _DummyModel(lambda _n, _msgs: _Interrupt("pause"))
    fallback = _DummyModel(lambda _n, _msgs: AIMessage(content="should not run"))
    with pytest.raises(_Interrupt):
        asyncio.run(
            invoke_resilient_model(
                interrupter,
                [HumanMessage(content="hi")],
                fallback_model=fallback,
            )
        )
    assert len(fallback.calls) == 0

    expired_budget = RunBudget(
        run_id="r1",
        thread_id="t1",
        deadline_at=datetime.now(UTC) - timedelta(seconds=1),
        timeout_seconds=10.0,
        deadline_monotonic=time.monotonic() - 1.0,
        wrapup_reserve_seconds=1,
    )
    with pytest.raises(RuntimeResolutionError) as exc_info:
        asyncio.run(
            invoke_resilient_model(
                _DummyModel(lambda _n, _msgs: AIMessage(content="late")),
                [HumanMessage(content="hi")],
                run_budget=expired_budget,
            )
        )
    assert exc_info.value.code == "runtime.model.retry_budget_exceeded"

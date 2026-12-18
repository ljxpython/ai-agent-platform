"""Tests for 512 KB state/checkpoint size alerting and startup guardrail audit logs."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from langchain_core.messages import HumanMessage

from runtime_service.middlewares import (
    DEFAULT_STATE_SIZE_WARN_BYTES,
    StateSizeAlertMiddleware,
    measure_state_bytes,
    resolve_state_size_warn_bytes,
)
from runtime_service.observability import startup as startup_mod


def test_state_size_warn_threshold_defaults_to_512kb_and_respects_env(
    monkeypatch,
) -> None:
    monkeypatch.delenv("RUNTIME_STATE_SIZE_WARN_BYTES", raising=False)
    assert DEFAULT_STATE_SIZE_WARN_BYTES == 524_288
    assert resolve_state_size_warn_bytes() == 524_288

    monkeypatch.setenv("RUNTIME_STATE_SIZE_WARN_BYTES", "1048576")
    assert resolve_state_size_warn_bytes() == 1_048_576

    monkeypatch.setenv("RUNTIME_STATE_SIZE_WARN_BYTES", "invalid")
    assert resolve_state_size_warn_bytes() == 524_288

    monkeypatch.setenv("RUNTIME_STATE_SIZE_WARN_BYTES", "0")
    assert resolve_state_size_warn_bytes() == 0


def test_state_size_alert_middleware_logs_only_above_threshold_and_never_raises(
    monkeypatch,
) -> None:
    events: list[dict] = []
    monkeypatch.setattr(
        "runtime_service.middlewares.state_size_alert.log_context_metric",
        lambda fields: events.append(fields),
    )
    mw = StateSizeAlertMiddleware(graph_key="test_graph", warn_bytes=200)

    small_state = {"messages": [HumanMessage(content="hi")]}
    assert mw.after_agent(small_state, SimpleNamespace()) is None
    assert events == []

    large_state = {
        "messages": [HumanMessage(content="x" * 500)],
        "extra_blob": "y" * 100,
    }
    total_bytes, top_keys = measure_state_bytes(large_state)
    assert total_bytes > 500
    assert "messages" in top_keys

    assert asyncio.run(mw.aafter_agent(large_state, SimpleNamespace())) is None
    assert len(events) == 1
    assert events[0]["event"] == "runtime.checkpoint.size_warning"
    assert events[0]["graph_key"] == "test_graph"
    assert events[0]["threshold_bytes"] == 200
    assert events[0]["message_count"] == 1

    # Fail-soft even if logging backend raises.
    monkeypatch.setattr(
        "runtime_service.middlewares.state_size_alert.log_context_metric",
        lambda _fields: (_ for _ in ()).throw(RuntimeError("sink down")),
    )
    assert mw.after_agent(large_state, SimpleNamespace()) is None


def test_startup_guardrail_audit_emits_structured_flags(monkeypatch) -> None:
    recorded: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        startup_mod,
        "log_diagnostic",
        lambda event, fields: recorded.append((event, dict(fields))),
    )

    # 1. Unset env vars must faithfully reflect actual module defaults (no optimistic masking).
    for key in (
        "AGENT_CONTEXT_MANAGEMENT_ENABLED",
        "AGENT_LOOP_DETECTION_ENABLED",
        "AGENT_LOOP_OBSERVATION_ENABLED",
        "RUNTIME_TOKEN_BUDGET_ENABLED",
        "RUNTIME_TOKEN_BUDGET_EXIT_BEHAVIOR",
        "RUNTIME_MODEL_CIRCUIT_BREAKER_ENABLED",
        "RUNTIME_TOOL_CACHE_ENABLED",
        "RUNTIME_GATEWAY_BUDGET_ENABLED",
        "RUNTIME_USAGE_ENABLED",
        "RUNTIME_STATE_SIZE_WARN_BYTES",
    ):
        monkeypatch.delenv(key, raising=False)

    defaults_snapshot = startup_mod.log_guardrail_startup_audit()
    assert defaults_snapshot == {
        "context_management_enabled": False,
        "loop_detection_enabled": False,
        "loop_observation_enabled": False,
        "token_budget_enabled": False,
        "token_budget_exit_behavior": "error",
        "model_circuit_breaker_enabled": True,
        "tool_cache_enabled": True,
        "gateway_budget_enabled": False,
        "usage_enabled": False,
        "state_size_warn_bytes": 524_288,
    }

    # 2. Explicit env overrides match local/production settings accurately.
    monkeypatch.setenv("AGENT_CONTEXT_MANAGEMENT_ENABLED", "1")
    monkeypatch.setenv("AGENT_LOOP_DETECTION_ENABLED", "1")
    monkeypatch.setenv("AGENT_LOOP_OBSERVATION_ENABLED", "0")
    monkeypatch.setenv("RUNTIME_TOKEN_BUDGET_ENABLED", "false")
    monkeypatch.setenv("RUNTIME_TOKEN_BUDGET_EXIT_BEHAVIOR", "end")
    monkeypatch.setenv("RUNTIME_MODEL_CIRCUIT_BREAKER_ENABLED", "1")
    monkeypatch.setenv("RUNTIME_TOOL_CACHE_ENABLED", "1")
    monkeypatch.setenv("RUNTIME_GATEWAY_BUDGET_ENABLED", "true")
    monkeypatch.setenv("RUNTIME_USAGE_ENABLED", "true")
    monkeypatch.setenv("RUNTIME_STATE_SIZE_WARN_BYTES", "524288")

    snapshot = startup_mod.log_guardrail_startup_audit()
    assert snapshot == {
        "context_management_enabled": True,
        "loop_detection_enabled": True,
        "loop_observation_enabled": False,
        "token_budget_enabled": False,
        "token_budget_exit_behavior": "end",
        "model_circuit_breaker_enabled": True,
        "tool_cache_enabled": True,
        "gateway_budget_enabled": True,
        "usage_enabled": True,
        "state_size_warn_bytes": 524_288,
    }
    assert len(recorded) == 2
    assert recorded[-1][0] == "runtime.startup.guardrail_audit"
    assert recorded[-1][1]["state_size_warn_bytes"] == 524_288

from __future__ import annotations

import asyncio

import pytest
from langchain.agents import create_agent
from langchain.tools import tool
from langchain_core.messages import AIMessage
from langchain_core.tools import ToolException
from support import BindableFakeMessagesChatModel

from runtime_service.errors import RuntimeExecutionError
from runtime_service.middlewares.execution_budget import WRAPUP_INSTRUCTION
from runtime_service.middlewares.loop_detection import LoopDetectionMiddleware


def test_custom_observed_tools_catches_expert_tool_loops():
    @tool
    def read_case_diagnosis_packet(run_id: str, case_key: str) -> str:
        """Read one diagnosis packet."""
        return f"{run_id}:{case_key}"

    responses = [
        AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "read_case_diagnosis_packet",
                    "args": {"run_id": "r1", "case_key": "c1"},
                    "id": f"call-{i}",
                }
            ],
        )
        for i in range(6)
    ] + [AIMessage(content="done")]

    graph = create_agent(
        BindableFakeMessagesChatModel(responses=responses),
        tools=[read_case_diagnosis_packet],
        middleware=[
            LoopDetectionMiddleware(
                ["read_case_diagnosis_packet"],
                observed_tools=["read_case_diagnosis_packet"],
                graph_key="eval_diagnosis",
            )
        ],
    )
    with pytest.raises(RuntimeExecutionError, match="runtime.loop.detected"):
        asyncio.run(graph.ainvoke({"messages": [("user", "diagnose")]}))


@pytest.mark.parametrize("succeed", [False, True])
def test_consecutive_error_tracking_blocks_tweaked_errors_but_allows_success_pagination(
    succeed,
):
    seen_warnings: list[bool] = []

    class CaptureWrapup(LoopDetectionMiddleware):
        async def awrap_model_call(self, request, handler):
            wrapped = await super().awrap_model_call(
                request, lambda req: asyncio.sleep(0, result=req)
            )
            seen_warnings.append(
                WRAPUP_INSTRUCTION in getattr(wrapped.system_message, "text", "")
            )
            return await handler(wrapped)

    @tool
    def inspect_run_incident(run_id: str, page: int) -> str:
        """Inspect incident logs."""
        if not succeed:
            raise ToolException(f"upstream_502_page_{page}")
        return f"page-{page}-ok"

    inspect_run_incident.handle_tool_error = True
    responses = [
        AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "inspect_run_incident",
                    "args": {"run_id": "r1", "page": i + 1},
                    "id": f"err-{i}",
                }
            ],
        )
        for i in range(6)
    ] + [AIMessage(content="finished")]

    graph = create_agent(
        BindableFakeMessagesChatModel(responses=responses),
        tools=[inspect_run_incident],
        middleware=[
            CaptureWrapup(
                ["inspect_run_incident"],
                observed_tools=["inspect_run_incident"],
                consecutive_error_warn=3,
                consecutive_error_hard=5,
            )
        ],
    )

    if succeed:
        out = asyncio.run(
            graph.ainvoke({"messages": [("user", "check")]}, {"recursion_limit": 50})
        )
        assert out["messages"][-1].content == "finished"
        assert not any(seen_warnings)
    else:
        with pytest.raises(RuntimeExecutionError, match="runtime.loop.detected"):
            asyncio.run(
                graph.ainvoke(
                    {"messages": [("user", "check")]}, {"recursion_limit": 50}
                )
            )
        assert seen_warnings[:4] == [False, False, False, True]


def test_consecutive_errors_in_observe_only_mode_do_not_block(monkeypatch):
    events: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        "runtime_service.middlewares.loop_detection.log_diagnostic",
        lambda event, payload: events.append((event, dict(payload))),
    )
    monkeypatch.setattr(
        "runtime_service.middlewares.loop_detection.record_diagnostic_event",
        lambda event, payload: None,
    )

    @tool
    def sql_db_query(sql: str) -> str:
        """Run read-only SQL."""
        raise ToolException(f"syntax_error:{sql}")

    sql_db_query.handle_tool_error = True
    responses = [
        AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "sql_db_query",
                    "args": {"sql": f"SELECT {i}"},
                    "id": f"q-{i}",
                }
            ],
        )
        for i in range(5)
    ] + [AIMessage(content="summary")]

    graph = create_agent(
        BindableFakeMessagesChatModel(responses=responses),
        tools=[sql_db_query],
        middleware=[
            LoopDetectionMiddleware(
                ["sql_db_query"],
                observed_tools=["sql_db_query"],
                observe_only=True,
                consecutive_error_warn=3,
                consecutive_error_hard=5,
            )
        ],
    )
    out = asyncio.run(
        graph.ainvoke({"messages": [("user", "query")]}, {"recursion_limit": 50})
    )
    assert out["messages"][-1].content == "summary"
    assert any(
        event == "runtime.loop.observation"
        and payload.get("code") == "consecutive_tool_errors_suspected"
        for event, payload in events
    )


def test_presets_wire_loop_detection_and_circuit_breaker_from_env(monkeypatch):
    from langchain_core.language_models.fake_chat_models import FakeListChatModel

    from runtime_service.middlewares.circuit_breaker import ModelCircuitBreaker
    from runtime_service.middlewares.model_resilience import ModelResilienceMiddleware
    from runtime_service.middlewares.presets import (
        build_loop_detection_middlewares,
        build_model_resilience_middlewares,
    )
    from runtime_service.runtime.contracts import ModelResiliencePolicy

    monkeypatch.setenv("AGENT_LOOP_DETECTION_ENABLED", "0")
    monkeypatch.setenv("AGENT_LOOP_OBSERVATION_ENABLED", "0")
    assert build_loop_detection_middlewares(["inspect_run_incident"]) == []

    monkeypatch.setenv("AGENT_LOOP_OBSERVATION_ENABLED", "1")
    obs = build_loop_detection_middlewares(
        ["inspect_run_incident", "write_file"],
        observed_tools=["inspect_run_incident"],
        graph_key="platform_assistant",
    )
    assert len(obs) == 1
    assert obs[0].observe_only is True
    assert obs[0].observed_tools == frozenset({"inspect_run_incident"})
    assert obs[0].consecutive_error_warn == 3
    assert obs[0].consecutive_error_hard == 5

    monkeypatch.setenv("AGENT_LOOP_DETECTION_ENABLED", "1")
    active = build_loop_detection_middlewares(
        ["read_case_diagnosis_packet", "emit_optimization_plan"],
        observed_tools=["read_case_diagnosis_packet"],
        graph_key="eval_diagnosis",
    )
    assert len(active) == 1 and active[0].observe_only is False
    assert active[0].observed_tools == frozenset({"read_case_diagnosis_packet"})

    monkeypatch.setenv("RUNTIME_MODEL_CIRCUIT_BREAKER_ENABLED", "1")
    resilience = build_model_resilience_middlewares(
        policy=ModelResiliencePolicy(
            enabled=True,
            fallback_model_id="00000000-0000-0000-0000-000000000099",
        ),
        fallback_model=FakeListChatModel(responses=["backup"]),
        primary_model_id="00000000-0000-0000-0000-000000000088",
        retry_metadata={},
        delegated=True,
    )
    assert isinstance(resilience[0], ModelResilienceMiddleware)
    assert isinstance(resilience[0].circuit_breaker, ModelCircuitBreaker)

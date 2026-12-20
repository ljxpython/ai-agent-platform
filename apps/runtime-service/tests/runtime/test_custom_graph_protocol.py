"""Unit tests for custom_graph_protocol shared runtime helpers."""

from __future__ import annotations

import asyncio
from typing import TypedDict

from langchain_core.messages import AIMessage, ToolMessage
from langgraph.graph import END, START, StateGraph

from runtime_service.runtime.custom_graph_protocol import (
    CUSTOM_GRAPH_INTERNAL_TAGS,
    SUBAGENT_PROGRESS_EVENT_TYPE,
    build_clarification_interrupt_payload,
    build_hitl_interrupt_payload,
    build_reply_ai_message,
    emit_subagent_progress,
    emit_tool_evidence_messages,
    extract_subagent_steps,
    normalize_evidence_sources,
    probe_copy,
    stream_subagent_with_progress,
    with_internal_llm_tags,
)


def test_with_internal_llm_tags_adds_nostream_without_mutation() -> None:
    original = {"tags": ["trace-me"], "metadata": {"step": 1}}
    tagged = with_internal_llm_tags(original)
    assert original["tags"] == ["trace-me"]
    for tag in CUSTOM_GRAPH_INTERNAL_TAGS:
        assert tag in tagged["tags"]
    assert "trace-me" in tagged["tags"]
    assert tagged["metadata"] == {"step": 1}


def test_build_reply_ai_message_preserves_reasoning_and_fallback() -> None:
    source = AIMessage(
        id="lc_run--preserve-123",
        content="",
        additional_kwargs={"reasoning_content": "先核查条款再下结论"},
        response_metadata={
            "finish_reason": "stop",
            "model_name": "deepseek-v4.1-flash",
        },
        usage_metadata={"input_tokens": 12, "output_tokens": 8, "total_tokens": 20},
    )
    msg = build_reply_ai_message(source, content_text="   ", fallback_text="默认兜底")
    assert msg.id == "lc_run--preserve-123"
    assert msg.content == "默认兜底"
    assert msg.additional_kwargs["reasoning_content"] == "先核查条款再下结论"
    assert msg.response_metadata["finish_reason"] == "stop"
    assert msg.usage_metadata == {
        "input_tokens": 12,
        "output_tokens": 8,
        "total_tokens": 20,
    }


def test_emit_tool_evidence_messages_pairs_and_deduplicates() -> None:
    emitted = emit_tool_evidence_messages(
        [
            {
                "call_id": "c1",
                "tool_name": "run_contract_audit",
                "args": {"contract_id": "CTR-1"},
                "content": {"status": "ok"},
                "status": "ok",
                "duration_ms": 120,
            },
            {
                "call_id": "c2",
                "tool_name": "broken_tool",
                "args": {},
                "content": "boom",
                "status": "error",
            },
        ]
    )
    assert len(emitted) == 3
    assert isinstance(emitted[0], AIMessage)
    assert [tc["id"] for tc in emitted[0].tool_calls] == ["c1", "c2"]
    assert isinstance(emitted[1], ToolMessage)
    assert emitted[1].status == "success"
    assert emitted[1].response_metadata["duration_ms"] == 120
    assert isinstance(emitted[2], ToolMessage)
    assert emitted[2].status == "error"

    deduped = emit_tool_evidence_messages(
        [
            {
                "call_id": "c1",
                "tool_name": "run_contract_audit",
                "args": {},
                "content": "x",
            }
        ],
        existing_messages=emitted,
    )
    assert deduped == []


def test_hitl_and_clarification_payload_builders() -> None:
    hitl = build_hitl_interrupt_payload(
        pending_actions=[
            {"tool_name": "submit_compliance_approval", "args": {"project_id": "P1"}}
        ],
        message="确认执行",
        extra={"pending_writes": [{"tool_name": "submit_compliance_approval"}]},
    )
    assert hitl["kind"] == "hitl_approval"
    assert hitl["action_requests"] == [
        {"name": "submit_compliance_approval", "args": {"project_id": "P1"}}
    ]
    assert hitl["review_configs"] == [
        {
            "action_name": "submit_compliance_approval",
            "allowed_decisions": ["approve", "edit", "reject"],
        }
    ]

    clarify_select = build_clarification_interrupt_payload(
        question="请选择员工", options=["EMP-002", "EMP-009"]
    )
    assert clarify_select["schema_version"] == 1
    assert clarify_select["fields"][0]["type"] == "select"
    assert len(clarify_select["fields"][0]["options"]) == 2

    clarify_text = build_clarification_interrupt_payload(question="请补充编号")
    assert clarify_text["fields"][0]["type"] == "text"


def test_probe_copy_preserves_full_nodes() -> None:
    class _State(TypedDict):
        x: int

    builder = StateGraph(_State)
    builder.add_node("prepare", lambda s: s)
    builder.add_node("hitl_gate", lambda s: s)
    builder.add_edge(START, "prepare")
    builder.add_edge("prepare", "hitl_gate")
    builder.add_edge("hitl_gate", END)
    static_graph = builder.compile()
    copy_graph = probe_copy(static_graph)
    assert set(copy_graph.nodes) == set(static_graph.nodes)
    assert copy_graph is not static_graph


def test_emit_subagent_progress_noop_outside_stream_and_forwards_with_writer(
    monkeypatch,
) -> None:
    assert (
        emit_subagent_progress(
            task_id="t1",
            domain="contract_audit",
            tool_name="run_contract_audit",
            status="started",
        )
        is None
    )
    captured: list[dict] = []
    monkeypatch.setattr(
        "runtime_service.runtime.custom_graph_protocol.get_stream_writer",
        lambda: captured.append,
    )
    res = emit_subagent_progress(
        task_id="t1",
        domain="contract_audit",
        tool_name="run_contract_audit",
        status="step",
        run_id="r-1",
        step_index=1,
        step_tool="diff_contract_versions",
        step_status="ok",
        summary="v2->v3 diff done",
        duration_ms=42,
    )
    assert res is not None
    assert len(captured) == 1
    assert captured[0]["type"] == SUBAGENT_PROGRESS_EVENT_TYPE
    assert captured[0]["step_tool"] == "diff_contract_versions"
    assert captured[0]["duration_ms"] == 42


def test_extract_subagent_steps_and_normalize_evidence_sources() -> None:
    msgs = [
        AIMessage(
            content="",
            tool_calls=[
                {
                    "id": "c1",
                    "name": "diff_contract_versions",
                    "args": {"contract_id": "CTR-1"},
                }
            ],
        ),
        ToolMessage(
            content='{"diffs": [{"section_no": "7.3", "change": "200万 -> 20万"}]}',
            tool_call_id="c1",
            name="diff_contract_versions",
        ),
    ]
    steps = extract_subagent_steps(msgs)
    assert len(steps) == 1
    assert steps[0]["call_id"] == "c1"
    assert steps[0]["args"] == {"contract_id": "CTR-1"}
    assert "7.3" in steps[0]["output"]

    normalized = normalize_evidence_sources(
        [{"source_ref": "v3#7.3", "title": "v3 第7.3条 赔偿上限"}],
        facts=[{"field": "赔偿上限", "value": "200万 -> 20万", "source_ref": "v3#7.3"}],
        steps=steps,
    )
    assert normalized[0]["kind"] == "subagent_fact"
    assert "200万 -> 20万" in normalized[0]["preview"]


def test_stream_subagent_with_progress_preserves_concurrent_call_indices(
    monkeypatch,
) -> None:
    class _MockAgent:
        async def astream(self, *_args, **_kwargs):
            yield (
                "updates",
                {
                    "model": {
                        "messages": [
                            AIMessage(
                                content="",
                                tool_calls=[
                                    {"id": "c1", "name": "tool_a", "args": {"k": 1}},
                                    {"id": "c2", "name": "tool_b", "args": {"k": 2}},
                                ],
                            )
                        ]
                    }
                },
            )
            yield (
                "updates",
                {
                    "tools": {
                        "messages": [
                            ToolMessage(
                                content="res_b", tool_call_id="c2", name="tool_b"
                            )
                        ]
                    }
                },
            )
            yield (
                "updates",
                {
                    "tools": {
                        "messages": [
                            ToolMessage(
                                content="res_a", tool_call_id="c1", name="tool_a"
                            )
                        ]
                    }
                },
            )
            yield ("values", {"messages": []})

    captured: list[dict] = []
    monkeypatch.setattr(
        "runtime_service.runtime.custom_graph_protocol.get_stream_writer",
        lambda: captured.append,
    )
    asyncio.run(
        stream_subagent_with_progress(
            sub_agent=_MockAgent(),
            sub_prompt="go",
            child_config={},
            task_id="t1",
            domain="contract_audit",
            entry_tool_name="run_contract_audit",
            run_id="r-1",
        )
    )
    done_a = next(
        e
        for e in captured
        if e.get("step_call_id") == "c1" and e.get("step_status") == "ok"
    )
    done_b = next(
        e
        for e in captured
        if e.get("step_call_id") == "c2" and e.get("step_status") == "ok"
    )
    assert done_a["step_index"] == 1
    assert done_a["summary"] == "res_a"
    assert done_b["step_index"] == 2
    assert done_b["summary"] == "res_b"

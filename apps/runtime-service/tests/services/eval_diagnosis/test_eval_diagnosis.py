"""Tests for the eval_diagnosis service package, tools, skills, and trace cleaner."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json

from runtime_service.graphs import eval_diagnosis
from runtime_service.observability.trace_cleaner import clean_mlflow_spans
from runtime_service.runtime.capabilities import graph_tools
from runtime_service.services.eval_diagnosis import tools as diagnosis_tools
from runtime_service.services.eval_diagnosis.capabilities import TOOL_NAMES


def test_eval_diagnosis_supports_schema_only_introspection():
    graph = asyncio.run(eval_diagnosis.get_agent({}))
    assert graph is not None


def test_eval_internal_post_signs_hmac_headers(monkeypatch):
    monkeypatch.setenv(
        "PLATFORM_RUNTIME_MODEL_CONFIG_URL",
        "http://127.0.0.1:2142/api/runtime/internal/model-config",
    )
    monkeypatch.setenv("PLATFORM_RUNTIME_DELEGATION_SECRET", "sec-123")
    captured = {}

    class _FakeResp:
        def raise_for_status(self):
            return None

        def json(self):
            return {"ok": True}

    class _FakeClient:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, *, content, headers):
            captured["url"] = url
            captured["content"] = content
            captured["headers"] = headers
            return _FakeResp()

    monkeypatch.setattr(diagnosis_tools.httpx, "Client", _FakeClient)
    res = diagnosis_tools.eval_internal_post(
        "diagnosis-evidence",
        "/api/evaluation/internal/diagnosis-evidence",
        {"project_id": "p1", "run_id": "r1", "ref": "overview"},
    )
    assert res == {"ok": True}
    assert (
        captured["url"]
        == "http://127.0.0.1:2142/api/evaluation/internal/diagnosis-evidence"
    )
    expected_sig = hmac.new(
        b"sec-123",
        b"\n".join(
            [
                b"diagnosis-evidence",
                captured["headers"]["x-eval-time"].encode(),
                captured["content"],
            ]
        ),
        hashlib.sha256,
    ).hexdigest()
    assert captured["headers"]["x-eval-signature"] == expected_sig


def test_diagnosis_skills_capabilities_and_tools():
    topics = {item["topic"] for item in diagnosis_tools.list_diagnosis_skill_topics()}
    assert {
        "trace-and-log-analysis",
        "three-layer-rca-and-case-audit",
        "prompt-and-instruction-tuning",
        "tool-and-execution-hardening",
        "rag-data-and-retrieval-tuning",
        "latency-cost-and-model-routing",
    } <= topics
    assert "Before / After" in diagnosis_tools.read_diagnosis_skill_content(
        "prompt-and-instruction-tuning"
    )
    assert graph_tools("eval_diagnosis") == TOOL_NAMES

    fake_facts = type(
        "Facts",
        (),
        {"principal": type("Principal", (), {"project_id": "proj-1"})()},
    )()
    tools = diagnosis_tools.make_tools(fake_facts)
    names = {t.name for t in tools}
    assert set(TOOL_NAMES) == names

    plan_tool = next(t for t in tools if t.name == "emit_optimization_plan")
    res = plan_tool.invoke(
        {
            "title": "增加主动澄清守卫",
            "root_cause_layer": "reasoning_gap",
            "summary": "缺少参数时未调用 request_information",
            "action_items": [{"area": "prompt", "change": "补充追问规则"}],
        }
    )
    assert res["optimization_plan"]["title"] == "增加主动澄清守卫"
    calc_tool = next(t for t in tools if t.name == "calculate")
    assert calc_tool.invoke({"expression": "round((10 - 4) / 10, 2)"}) == "0.6"
    # Invalid expression must be caught by handle_tool_error instead of crashing the graph.
    err_out = calc_tool.invoke({"expression": "foo + bar"})
    assert "calculate_invalid_expression" in str(err_out)


def test_trace_cleaner_folds_history_redacts_and_detects_loops():
    from types import SimpleNamespace as NS

    shared_msg = {"role": "user", "content": "历史规则" * 20}
    sp1 = NS(
        span_id="sp-1",
        parent_id=None,
        name="ChatOpenAI",
        span_type="CHAT_MODEL",
        status=NS(status_code="OK", description=""),
        start_time_ns=1_000_000_000,
        end_time_ns=2_500_000_000,
        attributes={
            "mlflow.chat.tokenUsage": {"input_tokens": 500, "output_tokens": 80}
        },
        inputs={
            "messages": [
                shared_msg,
                {"role": "assistant", "content": "ok"},
                {"role": "user", "content": "q1"},
            ]
        },
        outputs={"content": "sk-1234567890abcdef"},
        events=[],
    )
    sp2 = NS(
        span_id="sp-2",
        parent_id="sp-1",
        name="read_file",
        span_type="TOOL",
        status=NS(status_code="OK", description=""),
        start_time_ns=2_600_000_000,
        end_time_ns=2_700_000_000,
        attributes={},
        inputs={"path": "/workspace/a.csv"},
        outputs="row1",
        events=[],
    )
    sp3 = NS(
        span_id="sp-3",
        parent_id="sp-1",
        name="read_file",
        span_type="TOOL",
        status=NS(
            status_code="ERROR", description="Authorization: Bearer tok_abcdef123456"
        ),
        start_time_ns=2_800_000_000,
        end_time_ns=2_900_000_000,
        attributes={},
        inputs={"path": "/workspace/a.csv"},
        outputs="err",
        events=[],
    )
    sp4 = NS(
        span_id="sp-4",
        parent_id=None,
        name="ChatOpenAI",
        span_type="CHAT_MODEL",
        status=NS(status_code="OK", description=""),
        start_time_ns=3_000_000_000,
        end_time_ns=4_000_000_000,
        attributes={
            "mlflow.chat.tokenUsage": {"input_tokens": 900, "output_tokens": 100}
        },
        inputs={
            "messages": [
                shared_msg,
                {"role": "assistant", "content": "ok"},
                {"role": "user", "content": "q1"},
                {"role": "user", "content": "q2"},
            ]
        },
        outputs="done",
        events=[],
    )
    sp_noise = NS(
        span_id="sp-n",
        parent_id="sp-1",
        name="ChannelWrite",
        span_type="CHAIN",
        status=NS(status_code="OK", description=""),
        start_time_ns=2_510_000_000,
        end_time_ns=2_510_500_000,
        attributes={},
        inputs={"_runtime_chain_state": {"payload_recorded": False}},
        outputs={},
        events=[],
    )
    trace_info = NS(
        trace_id="tr-1",
        state="OK",
        execution_duration=3000.0,
        tags={},
        trace_metadata={},
    )
    cleaned = clean_mlflow_spans(
        trace_info, [sp1, sp2, sp3, sp4, sp_noise], focus="waterfall"
    )
    assert cleaned["cleaning_stats"]["dropped_noise_count"] == 1
    assert cleaned["cleaning_stats"]["folded_messages_count"] >= 3
    assert cleaned["loop_patterns"][0]["tool"] == "read_file"
    assert cleaned["loop_patterns"][0]["consecutive_count"] == 2
    assert "tok_abcdef123456" not in json.dumps(cleaned)

    detail = clean_mlflow_spans(
        trace_info, [sp1, sp2, sp3, sp4], focus="span_detail", span_id="sp-1"
    )
    assert detail["found"] is True
    assert "sk-1234567890abcdef" not in detail["content"]

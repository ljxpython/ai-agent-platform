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
    assert "read_case_diagnosis_packet" in names
    assert "task" in TOOL_NAMES
    assert set(TOOL_NAMES) - {"task"} == names
    auditor_tools = diagnosis_tools.make_case_auditor_tools(fake_facts)
    assert {t.name for t in auditor_tools} == {
        "read_case_diagnosis_packet",
        "fetch_cleaned_agent_trace",
    }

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
    batch_res = calc_tool.invoke({"expressions": ["round((10 - 4) / 10, 2)", "25 * 2"]})
    assert batch_res["results"] == [
        {"expression": "round((10 - 4) / 10, 2)", "result": "0.6"},
        {"expression": "25 * 2", "result": "50.0"},
    ]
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

    middleware_glue = NS(
        span_id="sp-mw",
        parent_id="sp-root",
        name="ExecutionBudgetMiddleware.before_model",
        span_type="CHAIN",
        status=NS(status_code="OK", description=""),
        start_time_ns=1_000_000_000,
        end_time_ns=1_020_000_000,
        attributes={},
        inputs={},
        outputs={},
        events=[],
    )
    fast_child_chain = NS(
        span_id="sp-fc",
        parent_id="sp-root",
        name="model",
        span_type="CHAIN",
        status=NS(status_code="OK", description=""),
        start_time_ns=1_030_000_000,
        end_time_ns=1_040_000_000,
        attributes={},
        inputs={},
        outputs={},
        events=[],
    )
    cleaned_glue = clean_mlflow_spans(
        trace_info, [sp1, middleware_glue, fast_child_chain], focus="waterfall"
    )
    assert cleaned_glue["cleaning_stats"]["dropped_noise_count"] == 2
    assert [w["span_id"] for w in cleaned_glue["waterfall"]] == ["sp-1"]


def test_diagnosis_prompts_skills_and_probe_delta_channel():
    from langgraph.channels import DeltaChannel

    from runtime_service.services.eval_diagnosis.prompts import (
        DIAGNOSIS_SUMMARY_PROMPT,
        SYSTEM_PROMPT,
    )

    graph = asyncio.run(eval_diagnosis.get_agent({}))
    assert isinstance(graph.channels["messages"], DeltaChannel)
    assert graph.channels["messages"].snapshot_frequency == 50
    assert "简体中文" in SYSTEM_PROMPT
    assert "read_case_diagnosis_packet" in SYSTEM_PROMPT
    assert "case_auditor" in SYSTEM_PROMPT
    assert "error_stage" in SYSTEM_PROMPT
    assert "SESSION INTENT" in DIAGNOSIS_SUMMARY_PROMPT
    assert "{messages}" in DIAGNOSIS_SUMMARY_PROMPT
    skill_text = diagnosis_tools.read_diagnosis_skill_content("trace-and-log-analysis")
    assert "error_stage" in skill_text
    assert "safe_error_summary" in skill_text
    assert "read_case_diagnosis_packet" in skill_text


def test_diagnosis_enables_pro_reasoning_and_industrial_middlewares(monkeypatch):
    from types import SimpleNamespace
    from uuid import uuid4

    from runtime_service.runtime.auth import RuntimeScope
    from runtime_service.runtime.contracts import (
        ModelConnectionBundle,
        ModelResiliencePolicy,
        RuntimePolicy,
        RuntimePrincipal,
    )
    from runtime_service.services.eval_diagnosis import agent as module

    project_id = str(uuid4())
    user_id = str(uuid4())
    facts = SimpleNamespace(
        principal=RuntimePrincipal(
            tenant_id="__default",
            project_id=project_id,
            user_id=user_id,
            role="project_admin",
            permissions=(),
        ),
        policy=RuntimePolicy(
            version="1",
            allowed_model_ids=("deepseek:DeepSeek-V4-Flash",),
            denied_tool_names=(),
            tool_policy_version="1",
        ),
        scope=RuntimeScope(
            tenant_id="__default",
            project_id=project_id,
            assistant_id="eval_diagnosis",
            operation="run-create",
        ),
        context_hash="h",
        request_id="req-1",
        platform_trace_id="trace-1",
        pii_redaction=None,
    )
    bundle = ModelConnectionBundle(
        primary={
            "model_id": "deepseek:DeepSeek-V4-Flash",
            "provider": "deepseek",
            "protocol": "deepseek",
            "model": "deepseek-v4.1-flash",
            "api_key": "k-test",
            "base_url": "https://api.deepseek.com",
            "context_window_tokens": 128000,
        },
        policy=ModelResiliencePolicy(enabled=True, max_attempts=2),
    )

    monkeypatch.setattr(module, "verified_delegation_from_user", lambda _u: facts)
    monkeypatch.setattr(module, "read_run_budget", lambda *_a, **_k: 120.0)
    monkeypatch.setattr(module, "with_langfuse_tracing", lambda ag, *_a, **_k: ag)

    async def fake_fetch(*_a, **_k):
        return bundle

    monkeypatch.setattr(module, "fetch_model_bundle", fake_fetch)

    captured = {}

    def fake_create(model, *, tools, middleware=(), **kwargs):
        captured["model"] = model
        captured["middleware"] = list(middleware)
        captured["state_schema"] = kwargs.get("state_schema")
        return SimpleNamespace(name="eval_diagnosis")

    monkeypatch.setattr(module, "create_agent", fake_create)

    config = {
        "configurable": {
            "graph_id": "eval_diagnosis",
            "thread_id": str(uuid4()),
            "langgraph_auth_user": {"token": "ok"},
        },
        "metadata": {"run_id": str(uuid4())},
    }
    asyncio.run(module.get_agent(config))

    assert captured["model"].extra_body["thinking"] == {"type": "disabled"}
    assert "reasoning_effort" not in captured["model"].extra_body
    assert captured["state_schema"] is module.EvalDiagnosisState
    names = [type(m).__name__ for m in captured["middleware"]]
    assert "InMemorySummarizationMiddleware" in names
    assert "DiagnosisWorkingMemoryMiddleware" in names
    assert "ToolOutputPruningMiddleware" in names
    assert "RuntimeModelRetryMiddleware" in names
    assert "DelegationConcurrencyMiddleware" in names
    assert "SubAgentMiddleware" in names
    resilience = next(
        m
        for m in captured["middleware"]
        if type(m).__name__ == "ModelResilienceMiddleware"
    )
    assert resilience.context_recovery is True
    pruning = next(
        m
        for m in captured["middleware"]
        if type(m).__name__ == "ToolOutputPruningMiddleware"
    )
    assert pruning.trigger_tokens is not None and pruning.trigger_tokens > 0
    exec_budget = next(
        m
        for m in captured["middleware"]
        if type(m).__name__ == "ExecutionBudgetMiddleware"
    )
    assert exec_budget.run_limit == 14
    assert exec_budget.warning_calls == 3
    task_limit = next(
        m
        for m in captured["middleware"]
        if type(m).__name__ == "ToolCallLimitMiddleware"
    )
    assert task_limit.tool_name == "task"
    assert task_limit.run_limit == 8
    tool_budget = next(
        m
        for m in captured["middleware"]
        if type(m).__name__ == "SoftToolCallBudgetMiddleware"
    )
    assert tool_budget.run_limit == 32
    assert tool_budget.warning_calls == 5


def test_diagnosis_working_memory_and_context_overflow_recovery():
    from uuid import uuid4

    from langchain.agents import create_agent
    from langchain_core.exceptions import ContextOverflowError
    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
    from langgraph.checkpoint.memory import InMemorySaver
    from support import BindableFakeMessagesChatModel

    from runtime_service.middlewares import build_in_memory_summarization
    from runtime_service.services.eval_diagnosis.prompts import DIAGNOSIS_SUMMARY_PROMPT
    from runtime_service.services.eval_diagnosis.working_memory import (
        DiagnosisWorkingMemoryMiddleware,
        EvalDiagnosisState,
    )

    calls = {"count": 0}
    run_id = str(uuid4())

    class OverflowThenRecoverModel(BindableFakeMessagesChatModel):
        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            calls["count"] += 1
            joined = "\n".join(str(getattr(m, "content", "")) for m in messages)
            if "待压缩对话历史" in joined:
                return super()._generate(
                    messages, stop=stop, run_manager=run_manager, **kwargs
                )
            if calls["count"] == 1:
                raise ContextOverflowError("maximum context length exceeded")
            return super()._generate(
                messages, stop=stop, run_manager=run_manager, **kwargs
            )

    model = OverflowThenRecoverModel(
        responses=[
            AIMessage(
                content=f"## SESSION INTENT\n诊断 run_id={run_id} case_key=refund_02"
            ),
            AIMessage(content="已压缩历史并完成 infra_error 归因。"),
        ]
    )
    model.profile = {"max_input_tokens": 8000, "max_output_tokens": 1000}

    agent = create_agent(
        model,
        tools=[],
        middleware=[
            build_in_memory_summarization(
                model, summary_prompt=DIAGNOSIS_SUMMARY_PROMPT
            ),
            DiagnosisWorkingMemoryMiddleware(),
        ],
        state_schema=EvalDiagnosisState,
        checkpointer=InMemorySaver(),
    )
    big_history = [
        HumanMessage(
            content=f"最初排查目标：为什么 run_id={run_id} 中 case_key=refund_02 失败？"
        ),
        ToolMessage(
            name="fetch_cleaned_agent_trace",
            tool_call_id="tr-1",
            content=json.dumps(
                {
                    "run_id": run_id,
                    "case_key": "refund_02",
                    "runtime_diagnostics": {
                        "model_errors": [
                            {
                                "error_stage": "model_call",
                                "safe_error_summary": "APIError: Upstream request failed",
                            }
                        ]
                    },
                    "padding": "T" * 2500,
                }
            ),
        ),
        HumanMessage(content="继续追问：是否属于 infra_error？"),
        ToolMessage(
            name="fetch_agent_runtime_logs",
            tool_call_id="log-1",
            content=json.dumps({"run_id": run_id, "logs": ["L" * 2500]}),
        ),
        HumanMessage(content="给出优化建议并讨论权衡"),
    ]
    config = {"configurable": {"thread_id": str(uuid4())}}
    result = agent.invoke({"messages": big_history}, config)
    assert calls["count"] >= 2
    assert "infra_error" in result["messages"][-1].content
    persisted = agent.get_state(config).values["diagnosis_working_memory"]
    assert run_id in persisted["original_goal"]
    assert run_id in persisted["pinned_entities"]["run_id"]
    assert "refund_02" in persisted["pinned_entities"]["case_key"]
    assert "infra_error" in persisted["pinned_entities"]["root_cause_layer"]


def test_summarize_group_runs_tool_and_scope_prompt(monkeypatch):
    from types import SimpleNamespace

    from runtime_service.services.eval_diagnosis.capabilities import TOOL_NAMES
    from runtime_service.services.eval_diagnosis.prompts import SYSTEM_PROMPT
    from runtime_service.services.eval_diagnosis.tools import make_tools

    assert "summarize_group_runs" in TOOL_NAMES
    assert "单题聚焦模式" in SYSTEM_PROMPT
    assert "整组模式" in SYSTEM_PROMPT

    captured: list[tuple[str, str, dict]] = []

    def fake_post(action: str, path: str, payload: dict):
        captured.append((action, path, payload))
        return {"total_runs": len(payload["run_ids"]), "runs": []}

    monkeypatch.setattr(
        "runtime_service.services.eval_diagnosis.tools.safe_eval_internal_post",
        fake_post,
    )
    facts = SimpleNamespace(principal=SimpleNamespace(project_id="proj-1"))
    tools = {t.name: t for t in make_tools(facts)}
    assert "summarize_group_runs" in tools

    res = tools["summarize_group_runs"].invoke({"run_ids": "run-a, run-b"})
    assert res["total_runs"] == 2
    assert captured[0] == (
        "diagnosis-group-summary",
        "/api/evaluation/internal/diagnosis-group-summary",
        {"project_id": "proj-1", "run_ids": ["run-a", "run-b"]},
    )

    rejected = tools["emit_optimization_plan"].invoke(
        {
            "title": "占位",
            "root_cause_layer": "eval_artifact_issue",
            "summary": "占位",
            "action_items": [{"area": "eval", "change": "test"}],
        }
    )
    assert "error" in rejected
    accepted = tools["emit_optimization_plan"].invoke(
        {
            "title": "调整 df-resil-01 断言",
            "root_cause_layer": "eval_artifact_issue",
            "summary": "改用否定语境识别",
            "action_items": [{"area": "eval", "change": "更新词表"}],
        }
    )
    assert accepted["optimization_plan"]["title"] == "调整 df-resil-01 断言"


def test_delegation_concurrency_middleware_throttles_parallel_tasks():
    from types import SimpleNamespace

    from runtime_service.middlewares import DelegationConcurrencyMiddleware

    mw = DelegationConcurrencyMiddleware(max_concurrent=3)
    in_flight = 0
    peak_in_flight = 0

    async def _run():
        async def _fake_handler(_req):
            nonlocal in_flight, peak_in_flight
            in_flight += 1
            peak_in_flight = max(peak_in_flight, in_flight)
            await asyncio.sleep(0.02)
            in_flight -= 1
            return "ok"

        tasks = [
            mw.awrap_tool_call(
                SimpleNamespace(tool_call={"name": "task", "args": {"i": idx}}),
                _fake_handler,
            )
            for idx in range(5)
        ]
        results = await asyncio.gather(*tasks)
        assert results == ["ok"] * 5
        assert peak_in_flight == 3

    asyncio.run(_run())


def test_case_auditor_subagent_budget_and_structured_report(monkeypatch):
    from types import SimpleNamespace

    from langchain_core.messages import AIMessage, HumanMessage
    from support import BindableFakeMessagesChatModel

    from runtime_service.services.eval_diagnosis.schemas import parse_case_audit_report
    from runtime_service.services.eval_diagnosis.subagents import (
        build_case_auditor_subagent,
    )

    def fake_post(action: str, path: str, payload: dict):
        assert action == "diagnosis-case-packet"
        assert path == "/api/evaluation/internal/diagnosis-case-packet"
        return {
            "eval_rubric": {
                "case_key": payload["case_key"],
                "metrics": [
                    {
                        "name": "TaskCompletion",
                        "passed": False,
                        "score": 0.0,
                        "reason": "请求 429 中断",
                    }
                ],
            },
            "agent_execution_transcript": {"conversation_turns": [], "tool_events": []},
            "infra_and_error_signals": {
                "has_infra_anomaly": True,
                "model_errors": [{"status_code": 429, "message": "Too Many Requests"}],
                "high_risk_logs": [{"level": "ERROR", "message": "HTTP 429"}],
            },
            "compact_metrics_summary": {"total_duration_ms": 1500},
            "packet_meta": {"truncated": False},
        }

    monkeypatch.setattr(
        "runtime_service.services.eval_diagnosis.tools.safe_eval_internal_post",
        fake_post,
    )
    facts = SimpleNamespace(principal=SimpleNamespace(project_id="proj-1"))

    report_json = json.dumps(
        {
            "case_key": "df-resil-03",
            "root_cause_layer": "infra_error",
            "judge_validity": "accurate",
            "broken_turn": "第 1 轮模型请求遭遇 HTTP 429 限流中断",
            "evidence_quotes": [
                "裁判 reason: 请求 429 中断",
                "model_errors: HTTP 429 Too Many Requests",
            ],
            "minimal_fix_target": "为上游网关增加退避重试与并发限流保护",
        },
        ensure_ascii=False,
    )
    sub_model = BindableFakeMessagesChatModel(
        responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "read_case_diagnosis_packet",
                        "args": {"run_id": "run-1", "case_key": "df-resil-03"},
                        "id": "call-pkt-1",
                    }
                ],
            ),
            AIMessage(content=f"```json\n{report_json}\n```"),
        ]
    )
    spec = build_case_auditor_subagent(model=sub_model, facts=facts)
    out = spec["runnable"].invoke(
        {"messages": [HumanMessage(content="核查 run_id=run-1, case_key=df-resil-03")]}
    )
    parsed = parse_case_audit_report(out["messages"][-1].content)
    assert parsed["case_key"] == "df-resil-03"
    assert parsed["root_cause_layer"] == "infra_error"
    assert parsed["judge_validity"] == "accurate"


def test_eval_diagnosis_adaptive_routing_direct_vs_parallel_map_reduce(monkeypatch):
    from types import SimpleNamespace

    from deepagents.backends.state import StateBackend
    from deepagents.middleware.subagents import SubAgentMiddleware
    from langchain.agents import create_agent
    from langchain.agents.middleware.tool_call_limit import ToolCallLimitMiddleware
    from langchain_core.messages import AIMessage, HumanMessage
    from support import BindableFakeMessagesChatModel

    from runtime_service.middlewares import DelegationConcurrencyMiddleware
    from runtime_service.services.eval_diagnosis.prompts import SYSTEM_PROMPT
    from runtime_service.services.eval_diagnosis.subagents import (
        build_case_auditor_subagent,
    )
    from runtime_service.services.eval_diagnosis.tools import make_tools

    assert "N <= 2" in SYSTEM_PROMPT
    assert "3 <= N <= 6" in SYSTEM_PROMPT
    assert "N > 6" in SYSTEM_PROMPT
    assert "case_auditor" in SYSTEM_PROMPT

    dispatched_cases: list[str] = []

    def fake_post(action: str, path: str, payload: dict):
        if action == "diagnosis-cluster":
            n = 1 if payload["run_id"] == "run-small" else 5
            return {
                "run_id": payload["run_id"],
                "total_case_attempts": n,
                "failing_cases": [
                    {
                        "case_key": f"case-{i + 1}",
                        "status": "failed",
                        "estimated_packet_chars": 2400,
                    }
                    for i in range(n)
                ],
            }
        if action == "diagnosis-case-packet":
            dispatched_cases.append(payload["case_key"])
            return {
                "eval_rubric": {"case_key": payload["case_key"], "metrics": []},
                "agent_execution_transcript": {
                    "conversation_turns": [],
                    "tool_events": [],
                },
                "infra_and_error_signals": {"has_infra_anomaly": False},
                "compact_metrics_summary": {},
                "packet_meta": {"truncated": False},
            }
        raise AssertionError(f"unexpected call: {action}")

    monkeypatch.setattr(
        "runtime_service.services.eval_diagnosis.tools.safe_eval_internal_post",
        fake_post,
    )
    facts = SimpleNamespace(principal=SimpleNamespace(project_id="proj-1"))

    # Case A: 1 failing case -> direct read_case_diagnosis_packet, 0 task calls
    small_model = BindableFakeMessagesChatModel(
        responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "analyze_run_failures",
                        "args": {"run_id": "run-small"},
                        "id": "c-cluster-1",
                    }
                ],
            ),
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "read_case_diagnosis_packet",
                        "args": {"run_id": "run-small", "case_key": "case-1"},
                        "id": "c-pkt-1",
                    }
                ],
            ),
            AIMessage(content="单题直通诊断完成：case-1 原因已定位。"),
        ]
    )
    # Build lightweight subagent runnable using shared fake responses for Case B later
    dummy_sub = build_case_auditor_subagent(
        model=BindableFakeMessagesChatModel(responses=[AIMessage(content="{}")]),
        facts=facts,
    )
    small_lead = create_agent(
        model=small_model,
        tools=make_tools(facts),
        middleware=[
            ToolCallLimitMiddleware(
                tool_name="task", run_limit=8, exit_behavior="continue"
            ),
            DelegationConcurrencyMiddleware(max_concurrent=3),
            SubAgentMiddleware(
                backend=StateBackend(), subagents=[dummy_sub], system_prompt=None
            ),
        ],
    )
    small_out = asyncio.run(
        small_lead.ainvoke({"messages": [HumanMessage(content="分析 run-small")]})
    )
    assert "单题直通诊断完成" in small_out["messages"][-1].content
    assert dispatched_cases == ["case-1"]

    # Case B: 5 failing cases -> parallel 5 task dispatches, all bounded by max_concurrent=3
    dispatched_cases.clear()
    concurrent_now = 0
    concurrent_peak = 0

    class AsyncTrackingSubModel(BindableFakeMessagesChatModel):
        async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
            nonlocal concurrent_now, concurrent_peak
            concurrent_now += 1
            concurrent_peak = max(concurrent_peak, concurrent_now)
            await asyncio.sleep(0.02)
            try:
                return super()._generate(
                    messages, stop=stop, run_manager=run_manager, **kwargs
                )
            finally:
                concurrent_now -= 1

    # Subagent gets 1 packet request + 1 structured JSON output for each of 5 parallel calls
    sub_responses = []
    for i in range(5):
        ck = f"case-{i + 1}"
        sub_responses.append(
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "read_case_diagnosis_packet",
                        "args": {"run_id": "run-5", "case_key": ck},
                        "id": f"sub-pkt-{i}",
                    }
                ],
            )
        )
        sub_responses.append(
            AIMessage(
                content=json.dumps(
                    {
                        "case_key": ck,
                        "root_cause_layer": "reasoning_gap",
                        "judge_validity": "accurate",
                        "broken_turn": "第 1 轮",
                        "evidence_quotes": ["q1"],
                        "minimal_fix_target": "Prompt 补充约束",
                    },
                    ensure_ascii=False,
                )
            )
        )

    sub_spec = build_case_auditor_subagent(
        model=AsyncTrackingSubModel(responses=sub_responses), facts=facts
    )
    big_lead_model = BindableFakeMessagesChatModel(
        responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "analyze_run_failures",
                        "args": {"run_id": "run-5"},
                        "id": "b-cluster-1",
                    }
                ],
            ),
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "task",
                        "args": {
                            "subagent_type": "case_auditor",
                            "description": f"run_id=run-5 case_key=case-{i + 1}",
                        },
                        "id": f"b-task-{i}",
                    }
                    for i in range(5)
                ],
            ),
            AIMessage(content="5 题全覆盖并行剖析 + Reduce 汇总完成。"),
        ]
    )
    big_lead = create_agent(
        model=big_lead_model,
        tools=make_tools(facts),
        middleware=[
            ToolCallLimitMiddleware(
                tool_name="task", run_limit=8, exit_behavior="continue"
            ),
            DelegationConcurrencyMiddleware(max_concurrent=3),
            SubAgentMiddleware(
                backend=StateBackend(), subagents=[sub_spec], system_prompt=None
            ),
        ],
    )
    big_out = asyncio.run(
        big_lead.ainvoke({"messages": [HumanMessage(content="分析 run-5")]})
    )
    assert "5 题全覆盖并行剖析" in big_out["messages"][-1].content
    assert len(dispatched_cases) == 5
    assert sorted(dispatched_cases) == [
        "case-1",
        "case-2",
        "case-3",
        "case-4",
        "case-5",
    ]
    assert 1 <= concurrent_peak <= 3


def test_case_auditor_subagent_auto_repairs_invalid_json_output(monkeypatch):
    from types import SimpleNamespace

    from langchain_core.messages import AIMessage, HumanMessage
    from support import BindableFakeMessagesChatModel

    from runtime_service.services.eval_diagnosis.schemas import parse_case_audit_report
    from runtime_service.services.eval_diagnosis.subagents import (
        build_case_auditor_subagent,
    )

    monkeypatch.setattr(
        "runtime_service.services.eval_diagnosis.tools.safe_eval_internal_post",
        lambda action, path, payload: {
            "eval_rubric": {"case_key": payload["case_key"], "metrics": []},
            "agent_execution_transcript": {"conversation_turns": [], "tool_events": []},
            "infra_and_error_signals": {"has_infra_anomaly": False},
            "compact_metrics_summary": {},
            "packet_meta": {"truncated": False},
        },
    )
    facts = SimpleNamespace(principal=SimpleNamespace(project_id="proj-1"))
    valid_json = json.dumps(
        {
            "case_key": "df-repair-01",
            "root_cause_layer": "reasoning_gap",
            "judge_validity": "accurate",
            "broken_turn": "第 2 轮漏调工具",
            "evidence_quotes": ["裁判 reason: 未调用预期检索工具"],
            "minimal_fix_target": "在 System Prompt 明确检索前置要求",
        },
        ensure_ascii=False,
    )
    sub_model = BindableFakeMessagesChatModel(
        responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "read_case_diagnosis_packet",
                        "args": {"run_id": "run-r1", "case_key": "df-repair-01"},
                        "id": "call-r1",
                    }
                ],
            ),
            # First final attempt is prose instead of JSON; guard must repair in 1 retry.
            AIMessage(content="结论：我觉得这是 reasoning_gap。"),
            AIMessage(content=valid_json),
        ]
    )
    spec = build_case_auditor_subagent(model=sub_model, facts=facts)
    out = spec["runnable"].invoke(
        {
            "messages": [
                HumanMessage(content="核查 run_id=run-r1, case_key=df-repair-01")
            ]
        }
    )
    parsed = parse_case_audit_report(out["messages"][-1].content)
    assert parsed["case_key"] == "df-repair-01"
    assert parsed["root_cause_layer"] == "reasoning_gap"

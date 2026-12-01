import asyncio
from uuid import uuid4

import pytest
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.tools import ToolException, tool
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from support import BindableFakeMessagesChatModel

from runtime_service.runtime.capabilities import graph_capabilities, graph_tools
from runtime_service.services.platform_assistant.agent import get_agent
from runtime_service.services.platform_assistant.approval import create_platform_agent
from runtime_service.services.platform_assistant.tools import (
    PlatformSQLDatabase,
    make_tools,
    validate_public_query,
)


def test_probe_has_real_tools_without_database_or_model_network(monkeypatch):
    monkeypatch.delenv("PLATFORM_RUNTIME_MODEL_CONFIG_URL", raising=False)
    agent = asyncio.run(get_agent({"configurable": {"graph_id": "platform_assistant"}}))
    assert agent.name == "platform_assistant"
    from langgraph.channels import DeltaChannel

    assert isinstance(agent.channels["messages"], DeltaChannel)
    assert agent.channels["messages"].snapshot_frequency == 50
    assert set(graph_tools("platform_assistant")) == {t.name for t in make_tools(None)}
    caps = graph_capabilities("platform_assistant")
    assert not any(
        caps[key] for key in ("workspace", "files", "terminal", "memory", "plan_mode")
    )


def test_sql_toolkit_adapter_keeps_execution_at_platform():
    calls = []

    def read(operation, **kwargs):
        calls.append((operation, kwargs))
        return {"evidence_id": "e1", "data": {"tables": ["runs"]}}

    db = PlatformSQLDatabase(read, "business")
    assert db.get_usable_table_names() == ["runs"]
    assert "e1" in db.run_no_throw("select count(*) from runs")
    assert calls[-1] == (
        "sql_query",
        {"database_id": "business", "query": "select count(*) from runs"},
    )
    db.get_table_info_no_throw(["runs"])
    assert calls[-1] == (
        "sql_schema",
        {"database_id": "business", "table_names": ["runs"], "table_offset": 0},
    )


@pytest.mark.parametrize(
    "decision,executions", [("approve", 1), ("reject", 0), ("edit", 0)]
)
def test_native_write_approval_waits_and_resumes_original_action(decision, executions):
    written = []

    @tool
    def test_write(value: str) -> str:
        """Test-only business mutation, never registered in production."""
        written.append(value)
        return "saved"

    model = BindableFakeMessagesChatModel(
        responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "test_write",
                        "args": {"value": "approved-value"},
                        "id": "write-1",
                        "type": "tool_call",
                    }
                ],
            ),
            AIMessage(content="完成"),
        ]
    )
    # Unit tests use memory only; deployed graph delegates persistence to GraphHarbor.
    agent = create_platform_agent(
        model,
        tools=[],
        business_write_tools=[test_write],
        checkpointer=InMemorySaver(),
    )
    config = {"configurable": {"thread_id": str(uuid4())}}
    result = agent.invoke(
        {"messages": [HumanMessage(content="执行测试")]},
        config,
        context={"access_policy": "full_access"},
    )
    assert not written
    interrupt = result["__interrupt__"][0]
    assert interrupt.value["review_configs"][0]["allowed_decisions"] == [
        "approve",
        "reject",
    ]
    assert interrupt.value["action_requests"][0]["args"] == {"value": "approved-value"}
    response = {
        "type": decision,
        **({"message": "用户选择不执行"} if decision == "reject" else {}),
    }
    if decision == "edit":
        response["edited_action"] = {
            "name": "test_write",
            "args": {"value": "tampered"},
        }
        with pytest.raises(ValueError):
            agent.invoke(
                Command(resume={interrupt.id: {"decisions": [response]}}), config
            )
        assert not written
        return
    if decision == "approve":
        response["args"] = {"value": "tampered"}
    agent.invoke(Command(resume={interrupt.id: {"decisions": [response]}}), config)
    assert len(written) == executions
    if written:
        assert written == ["approved-value"]
    assert not agent.get_state(config).interrupts


def test_public_search_cannot_invent_keywords_from_private_tool_results():
    validate_public_query("Python 文档", [HumanMessage(content="搜索 Python 文档")])
    for query in (
        "private-data",
        "api_key=secret",
        "123456789",
        "https://internal.example",
    ):
        with pytest.raises(ToolException):
            validate_public_query(
                query,
                [HumanMessage(content="搜索 Python 文档"), AIMessage(content=query)],
            )


@pytest.mark.parametrize("asynchronous", [False, True])
def test_authorization_refreshes_catalog_without_mutating_request(
    monkeypatch, asynchronous
):
    from langchain.agents.middleware import ModelRequest
    from langchain_core.messages import SystemMessage

    from runtime_service.services.platform_assistant import agent as module

    versions = iter(["旧目录", "新目录"])
    statuses = iter(["not_checked", "denied"])
    calls = []

    def read(*args, **kwargs):
        calls.append(args[1])
        return {
            "data": {
                "authorized": True,
                "document_status": "available",
                "document_catalog": [{"document_id": "chat", "title": next(versions)}],
                "capabilities": {
                    "logs": {"availability": next(statuses)},
                    "shell": False,
                },
            }
        }

    monkeypatch.setattr(module, "platform_read", read)
    middleware = module.CurrentAuthorization(None)
    user_msg = HumanMessage(content="怎么查看日志？")
    request = ModelRequest(
        model=BindableFakeMessagesChatModel(responses=[AIMessage(content="ok")]),
        messages=[user_msg],
        system_message=SystemMessage(content="原规则"),
    )
    seen = []

    def handler(req):
        assert req.system_message.text == "原规则"
        assert req.messages[-1] is user_msg
        assert req.messages[-2].name == "platform_authorization"
        seen.append(req.messages[-2].text)
        return "ok"

    async def ahandler(req):
        return handler(req)

    for _ in range(2):
        if asynchronous:
            assert asyncio.run(middleware.awrap_model_call(request, ahandler)) == "ok"
        else:
            assert middleware.wrap_model_call(request, handler) == "ok"
    assert "旧目录" in seen[0] and "新目录" in seen[1] and "旧目录" not in seen[1]
    assert "not_checked" in seen[0] and "denied" in seen[1]
    assert '"availability": "not_checked"' not in seen[1]
    assert request.system_message.text == "原规则"
    assert len(request.messages) == 1
    assert calls == ["authorize", "authorize"]

    def denied(*args, **kwargs):
        raise ToolException("assistant_project_denied")

    monkeypatch.setattr(module, "platform_read", denied)
    with pytest.raises(ToolException):
        if asynchronous:
            asyncio.run(middleware.awrap_model_call(request, ahandler))
        else:
            middleware.wrap_model_call(request, handler)
    assert len(seen) == 2


def test_document_and_run_log_tools_forward_selected_ids_and_window(monkeypatch):
    import json
    from types import SimpleNamespace

    from runtime_service.services.platform_assistant import tools as module

    calls = []

    def read(facts, operation, **kwargs):
        calls.append((operation, kwargs))
        return {"data": {"ok": True}}

    monkeypatch.setattr(module, "platform_read", read)
    tools = {t.name: t for t in module.make_tools(None)}
    runtime = SimpleNamespace(tool_call_id="test")
    assert json.loads(tools["search_documents"].func(runtime, document_id="chat"))[
        "data"
    ]["ok"]
    assert calls[-1][1]["document_id"] == "chat"
    tools["read_run_logs"].func(
        str(uuid4()),
        str(uuid4()),
        runtime,
        start="2026-01-01T00:00:00Z",
        end="2026-01-01T01:00:00Z",
    )
    assert calls[-1][1]["log_start"] == "2026-01-01T00:00:00Z"


@pytest.mark.parametrize("tool_name", ["read_run_diagnostics", "read_run_logs"])
def test_run_tools_reject_invalid_uuid_with_tool_exception_and_no_crash(
    monkeypatch, tool_name
):
    from types import SimpleNamespace

    from runtime_service.services.platform_assistant import tools as module

    monkeypatch.setattr(module, "platform_read", lambda *a, **k: {"data": {}})
    tools = {t.name: t for t in module.make_tools(None)}
    runtime = SimpleNamespace(tool_call_id="test-invalid-uuid")
    with pytest.raises(ToolException, match="assistant_invalid_"):
        tools[tool_name].func("70f0ab34", str(uuid4()), runtime)
    with pytest.raises(ToolException, match="assistant_invalid_run_id"):
        tools[tool_name].func(str(uuid4()), "bad-run-id", runtime)


def test_agent_graph_handles_invalid_uuid_tool_call_without_crashing():
    model = BindableFakeMessagesChatModel(
        responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "read_run_diagnostics",
                        "args": {"thread_id": "70f0ab34", "run_id": "70f0ab34"},
                        "id": "diag-invalid-1",
                        "type": "tool_call",
                    }
                ],
            ),
            AIMessage(content="需要完整的 36 位 UUID。"),
        ]
    )
    agent = create_platform_agent(
        model,
        tools=make_tools(None),
        checkpointer=InMemorySaver(),
    )
    result = agent.invoke(
        {"messages": [HumanMessage(content="帮我查下 70f0ab34")]},
        {"configurable": {"thread_id": str(uuid4())}},
    )
    tool_msgs = [m for m in result["messages"] if m.type == "tool"]
    assert len(tool_msgs) == 1
    assert "assistant_invalid_thread_id" in tool_msgs[0].content
    assert result["messages"][-1].content == "需要完整的 36 位 UUID。"


def test_thread_lookup_tools_accept_uuid_and_prefix_and_reject_invalid(monkeypatch):
    import json
    from types import SimpleNamespace

    from runtime_service.services.platform_assistant import tools as module

    calls = []

    def read(facts, operation, **kwargs):
        calls.append((operation, kwargs))
        return {"data": {"match_status": "matched", "runs": []}}

    monkeypatch.setattr(module, "platform_read", read)
    tools = {t.name: t for t in module.make_tools(None)}
    runtime = SimpleNamespace(tool_call_id="test-lookup")

    full_tid = str(uuid4())
    for tool_name, expected_op in (
        ("list_thread_runs", "thread_runs"),
        ("read_thread_activity", "thread_activity"),
    ):
        res_full = json.loads(tools[tool_name].func(full_tid, runtime))
        assert res_full["data"]["match_status"] == "matched"
        assert calls[-1] == (
            expected_op,
            {"tool_call_id": "test-lookup", "target_thread_id": full_tid},
        )

        tools[tool_name].func(" 70F0AB34 ", runtime)
        assert calls[-1] == (
            expected_op,
            {"tool_call_id": "test-lookup", "query": "70f0ab34"},
        )

        for bad in ("abc", "70f0ab34;drop", ""):
            with pytest.raises(ToolException, match="assistant_invalid_thread_id"):
                tools[tool_name].func(bad, runtime)


def test_agent_graph_handles_thread_lookup_tool_calls(monkeypatch):
    from runtime_service.services.platform_assistant import tools as module

    monkeypatch.setattr(
        module,
        "platform_read",
        lambda *a, **k: {
            "evidence_id": str(uuid4()),
            "data": {
                "match_status": "matched",
                "thread_id": "70f0ab34-bd4e-439b-b8ce-20a3957557f9",
                "runs": [],
            },
        },
    )
    model = BindableFakeMessagesChatModel(
        responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "list_thread_runs",
                        "args": {"thread_id": "70f0ab34"},
                        "id": "lookup-1",
                        "type": "tool_call",
                    }
                ],
            ),
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "read_thread_activity",
                        "args": {"thread_id": "bad"},
                        "id": "lookup-2",
                        "type": "tool_call",
                    }
                ],
            ),
            AIMessage(content="已完成查询。"),
        ]
    )
    agent = create_platform_agent(
        model,
        tools=make_tools(None),
        checkpointer=InMemorySaver(),
    )
    result = agent.invoke(
        {"messages": [HumanMessage(content="帮我查下 70f0ab34")]},
        {"configurable": {"thread_id": str(uuid4())}},
    )
    tool_msgs = [m for m in result["messages"] if m.type == "tool"]
    assert len(tool_msgs) == 2
    assert "70f0ab34-bd4e-439b-b8ce-20a3957557f9" in tool_msgs[0].content
    assert "assistant_invalid_thread_id" in tool_msgs[1].content
    assert result["messages"][-1].content == "已完成查询。"


def test_prompts_enforce_simplified_chinese_and_summary_anchors():
    from runtime_service.services.platform_assistant.prompts import (
        ASSISTANT_SUMMARY_PROMPT,
        SYSTEM_PROMPT,
    )

    assert "简体中文" in SYSTEM_PROMPT
    assert "严禁输出大段英文推理" in SYSTEM_PROMPT
    assert "error_stage" in SYSTEM_PROMPT
    assert "safe_error_summary" in SYSTEM_PROMPT
    assert "SESSION INTENT" in ASSISTANT_SUMMARY_PROMPT
    assert "{messages}" in ASSISTANT_SUMMARY_PROMPT


def test_working_memory_retains_original_goal_and_verified_facts_across_turns():
    import json

    from langchain_core.messages import SystemMessage, ToolMessage

    from runtime_service.services.platform_assistant.working_memory import (
        WorkingMemoryMiddleware,
    )

    middleware = WorkingMemoryMiddleware()
    thread_id = "ddfb477e-e50d-4b87-9a3d-75e540965966"
    run_id = "c6ea365d-fc35-4ca2-a9f3-fe975199f4bf"
    ev_id = str(uuid4())

    first_state = {
        "messages": [
            HumanMessage(
                content=f"为什么这次运行失败了？thread_id: {thread_id} run_id: {run_id}"
            ),
            ToolMessage(
                name="read_run_diagnostics",
                tool_call_id="diag-1",
                content=json.dumps(
                    {
                        "evidence_id": ev_id,
                        "scope": {"target_project_id": str(uuid4())},
                        "data": {
                            "run_status": "error",
                            "model_errors": [
                                {
                                    "code": "model_call_failed",
                                    "error_type": "APIError",
                                    "error_stage": "stream_body",
                                    "safe_error_summary": "Upstream request failed",
                                }
                            ],
                        },
                    }
                ),
            ),
        ]
    }
    first_update = middleware.before_agent(first_state, None)
    memory = first_update["assistant_working_memory"]
    assert "为什么这次运行失败了" in memory["original_goal"]
    assert thread_id in memory["pinned_entities"]["thread_id"]
    assert run_id in memory["pinned_entities"]["run_id"]
    assert any(
        ev_id in fact and "stream_body" in fact for fact in memory["verified_facts"]
    )

    # Simulate later compressed turn where earlier messages were replaced by a summary.
    from langchain.agents.middleware import ModelRequest

    latest_user = HumanMessage(content="那第 20 轮总结一下现在结论是什么？")
    later_req = ModelRequest(
        model=BindableFakeMessagesChatModel(responses=[AIMessage(content="ok")]),
        messages=[latest_user],
        system_message=SystemMessage(content="系统规则"),
        state={"assistant_working_memory": memory},
    )
    injected_prompts = []
    middleware.wrap_model_call(
        later_req,
        lambda req: (
            assert_eq(req.system_message.text, "系统规则")
            or assert_eq(req.messages[-1], latest_user)
            or injected_prompts.append(req.messages[-2].text)
            or "ok"
        ),
    )
    assert "为什么这次运行失败了" in injected_prompts[0]
    assert run_id in injected_prompts[0]
    assert "Upstream request failed" in injected_prompts[0]


def assert_eq(actual, expected):
    assert actual == expected
    return False


def test_working_memory_preserves_kv_cache_prefix_across_turn_and_tool_loop():
    import json

    from langchain.agents.middleware import ModelRequest
    from langchain_core.messages import SystemMessage, ToolMessage

    from runtime_service.services.platform_assistant.working_memory import (
        WorkingMemoryMiddleware,
    )

    middleware = WorkingMemoryMiddleware()
    model = BindableFakeMessagesChatModel(responses=[AIMessage(content="ok")])
    sys_msg = SystemMessage(content="静态系统提示词")

    # Turn 1 cold start: single user turn should not prepend redundant anchor.
    h1 = HumanMessage(content="帮我排查一下平台报错", id="h1")
    turn1_state = {"messages": [h1]}
    m1 = middleware.before_agent(turn1_state, None)["assistant_working_memory"]
    assert m1["_turn_anchor"] == ""
    req1 = ModelRequest(
        model=model,
        messages=[h1],
        system_message=sys_msg,
        state={"assistant_working_memory": m1},
    )
    middleware.wrap_model_call(
        req1,
        lambda req: (
            assert_eq(req.system_message, sys_msg) or assert_eq(len(req.messages), 1)
        ),
    )

    # Tool loop within Turn 1: after_model records verified_facts to state,
    # while keeping outbound messages prefix unchanged during the same turn.
    t1 = ToolMessage(
        name="read_run_diagnostics",
        tool_call_id="c1",
        content=json.dumps(
            {"evidence_id": str(uuid4()), "data": {"run_status": "error"}}
        ),
    )
    m1_after = middleware.after_model(
        {"messages": [h1, AIMessage(content=""), t1], "assistant_working_memory": m1},
        None,
    )["assistant_working_memory"]
    assert any("run_status=error" in fact for fact in m1_after["verified_facts"])
    assert m1_after["_turn_anchor"] == ""

    # Turn 2: prior context exists -> anchor injected before h2, frozen across Turn 2 tool loop.
    h2 = HumanMessage(content="再查日志细节", id="h2")
    turn2_state = {
        "messages": [h1, AIMessage(content="初步结论"), h2],
        "assistant_working_memory": m1_after,
    }
    m2 = middleware.before_agent(turn2_state, None)["assistant_working_memory"]
    assert "帮我排查一下平台报错" in m2["_turn_anchor"]
    assert "run_status=error" in m2["_turn_anchor"]

    t2 = ToolMessage(
        name="read_run_logs",
        tool_call_id="c2",
        content=json.dumps(
            {
                "evidence_id": str(uuid4()),
                "data": {"availability": "unavailable", "unavailable_reason": "empty"},
            }
        ),
    )
    m2_after = middleware.after_model(
        {
            "messages": [
                h1,
                AIMessage(content="初步结论"),
                h2,
                AIMessage(content=""),
                t2,
            ],
            "assistant_working_memory": m2,
        },
        None,
    )["assistant_working_memory"]
    # Checkpoint state persists the new gap, while _turn_anchor remains frozen for intra-turn cache.
    assert any("empty" in g for g in m2_after["open_gaps"])
    assert m2_after["_turn_anchor"] == m2["_turn_anchor"]

    seen_anchors = []
    req2 = ModelRequest(
        model=model,
        messages=[h1, AIMessage(content="初步结论"), h2, AIMessage(content=""), t2],
        system_message=sys_msg,
        state={"assistant_working_memory": m2_after},
    )
    middleware.wrap_model_call(
        req2,
        lambda req: (
            assert_eq(req.system_message, sys_msg)
            or seen_anchors.append([getattr(m, "name", None) for m in req.messages])
        ),
    )
    assert seen_anchors[0] == [
        None,
        None,
        "assistant_working_memory",
        None,
        None,
        "read_run_logs",
    ]

    # Mid-turn summarization rebuilds history: live anchor with newly persisted open_gaps is refreshed.
    summary_msg = HumanMessage(
        content="摘要", additional_kwargs={"lc_source": "summarization"}
    )
    req_sum = ModelRequest(
        model=model,
        messages=[summary_msg, h2, AIMessage(content=""), t2],
        system_message=sys_msg,
        state={"assistant_working_memory": m2_after},
    )
    sum_texts = []
    middleware.wrap_model_call(
        req_sum,
        lambda req: sum_texts.append(req.messages[1].text),
    )
    assert "empty" in sum_texts[0]


def test_build_agent_mounts_resilience_pruning_summarization_and_flash_reasoning(
    monkeypatch,
):
    from types import SimpleNamespace

    from runtime_service.runtime.auth import RuntimeScope
    from runtime_service.runtime.contracts import (
        ModelConnectionBundle,
        ModelResiliencePolicy,
        RuntimePolicy,
        RuntimePrincipal,
    )
    from runtime_service.services.platform_assistant import agent as module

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
            assistant_id="platform_assistant",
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
        return SimpleNamespace(name="platform_assistant")

    monkeypatch.setattr(module, "create_platform_agent", fake_create)

    config = {
        "configurable": {
            "graph_id": "platform_assistant",
            "thread_id": str(uuid4()),
            "langgraph_auth_user": {"token": "ok"},
        },
        "metadata": {"run_id": str(uuid4())},
    }
    asyncio.run(module.get_agent(config))

    assert captured["model"].extra_body["thinking"] == {"type": "disabled"}
    names = [type(m).__name__ for m in captured["middleware"]]
    assert "WorkingMemoryMiddleware" in names
    assert "InMemorySummarizationMiddleware" in names
    assert "ToolOutputPruningMiddleware" in names
    assert "RuntimeModelRetryMiddleware" in names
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
    assert "ToolCallLimitMiddleware" not in names
    tool_budget = next(
        m
        for m in captured["middleware"]
        if type(m).__name__ == "SoftToolCallBudgetMiddleware"
    )
    assert tool_budget.run_limit == 30
    assert tool_budget.warning_calls == 5


def test_context_overflow_triggers_summarization_fallback_and_keeps_goal():
    from langchain_core.exceptions import ContextOverflowError
    from langchain_core.messages import ToolMessage

    from runtime_service.services.platform_assistant.agent import _build_summarization
    from runtime_service.services.platform_assistant.working_memory import (
        WorkingMemoryMiddleware,
    )

    calls = {"count": 0}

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
            AIMessage(content="## SESSION INTENT\n保留最初问题：查 c6ea365d 报错。"),
            AIMessage(
                content="已自动压缩历史并继续回答：最初问题 c6ea365d 为流式断流。"
            ),
        ]
    )
    model.profile = {"max_input_tokens": 8000, "max_output_tokens": 1000}

    agent = create_platform_agent(
        model,
        tools=[],
        middleware=[_build_summarization(model), WorkingMemoryMiddleware()],
        checkpointer=InMemorySaver(),
    )
    big_history = [
        HumanMessage(content="最初问题：帮我查 c6ea365d 为什么挂了"),
        AIMessage(content="收到，先查日志。"),
        ToolMessage(name="read_run_logs", tool_call_id="t1", content="L" * 2500),
        HumanMessage(content="第二轮追问"),
        AIMessage(content="正在核对。"),
        ToolMessage(name="read_run_diagnostics", tool_call_id="t2", content="D" * 2500),
        HumanMessage(content="第三轮继续"),
    ]
    config = {"configurable": {"thread_id": str(uuid4())}}
    result = agent.invoke(
        {"messages": big_history},
        config,
    )
    assert calls["count"] >= 2
    assert "最初问题" in result["messages"][-1].content
    persisted = agent.get_state(config).values["assistant_working_memory"]
    assert "最初问题：帮我查 c6ea365d 为什么挂了" in persisted["original_goal"]


def test_inspect_run_incident_tool_validates_uuid_and_forwards_window(monkeypatch):
    import json
    from types import SimpleNamespace

    from runtime_service.services.platform_assistant import tools as module

    calls = []

    def read(facts, operation, **kwargs):
        calls.append((operation, kwargs))
        return {"evidence_id": str(uuid4()), "data": {"run_status": "error"}}

    monkeypatch.setattr(module, "platform_read", read)
    tools = {t.name: t for t in module.make_tools(None)}
    runtime = SimpleNamespace(tool_call_id="incident-1")
    tid, rid = str(uuid4()), str(uuid4())
    res = json.loads(tools["inspect_run_incident"].func(tid, rid, runtime))
    assert res["data"]["run_status"] == "error"
    assert calls[-1][0] == "inspect_incident"
    assert calls[-1][1]["target_thread_id"] == tid
    assert calls[-1][1]["target_run_id"] == rid

    with pytest.raises(ToolException, match="assistant_invalid_thread_id"):
        tools["inspect_run_incident"].func("bad-tid", rid, runtime)

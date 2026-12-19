"""Tests for enterprise_office_assistant composition root, wiring, and working memory."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.pregel import Pregel
from support import BindableFakeMessagesChatModel

from runtime_service.errors import RuntimeAuthError
from runtime_service.graphs import enterprise_office_assistant
from runtime_service.middlewares import InMemoryToolCacheStore
from runtime_service.runtime import (
    ModelConnectionBundle,
    ModelResiliencePolicy,
    ResilientModelCaller,
    RuntimePolicy,
    RuntimePrincipal,
    runtime_context_hash,
)
from runtime_service.runtime.auth import RuntimeScope, VerifiedDelegation
from runtime_service.runtime.capabilities import graph_capabilities, graph_tools
from runtime_service.runtime.resource_bindings import thread_resource_metadata
from runtime_service.services.enterprise_office import agent as module
from runtime_service.services.enterprise_office.capabilities import (
    LOCAL_TOOL_NAMES,
    OFFICE_READ_TOOLS,
    OFFICE_WRITE_TOOLS,
)
from runtime_service.services.enterprise_office.working_memory import (
    OFFICE_MEMORY_PROFILE,
    OfficeWorkingMemoryMiddleware,
    build_office_model_messages,
    maybe_roll_office_summary,
    merge_office_working_memory,
)
from runtime_service.tools import mcp
from runtime_service.tools.knowledge import (
    KNOWLEDGE_GRAPH_TOOL,
    KNOWLEDGE_LIST_DOCS_TOOL,
    KNOWLEDGE_STATS_TOOL,
    KNOWLEDGE_TOOL,
)


def _signed_config(monkeypatch, *, project_id: str = "proj-office", context=None):
    principal = RuntimePrincipal(
        user_id="user-1",
        tenant_id="__default",
        project_id=project_id,
        role="developer",
        permissions=("runtime.tool.read",),
    )
    facts = VerifiedDelegation(
        principal=principal,
        policy=RuntimePolicy(
            version="1",
            allowed_model_ids=("deepseek:DeepSeek-V4-Flash",),
            denied_tool_names=(),
            tool_policy_version="1",
        ),
        scope=RuntimeScope(
            tenant_id="__default",
            project_id=project_id,
            assistant_id="enterprise_office_assistant",
            operation="run-create",
        ),
        context_hash=runtime_context_hash(context),
        request_id="req-office-1",
        platform_trace_id="trace-office-1",
    )
    monkeypatch.setattr(module, "verified_delegation_from_user", lambda _u: facts)
    monkeypatch.setattr(module, "read_run_budget", lambda *_a, **_k: 120.0)
    return principal, {
        "configurable": {
            "langgraph_auth_user": {"delegation_facts": facts},
            "thread_id": "thread-office-1",
        }
    }


def test_probe_introspection_avoids_external_io_and_declares_capabilities() -> None:
    graph = asyncio.run(enterprise_office_assistant.get_agent({}))
    assert isinstance(graph, Pregel)
    assert graph.name == "enterprise_office_assistant"

    caps = graph_capabilities("enterprise_office_assistant")
    assert caps["plan_mode"] is False
    assert caps["message_queue"] is True
    assert caps["workspace"] is False
    assert set(OFFICE_READ_TOOLS) | set(OFFICE_WRITE_TOOLS) == set(LOCAL_TOOL_NAMES)
    assert not (set(OFFICE_READ_TOOLS) & set(OFFICE_WRITE_TOOLS))
    assert set(LOCAL_TOOL_NAMES) <= set(graph_tools("enterprise_office_assistant"))


def test_rejects_forged_context_hash_and_offload_flags(monkeypatch) -> None:
    _, cfg = _signed_config(monkeypatch, context=None)
    bad_ctx = {**cfg, "context": {"temperature": 0.2}}
    with pytest.raises(RuntimeAuthError, match="context_hash_mismatch"):
        asyncio.run(enterprise_office_assistant.get_agent(bad_ctx))

    ctx = module.parse_runtime_context({"plan_mode": True})
    _, plan_cfg = _signed_config(monkeypatch, context=ctx)
    with pytest.raises(RuntimeAuthError, match="offload_not_supported"):
        asyncio.run(
            enterprise_office_assistant.get_agent(
                {**plan_cfg, "context": {"plan_mode": True}}
            )
        )


def test_working_memory_extracts_office_entities_and_gaps() -> None:
    mw = OfficeWorkingMemoryMiddleware()
    messages = [
        HumanMessage(content="请核对 PRJ-Q4-PAY 的 TASK-PAY-03 在 2026-12-12 后的进展"),
        ToolMessage(
            content=json.dumps(
                {
                    "status": "no_hit",
                    "entity": "EMP-009",
                    "approval": "APR-2026-01",
                    "meeting": "MTG-1212",
                    "doc": "DOC-V2",
                },
                ensure_ascii=False,
            ),
            name="mcp_query_project_knowledge",
            tool_call_id="tc-1",
        ),
    ]
    state = mw.before_agent({"messages": messages}, runtime=SimpleNamespace())
    assert state is not None
    memory = state[OFFICE_MEMORY_PROFILE.state_key]
    pinned = memory["pinned_entities"]
    assert pinned["project_code"] == ["PRJ-Q4-PAY"]
    assert pinned["task_code"] == ["TASK-PAY-03"]
    assert pinned["target_date"] == ["2026-12-12"]
    assert pinned["employee_code"] == ["EMP-009"]
    assert pinned["approval_code"] == ["APR-2026-01"]
    assert pinned["meeting_code"] == ["MTG-1212"]
    assert pinned["doc_code"] == ["DOC-V2"]
    assert any("status=no_hit" in g for g in memory["open_gaps"])


def test_authorized_wiring_mounts_knowledge_mcp_and_read_only_cache(
    monkeypatch,
) -> None:
    principal, cfg = _signed_config(monkeypatch, project_id="proj-office")
    monkeypatch.setenv(
        "RUNTIME_MCP_CONNECTIONS_JSON",
        json.dumps(
            {
                "knowledge_office": {
                    "scope": {"tenant_id": "__default", "project_id": "proj-office"},
                    "transport": "streamable_http",
                    "url": "http://127.0.0.1:8001/mcp",
                    "allowed_tools": [
                        KNOWLEDGE_TOOL,
                        KNOWLEDGE_GRAPH_TOOL,
                        KNOWLEDGE_LIST_DOCS_TOOL,
                        KNOWLEDGE_STATS_TOOL,
                        "mcp_submit_project_knowledge_document",
                    ],
                }
            }
        ),
    )

    @tool(KNOWLEDGE_TOOL, response_format="content_and_artifact")
    async def mock_kb(query: str, top_k: int = 8, mode: str = "mix") -> tuple:
        """Mock LightRAG query."""
        return '{"status":"ok","sources":[]}', {
            "structured_content": {"status": "ok", "sources": []}
        }

    mock_kb.args_schema = {
        "type": "object",
        "required": ["query"],
        "properties": {
            "query": {"type": "string"},
            "top_k": {"type": "integer"},
            "mode": {"type": "string"},
        },
    }
    mock_kb.metadata = {"readOnlyHint": True}

    @tool(KNOWLEDGE_GRAPH_TOOL)
    async def mock_graph(entity_name: str, depth: int = 1, max_nodes: int = 30) -> dict:
        """Mock LightRAG graph query."""
        return {"status": "ok", "nodes": [], "edges": []}

    mock_graph.args_schema = {
        "type": "object",
        "required": ["entity_name"],
        "properties": {
            "entity_name": {"type": "string"},
            "depth": {"type": "integer"},
            "max_nodes": {"type": "integer"},
        },
    }
    mock_graph.metadata = {"readOnlyHint": True}

    @tool(KNOWLEDGE_LIST_DOCS_TOOL)
    async def mock_list_docs(limit: int = 20) -> dict:
        """Mock LightRAG document list."""
        return {
            "status": "ok",
            "total": 2,
            "documents": [
                {"document_id": "kd_1", "filename": "01_制度.md", "status": "ready"},
                {
                    "document_id": "kd_2",
                    "filename": "02_变更规范.md",
                    "status": "ready",
                },
            ],
        }

    mock_list_docs.args_schema = {
        "type": "object",
        "properties": {"limit": {"type": "integer"}},
    }
    mock_list_docs.metadata = {"readOnlyHint": True}

    @tool(KNOWLEDGE_STATS_TOOL)
    async def mock_stats() -> dict:
        """Mock LightRAG stats."""
        return {
            "status": "ok",
            "tenant_id": "__default",
            "project_id": "proj-office",
            "project_name": "测试项目",
            "active_version": "rev_7",
            "total_documents": 6,
            "total_entities": 294,
            "total_relations": 336,
            "total_chunks": 36,
            "storage_bytes": 102400,
        }

    mock_stats.args_schema = {"type": "object", "properties": {}}
    mock_stats.metadata = {"readOnlyHint": True}

    mcp.clear_mcp_metadata_cache()
    client = SimpleNamespace(
        get_tools=AsyncMock(
            return_value=[mock_kb, mock_graph, mock_list_docs, mock_stats]
        )
    )
    monkeypatch.setattr(mcp, "MultiServerMCPClient", lambda *a, **kw: client)

    fake_model = BindableFakeMessagesChatModel(responses=[AIMessage(content="ok")])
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
        policy=ModelResiliencePolicy(enabled=False),
    )
    monkeypatch.setattr(module, "fetch_model_bundle", AsyncMock(return_value=bundle))
    monkeypatch.setattr(module, "build_model", lambda *a, **kw: fake_model)
    monkeypatch.setattr(module, "build_fallback_model", lambda *a, **kw: None)
    monkeypatch.setattr(module, "with_langfuse_tracing", lambda ag, *_a, **_k: ag)

    captured: dict[str, object] = {}
    real_build_graph = module.build_office_graph

    def spy_build_graph(*args, **kwargs):
        captured["registry"] = kwargs.get("registry")
        captured["flash_model"] = kwargs.get("flash_model")
        captured["pro_model"] = kwargs.get("pro_model")
        captured["cache_store"] = kwargs.get("cache_store")
        captured["synthesize_agent"] = kwargs.get("synthesize_agent")
        return real_build_graph(*args, **kwargs)

    monkeypatch.setattr(module, "build_office_graph", spy_build_graph)

    cfg_with_binding = {
        **cfg,
        "metadata": {
            "__graphharbor_thread_metadata": thread_resource_metadata(
                kind="mcp",
                provider="mcp_http",
                resource_id="knowledge_office",
                principal=principal,
                thread_id="thread-office-1",
            )
        },
    }
    compiled = asyncio.run(enterprise_office_assistant.get_agent(cfg_with_binding))
    assert isinstance(compiled, Pregel)
    # Optimization A: startup wiring does not block on remote MCP handshake
    assert client.get_tools.await_count == 0
    registry = captured["registry"]
    assert registry.has_tool("knowledge", KNOWLEDGE_TOOL)
    assert registry.has_tool("knowledge", KNOWLEDGE_GRAPH_TOOL)
    assert registry.has_tool("knowledge", KNOWLEDGE_LIST_DOCS_TOOL)
    assert registry.has_tool("knowledge", KNOWLEDGE_STATS_TOOL)
    assert not registry.has_tool("knowledge", "mcp_submit_project_knowledge_document")
    assert captured["synthesize_agent"] is None
    assert isinstance(captured["flash_model"], ResilientModelCaller)
    assert isinstance(captured["pro_model"], ResilientModelCaller)
    assert captured["flash_model"].pii_config is not None
    assert isinstance(captured["cache_store"], InMemoryToolCacheStore)

    # Static StateGraph compile verification: compiled graph shares pre-built PregelNode instances
    from runtime_service.services.enterprise_office.workflow import STATIC_OFFICE_GRAPH

    assert compiled.builder is STATIC_OFFICE_GRAPH.builder
    assert compiled.nodes["prepare"] is STATIC_OFFICE_GRAPH.nodes["prepare"]

    # Lazy resolution triggers exactly once when knowledge tool actually runs
    kb_res = asyncio.run(
        registry.get_tool(KNOWLEDGE_TOOL).handler({"query": "报销"}, {})
    )
    assert kb_res["status"] == "no_hit"
    assert client.get_tools.await_count == 1
    graph_res = asyncio.run(
        registry.get_tool(KNOWLEDGE_GRAPH_TOOL).handler(
            {"entity_name": "PRJ-Q4-PAY"}, {}
        )
    )
    assert graph_res["status"] == "no_hit"
    docs_res = asyncio.run(
        registry.get_tool(KNOWLEDGE_LIST_DOCS_TOOL).handler({"limit": 50}, {})
    )
    assert docs_res["status"] == "ok" and docs_res["total"] == 2
    assert len(docs_res["documents"]) == 2
    stats_res = asyncio.run(registry.get_tool(KNOWLEDGE_STATS_TOOL).handler({}, {}))
    assert stats_res["status"] == "ok" and stats_res["total_documents"] == 6
    assert "tenant_id" not in stats_res and "project_id" not in stats_res
    assert client.get_tools.await_count == 1
    assert set(OFFICE_READ_TOOLS) and not (
        set(OFFICE_READ_TOOLS) & set(OFFICE_WRITE_TOOLS)
    )


def test_office_working_memory_kv_prefix_and_rolling_summary() -> None:
    history = []
    for i in range(9):
        history.append(HumanMessage(content=f"第{i + 1}轮：查看 PRJ-Q4-PAY"))
        history.append(AIMessage(content=f"第{i + 1}轮回复已完成"))

    mem = merge_office_working_memory(
        [
            HumanMessage(content="查李明 PRJ-Q4-PAY"),
            ToolMessage(
                content=json.dumps({"status": "ok", "emp_id": "EMP-1001"}),
                tool_call_id="c1",
                name="lookup_employee",
            ),
        ],
        None,
    )
    assert "PRJ-Q4-PAY" in mem["pinned_entities"]["project_code"]
    assert "EMP-1001" in mem["pinned_entities"]["employee_code"]

    summarizer = SimpleNamespace(
        ainvoke=AsyncMock(
            return_value=AIMessage(content="早期讨论了 PRJ-Q4-PAY 与 EMP-1001。")
        )
    )
    summary, until = asyncio.run(
        maybe_roll_office_summary(summarizer, history, trigger_turns=16, keep_recent=8)
    )
    assert "PRJ-Q4-PAY" in summary
    assert until == 10
    summarizer.ainvoke.assert_awaited_once()

    # Short history skips summarization completely
    short_summary, short_until = asyncio.run(
        maybe_roll_office_summary(
            summarizer, history[:4], trigger_turns=16, keep_recent=8
        )
    )
    assert short_summary == "" and short_until == 0
    assert summarizer.ainvoke.await_count == 1

    # KV Cache invariant: static SystemMessage untouched; summary & working memory injected before last HumanMessage
    from langchain_core.messages import SystemMessage

    sys_msg = SystemMessage(content="STATIC_SYSTEM_PROMPT")
    assembled = build_office_model_messages(
        sys_msg,
        history[-4:],
        user_query="继续提交审批",
        summary=summary,
        working_memory=mem,
    )
    assert assembled[0].content == "STATIC_SYSTEM_PROMPT"
    assert assembled[-1].content == "继续提交审批"
    assert assembled[-2].name == "office_turn_context"
    assert "早期对话滚动摘要" in assembled[-2].content
    assert "EMP-1001" in assembled[-2].content


def test_enterprise_office_execution_mode_wiring_keeps_control_flash(
    monkeypatch,
) -> None:
    from runtime_service.runtime.modeling import ChatOpenAIWithReasoning
    from runtime_service.services.enterprise_office import agent as module

    monkeypatch.setenv("RUNTIME_MODEL_CIRCUIT_BREAKER_ENABLED", "0")
    monkeypatch.setattr(module, "configured_mcp_names", lambda: ())
    monkeypatch.setattr(module, "build_openai_embedder_from_env", lambda: (None, None))
    monkeypatch.setattr(module, "with_langfuse_tracing", lambda ag, *_a, **_k: ag)

    def make_openai_model(*_a, **_kw):
        return ChatOpenAIWithReasoning(
            model="deepseek-v4.1-flash",
            api_key="k-test",
            base_url="https://proxy.example/v1",
            max_retries=0,
        )

    bundle = ModelConnectionBundle(
        primary={
            "model_id": "4a20b48d-7db9-4655-b9bf-f1fd71e5f604",
            "provider": "maomaoai",
            "protocol": "openai-compatible",
            "model": "deepseek-v4.1-flash",
            "api_key": "k-test",
            "base_url": "https://proxy.example/v1",
            "context_window_tokens": 131072,
        },
        policy=ModelResiliencePolicy(enabled=False),
    )
    monkeypatch.setattr(module, "fetch_model_bundle", AsyncMock(return_value=bundle))
    monkeypatch.setattr(module, "build_model", make_openai_model)
    monkeypatch.setattr(module, "build_fallback_model", lambda *a, **kw: None)

    captured: dict[str, object] = {}
    real_build_graph = module.build_office_graph

    def spy_build_graph(*args, **kwargs):
        captured["flash_model"] = kwargs.get("flash_model")
        captured["pro_model"] = kwargs.get("pro_model")
        captured["control_model"] = kwargs.get("control_model")
        return real_build_graph(*args, **kwargs)

    monkeypatch.setattr(module, "build_office_graph", spy_build_graph)

    # 1. Default unset -> both control_model and synthesis pro_model disable thinking (flash)
    _, cfg_default = _signed_config(
        monkeypatch, project_id="proj-office-mode", context={}
    )
    asyncio.run(enterprise_office_assistant.get_agent(cfg_default))
    assert captured["flash_model"].primary_model.extra_body == {
        "thinking": {"type": "disabled"}
    }
    assert captured["control_model"].primary_model.extra_body == {
        "thinking": {"type": "disabled"}
    }
    assert captured["pro_model"].primary_model.extra_body == {
        "thinking": {"type": "disabled"}
    }

    # 2. Explicit pro -> control_model stays flash (disabled), synthesis pro_model enables thinking
    _, cfg_pro = _signed_config(
        monkeypatch,
        project_id="proj-office-mode",
        context={"execution_mode": "pro"},
    )
    cfg_pro["context"] = {"execution_mode": "pro"}
    asyncio.run(enterprise_office_assistant.get_agent(cfg_pro))
    assert captured["control_model"].primary_model.extra_body == {
        "thinking": {"type": "disabled"}
    }
    assert captured["pro_model"].primary_model.extra_body == {
        "thinking": {"type": "enabled"},
        "reasoning_effort": "medium",
    }

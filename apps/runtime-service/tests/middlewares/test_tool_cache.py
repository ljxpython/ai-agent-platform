"""Tests for ReadOnlyToolCacheMiddleware tenant isolation, TTL, error bypass, and loop coexistence."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from langchain_core.messages import AIMessage, ToolMessage

from runtime_service.middlewares import (
    InMemoryToolCacheStore,
    LoopDetectionMiddleware,
    ReadOnlyToolCacheMiddleware,
)


def _tool_req(
    name: str,
    args: dict,
    call_id: str,
    *,
    tenant: str | None = None,
    project: str | None = None,
):
    return SimpleNamespace(
        tool_call={"name": name, "args": args, "id": call_id},
        runtime=SimpleNamespace(
            server_info=None,
            execution_info=SimpleNamespace(run_id="run-1") if tenant else None,
        ),
    )


def test_tool_cache_hits_on_matching_args_and_rewrites_tool_call_id(
    monkeypatch,
) -> None:
    hits: list[dict] = []
    monkeypatch.setattr(
        "runtime_service.middlewares.tool_cache.log_context_metric",
        lambda fields: hits.append(fields),
    )
    now = [100.0]
    mw = ReadOnlyToolCacheMiddleware(
        allowed_tools={"github_query"},
        ttl_seconds=60.0,
        tenant_id="t1",
        project_id="p1",
        clock=lambda: now[0],
        graph_key="test_graph",
    )
    calls = 0

    def handler(req):
        nonlocal calls
        calls += 1
        return ToolMessage(
            content=[{"type": "text", "text": "cached-v1"}],
            tool_call_id=req.tool_call["id"],
            name="github_query",
        )

    first = mw.wrap_tool_call(
        _tool_req("github_query", {"q": "a", "k": 1}, "call-1"), handler
    )
    second = mw.wrap_tool_call(
        _tool_req("github_query", {"k": 1, "q": "a"}, "call-2"), handler
    )

    assert calls == 1
    assert first.tool_call_id == "call-1"
    assert second.tool_call_id == "call-2"
    assert second.content == [{"type": "text", "text": "cached-v1"}]
    assert second.additional_kwargs["tool_cache_hit"] is True
    assert len(hits) == 1 and hits[0]["tool_name"] == "github_query"

    # Mutating caller copy does not corrupt cached payload.
    second.content.append({"type": "text", "text": "mutated"})
    third = mw.wrap_tool_call(
        _tool_req("github_query", {"q": "a", "k": 1}, "call-3"), handler
    )
    assert third.content == [{"type": "text", "text": "cached-v1"}]
    assert calls == 1

    # TTL expiration forces a fresh call.
    now[0] += 61.0
    fourth = mw.wrap_tool_call(
        _tool_req("github_query", {"q": "a", "k": 1}, "call-4"), handler
    )
    assert calls == 2
    assert fourth.tool_call_id == "call-4"


def test_tool_cache_isolates_tenant_project_and_errors_and_forbids_write_tools() -> (
    None
):
    shared_store = InMemoryToolCacheStore(max_entries=10)
    calls = 0

    def handler(req):
        nonlocal calls
        calls += 1
        if req.tool_call["args"].get("fail"):
            return ToolMessage(
                content="upstream 503",
                tool_call_id=req.tool_call["id"],
                name=req.tool_call["name"],
                status="error",
            )
        return ToolMessage(
            content=f"ok-{calls}",
            tool_call_id=req.tool_call["id"],
            name=req.tool_call["name"],
        )

    mw_t1 = ReadOnlyToolCacheMiddleware(
        allowed_tools={"search_web", "write_file", "execute"},
        tenant_id="tenant-A",
        project_id="proj-1",
        store=shared_store,
    )
    mw_t2 = ReadOnlyToolCacheMiddleware(
        allowed_tools={"search_web"},
        tenant_id="tenant-B",
        project_id="proj-1",
        store=shared_store,
    )
    mw_anon = ReadOnlyToolCacheMiddleware(
        allowed_tools={"search_web"},
        store=shared_store,
    )

    mw_t1.wrap_tool_call(_tool_req("search_web", {"q": "langgraph"}, "c1"), handler)
    mw_t2.wrap_tool_call(_tool_req("search_web", {"q": "langgraph"}, "c2"), handler)
    assert calls == 2  # Cross-tenant never hits cached entry.

    # Missing tenant/project refuses caching cleanly.
    mw_anon.wrap_tool_call(_tool_req("search_web", {"q": "langgraph"}, "c3"), handler)
    mw_anon.wrap_tool_call(_tool_req("search_web", {"q": "langgraph"}, "c4"), handler)
    assert calls == 4

    # Error results are never stored.
    err_res = mw_t1.wrap_tool_call(
        _tool_req("search_web", {"q": "bad", "fail": True}, "c5"), handler
    )
    assert err_res.status == "error"
    mw_t1.wrap_tool_call(
        _tool_req("search_web", {"q": "bad", "fail": True}, "c6"), handler
    )
    assert calls == 6

    # Write tools are stripped from allowed_tools even if passed explicitly.
    mw_t1.wrap_tool_call(_tool_req("write_file", {"path": "/a"}, "c7"), handler)
    mw_t1.wrap_tool_call(_tool_req("write_file", {"path": "/a"}, "c8"), handler)
    assert calls == 8


def test_tool_cache_async_and_loop_detection_coexistence(monkeypatch) -> None:
    from langchain_core.messages import HumanMessage

    monkeypatch.setenv("AGENT_LOOP_DETECTION_ENABLED", "1")
    monkeypatch.setattr(
        "runtime_service.middlewares.loop_detection.get_config",
        lambda: {"metadata": {"run_id": "run-loop-1", "langgraph_checkpoint_ns": ""}},
    )
    monkeypatch.setattr(
        "runtime_service.middlewares.loop_detection.emit_budget_notice",
        lambda *args, **kwargs: None,
    )
    cache_mw = ReadOnlyToolCacheMiddleware(
        allowed_tools={"fetch_page"},
        tenant_id="t1",
        project_id="p1",
    )
    calls = 0

    async def handler(req):
        nonlocal calls
        calls += 1
        return ToolMessage(
            content="page body",
            tool_call_id=req.tool_call["id"],
            name="fetch_page",
            id=f"tm-{req.tool_call['id']}",
        )

    out1 = asyncio.run(
        cache_mw.awrap_tool_call(
            _tool_req("fetch_page", {"url": "https://x"}, "a1"), handler
        )
    )
    out2 = asyncio.run(
        cache_mw.awrap_tool_call(
            _tool_req("fetch_page", {"url": "https://x"}, "a2"), handler
        )
    )
    assert calls == 1
    assert out1.content == "page body"
    assert out2.additional_kwargs["tool_cache_hit"] is True

    # LoopDetectionMiddleware inspects message history independently of cache hits.
    loop_mw = LoopDetectionMiddleware(["fetch_page"], observed_tools={"fetch_page"})
    runtime = SimpleNamespace(execution_info=SimpleNamespace(run_id="run-loop-1"))
    state: dict = {"messages": [HumanMessage(content="fetch loop test", id="u1")]}
    init_res = loop_mw.before_agent(state, runtime)
    assert init_res is not None
    state.update(init_res)
    # Subsequent identical cache-hit turns still advance loop streak to RuntimeExecutionError.
    import pytest

    from runtime_service.errors import RuntimeExecutionError

    with pytest.raises(RuntimeExecutionError, match="runtime.loop.detected"):
        for idx in range(1, 6):
            msg = asyncio.run(
                cache_mw.awrap_tool_call(
                    _tool_req("fetch_page", {"url": "https://x"}, f"a{idx}"), handler
                )
            )
            # Ensure each ToolMessage carries a unique message id like LangGraph checkpointer assigns.
            msg = msg.model_copy(update={"id": f"tm-{idx}"})
            state["messages"].extend(
                [
                    AIMessage(
                        id=f"ai-{idx}",
                        content="",
                        tool_calls=[
                            {
                                "name": "fetch_page",
                                "args": {"url": "https://x"},
                                "id": f"a{idx}",
                            }
                        ],
                    ),
                    msg,
                ]
            )
            step_res = loop_mw.before_model(state, runtime)
            if step_res:
                state.update(step_res)
    assert calls == 1

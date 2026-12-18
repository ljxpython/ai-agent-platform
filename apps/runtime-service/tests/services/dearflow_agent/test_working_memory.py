"""Tests for dearflow_agent working memory anchoring, isolation, and checkpoint compatibility."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from langchain.agents.middleware import ModelRequest
from langchain_core.language_models.fake_chat_models import FakeListChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from services.dearflow_agent.test_agent import config

from runtime_service.middlewares.working_memory import format_working_memory_anchor
from runtime_service.services.dearflow_agent import agent
from runtime_service.services.dearflow_agent.working_memory import (
    DEARFLOW_MEMORY_PROFILE,
    DearFlowAgentState,
    DearFlowWorkingMemoryMiddleware,
)


def test_dearflow_agent_state_preserves_offloading_and_private_working_memory() -> None:
    annotations = DearFlowAgentState.__annotations__
    assert "conversation_offloading" in annotations
    assert "working_memory" in annotations
    assert "PrivateStateAttr" in str(annotations["working_memory"])


def test_dearflow_working_memory_captures_paths_goals_and_survives_summarization() -> (
    None
):
    mw = DearFlowWorkingMemoryMiddleware()
    state: dict = {
        "messages": [
            HumanMessage(content="请帮我修改 /workspace/work/app.py 并运行 pytest"),
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "write_file",
                        "args": {"file_path": "/workspace/work/app.py"},
                        "id": "c1",
                    }
                ],
            ),
            ToolMessage(
                content="Updated file /workspace/work/app.py successfully.",
                name="write_file",
                tool_call_id="c1",
            ),
            AIMessage(content="文件已更新。"),
        ]
    }
    update = mw.after_model(state, SimpleNamespace())
    assert update is not None
    wm = update["working_memory"]
    assert "请帮我修改 /workspace/work/app.py" in wm["original_goal"]
    assert "/workspace/work/app.py" in wm["pinned_entities"]["paths"]
    assert any("write_file:" in fact for fact in wm["verified_facts"])

    # Simulate summarization / offloading replacing old turns with a summary message.
    post_summary_state = {
        "messages": [
            HumanMessage(
                content="[Earlier conversation summary]",
                additional_kwargs={"lc_source": "summarization"},
            ),
            HumanMessage(content="继续检查部署状态 task_id=task-9988"),
        ],
        "working_memory": wm,
    }
    captured_requests: list[ModelRequest] = []
    request = ModelRequest(
        model=FakeListChatModel(responses=["ok"]),
        messages=post_summary_state["messages"],
        state=post_summary_state,
        runtime=SimpleNamespace(context=None),
    )

    def handler(req: ModelRequest):
        captured_requests.append(req)
        return AIMessage(content="ok")

    mw.wrap_model_call(request, handler)
    assert len(captured_requests) == 1
    injected_texts = [
        getattr(m, "content", "")
        for m in captured_requests[0].messages
        if isinstance(getattr(m, "content", None), str)
    ]
    joined = "\n".join(injected_texts)
    assert DEARFLOW_MEMORY_PROFILE.anchor_header in joined
    assert "/workspace/work/app.py" in joined
    assert "请帮我修改 /workspace/work/app.py" in joined


def test_dearflow_working_memory_handles_legacy_checkpoint_without_key() -> None:
    mw = DearFlowWorkingMemoryMiddleware()
    legacy_state = {
        "messages": [HumanMessage(content="旧会话恢复测试")],
        "conversation_offloading": {"active": False},
    }
    # before_agent / after_model gracefully handle missing working_memory key.
    assert mw.before_agent(legacy_state, SimpleNamespace()) is not None
    update = mw.after_model(legacy_state, SimpleNamespace())
    assert update is not None
    assert "working_memory" in update
    assert format_working_memory_anchor(
        update["working_memory"], DEARFLOW_MEMORY_PROFILE
    )


def test_dearflow_primary_attaches_working_memory_but_researcher_child_stays_isolated(
    monkeypatch, tmp_path
) -> None:
    monkeypatch.setenv("RUNTIME_WORKSPACE_ROOT", str(tmp_path))
    monkeypatch.setattr(
        agent,
        "build_model",
        lambda *args, **kwargs: FakeListChatModel(responses=["ok"]),
    )
    captured_primary = {}
    captured_children = []
    real_deep = agent.create_deep_agent
    real_researcher = agent.researcher

    def capture_researcher(tools, mw, *args, **kwargs):
        captured_children.append(mw)
        return real_researcher(tools, mw, *args, **kwargs)

    def capture_deep(**kwargs):
        captured_primary.update(kwargs)
        return real_deep(**kwargs)

    monkeypatch.setattr(agent, "researcher", capture_researcher)
    monkeypatch.setattr(agent, "create_deep_agent", capture_deep)

    compiled = asyncio.run(agent.get_agent(config()))
    compiled.checkpointer = InMemorySaver()
    assert captured_primary["state_schema"] is DearFlowAgentState
    assert any(
        isinstance(item, DearFlowWorkingMemoryMiddleware)
        for item in captured_primary["middleware"]
    )
    assert len(captured_children) == 1
    assert not any(
        isinstance(item, DearFlowWorkingMemoryMiddleware)
        for item in captured_children[0]
    )

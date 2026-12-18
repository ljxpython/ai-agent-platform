from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace

from langchain.agents.middleware import ModelRequest
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from runtime_service.middlewares.turn_context import (
    CurrentDateMiddleware,
    inject_turn_context,
    is_real_human_message,
    is_turn_context_message,
)


def _request(messages, *, context=None):
    return ModelRequest(
        model=FakeMessagesListChatModel(responses=[AIMessage(content="ok")]),
        messages=messages,
        system_message=SystemMessage(content="stable rules"),
        runtime=SimpleNamespace(context=context or {}),
        state={"messages": messages},
    )


def test_legacy_dearflow_context_frames_are_recognized_and_deduplicated():
    legacy = HumanMessage(
        content="<current_date>2026-10-01 UTC</current_date>",
        name="runtime_date",
        additional_kwargs={"dearflow_context": "runtime_date"},
    )
    user = HumanMessage(content="continue", id="user-2")

    assert is_turn_context_message(legacy) is True
    assert is_real_human_message(legacy) is False
    assert is_real_human_message(user) is True

    projected = inject_turn_context(
        [legacy, user],
        "runtime_date",
        "<current_date>2026-12-18 UTC</current_date>",
    )
    assert [m.name for m in projected] == ["runtime_date", None]
    assert "2026-12-18 UTC" in projected[0].text
    assert projected[1] is user


def test_shared_current_date_middleware_async_and_sync_and_maintenance_skip():
    fixed = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
    middleware = CurrentDateMiddleware(now_fn=lambda: fixed)
    original = _request([HumanMessage(content="hello", id="u1")])

    async def ahandler(req):
        return req

    out_async = asyncio.run(middleware.awrap_model_call(original, ahandler))
    out_sync = middleware.wrap_model_call(original, lambda req: req)
    assert "2026-12-18 UTC" in out_async.messages[0].text
    assert "2026-12-18 UTC" in out_sync.messages[0].text
    assert out_async.messages[1] is original.messages[0]

    maint = _request(
        [HumanMessage(content="hello", id="u2")], context={"offload_conversation": True}
    )
    assert asyncio.run(middleware.awrap_model_call(maint, ahandler)) is maint
    assert middleware.wrap_model_call(maint, lambda req: req) is maint

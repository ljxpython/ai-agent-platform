"""Project ephemeral context before the latest user turn to keep KV cache prefixes stable."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import UTC, datetime

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import BaseMessage, HumanMessage

from runtime_service.middlewares.conversation_offloading import (
    is_conversation_maintenance,
)

_TURN_CONTEXT_KEY = "runtime_turn_context"
_LEGACY_CONTEXT_KEY = "dearflow_context"


def is_summary_message(message: BaseMessage) -> bool:
    """Return True when a HumanMessage is a LangChain summarization frame."""

    if not isinstance(message, HumanMessage):
        return False
    kwargs = getattr(message, "additional_kwargs", None)
    return isinstance(kwargs, dict) and kwargs.get("lc_source") == "summarization"


def is_turn_context_message(message: BaseMessage) -> bool:
    """Return True when a HumanMessage is an outbound-only ephemeral context block."""

    if not isinstance(message, HumanMessage):
        return False
    kwargs = getattr(message, "additional_kwargs", None)
    name = getattr(message, "name", None)
    return bool(
        isinstance(name, str)
        and name
        and isinstance(kwargs, dict)
        and (
            kwargs.get(_TURN_CONTEXT_KEY) == name
            or kwargs.get(_LEGACY_CONTEXT_KEY) == name
        )
    )


def is_real_human_message(message: BaseMessage) -> bool:
    """Return True only for actual user-authored HumanMessages."""

    return (
        isinstance(message, HumanMessage)
        and not is_turn_context_message(message)
        and not is_summary_message(message)
    )


def inject_turn_context(
    messages: Sequence[BaseMessage],
    name: str,
    content: str,
) -> list[BaseMessage]:
    """Return an outbound-only copy placing `name` right before the latest real user message."""

    projected = [
        message
        for message in messages
        if not (is_turn_context_message(message) and message.name == name)
    ]
    index = next(
        (
            i
            for i in range(len(projected) - 1, -1, -1)
            if is_real_human_message(projected[i])
        ),
        0,
    )
    projected.insert(
        index,
        HumanMessage(
            content=content,
            name=name,
            additional_kwargs={_TURN_CONTEXT_KEY: name},
        ),
    )
    return projected


class CurrentDateMiddleware(AgentMiddleware):
    """Inject the current UTC date right before the latest real user turn."""

    def __init__(self, *, now_fn: Callable[[], datetime] | None = None) -> None:
        super().__init__()
        self._now_fn = now_fn

    def _with_date(self, request):
        now = self._now_fn() if self._now_fn is not None else datetime.now(UTC)
        date = now.date().isoformat()
        return request.override(
            messages=inject_turn_context(
                request.messages,
                "runtime_date",
                f"<current_date>{date} UTC</current_date>",
            )
        )

    def wrap_model_call(self, request, handler):
        if is_conversation_maintenance(request.runtime):
            return handler(request)
        return handler(self._with_date(request))

    async def awrap_model_call(self, request, handler):
        if is_conversation_maintenance(request.runtime):
            return await handler(request)
        return await handler(self._with_date(request))


__all__ = [
    "CurrentDateMiddleware",
    "inject_turn_context",
    "is_real_human_message",
    "is_summary_message",
    "is_turn_context_message",
]

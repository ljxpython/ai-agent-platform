"""Project ephemeral context before the latest user turn to keep KV cache prefixes stable."""

from __future__ import annotations

from collections.abc import Sequence

from langchain_core.messages import BaseMessage, HumanMessage

_TURN_CONTEXT_KEY = "runtime_turn_context"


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
        and kwargs.get(_TURN_CONTEXT_KEY) == name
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


__all__ = [
    "inject_turn_context",
    "is_real_human_message",
    "is_summary_message",
    "is_turn_context_message",
]

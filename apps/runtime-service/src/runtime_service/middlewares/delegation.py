"""Limit concurrent task calls within one parent graph; durable counts use official middleware."""

from __future__ import annotations

import asyncio

from langchain.agents.middleware import AgentMiddleware


class DelegationConcurrencyMiddleware(AgentMiddleware):
    """Throttle concurrent `task` subagent calls per run using an async semaphore."""

    def __init__(self, max_concurrent: int = 3) -> None:
        if type(max_concurrent) is not int or max_concurrent < 1:
            raise ValueError("max_concurrent must be a positive integer")
        self.max_concurrent = max_concurrent
        self._slots = asyncio.Semaphore(max_concurrent)

    async def awrap_tool_call(self, request, handler):
        if request.tool_call["name"] != "task":
            return await handler(request)
        async with self._slots:
            return await handler(request)


__all__ = ["DelegationConcurrencyMiddleware"]

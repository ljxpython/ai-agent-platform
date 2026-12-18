"""Tiered per-tool asyncio timeout protection bounded by RunBudget."""

from __future__ import annotations

import asyncio
import math
import time
from collections.abc import Callable, Mapping

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import ToolMessage
from langgraph.config import get_config

from runtime_service.runtime.run_budget import RunBudget, read_run_budget

DEFAULT_TOOL_TIMEOUT_SECONDS = 180.0
DEFAULT_SLOW_TOOL_TIMEOUTS: dict[str, float] = {
    "execute": 300.0,
    "background_execute": 300.0,
    "parse_document": 300.0,
    "generate_image": 300.0,
    "edit_image": 300.0,
    "deploy_preview": 300.0,
}


def _validate_positive_finite(value: float, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a positive finite number")
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise ValueError(f"{name} must be a positive finite number")
    return number


def _read_active_budget() -> RunBudget | None:
    try:
        config = get_config()
    except RuntimeError:
        return None
    if not isinstance(config, Mapping):
        return None
    return read_run_budget(config, required=False)


class ToolTimeoutMiddleware(AgentMiddleware):
    """Wrap async tool executions in a tiered timeout capped by remaining RunBudget."""

    def __init__(
        self,
        *,
        default_timeout_seconds: float = DEFAULT_TOOL_TIMEOUT_SECONDS,
        per_tool_timeouts: Mapping[str, float] | None = None,
        budget: RunBudget | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        super().__init__()
        self.default_timeout_seconds = _validate_positive_finite(
            default_timeout_seconds, "default_timeout_seconds"
        )
        merged: dict[str, float] = dict(DEFAULT_SLOW_TOOL_TIMEOUTS)
        if per_tool_timeouts is not None:
            for tool_name, timeout_val in per_tool_timeouts.items():
                merged[str(tool_name)] = _validate_positive_finite(
                    timeout_val, f"per_tool_timeouts[{tool_name!r}]"
                )
        self.per_tool_timeouts = merged
        self.budget = budget
        self.clock = clock

    def effective_timeout(self, tool_name: str) -> float:
        configured = self.per_tool_timeouts.get(tool_name, self.default_timeout_seconds)
        active_budget = (
            self.budget if self.budget is not None else _read_active_budget()
        )
        if active_budget is None:
            return configured
        now = self.clock()
        remaining_soft = active_budget.soft_deadline_monotonic - now
        if remaining_soft > 1.0:
            return min(configured, remaining_soft)
        remaining_hard = active_budget.deadline_monotonic - now
        return min(configured, max(1.0, remaining_hard - 1.0))

    def wrap_tool_call(self, request, handler):
        return handler(request)

    async def awrap_tool_call(self, request, handler):
        tool_call = request.tool_call
        tool_name = str(tool_call.get("name") or "tool")
        timeout_s = self.effective_timeout(tool_name)
        try:
            async with asyncio.timeout(timeout_s):
                return await handler(request)
        except TimeoutError:
            return ToolMessage(
                content=(
                    f"工具 `{tool_name}` 执行超时（超过 {timeout_s:.0f}s），"
                    "请勿重复等待，改用其他路径或基于已有信息直接总结收尾。"
                ),
                tool_call_id=tool_call["id"],
                name=tool_name,
                status="error",
            )


__all__ = [
    "DEFAULT_SLOW_TOOL_TIMEOUTS",
    "DEFAULT_TOOL_TIMEOUT_SECONDS",
    "ToolTimeoutMiddleware",
]

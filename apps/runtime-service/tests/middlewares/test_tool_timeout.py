from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from langchain_core.messages import ToolMessage

from runtime_service.middlewares.tool_timeout import (
    DEFAULT_SLOW_TOOL_TIMEOUTS,
    DEFAULT_TOOL_TIMEOUT_SECONDS,
    ToolTimeoutMiddleware,
)
from runtime_service.runtime.run_budget import RunBudget


def _request(name: str, call_id: str = "call-1"):
    return SimpleNamespace(tool_call={"name": name, "args": {}, "id": call_id})


def test_tiered_defaults_and_run_budget_capping():
    assert DEFAULT_TOOL_TIMEOUT_SECONDS == 180.0
    for slow in ("execute", "parse_document", "generate_image"):
        assert DEFAULT_SLOW_TOOL_TIMEOUTS[slow] == 300.0

    mw = ToolTimeoutMiddleware(per_tool_timeouts={"custom_mcp": 45.0})
    assert mw.effective_timeout("search_docs") == 180.0
    assert mw.effective_timeout("execute") == 300.0
    assert mw.effective_timeout("custom_mcp") == 45.0

    # Normal window before wrapup reserve: caps at soft_deadline_monotonic - now
    now = 100.0
    budget = RunBudget(
        run_id="r1",
        thread_id="t1",
        deadline_at=datetime.now(UTC),
        timeout_seconds=300.0,
        deadline_monotonic=400.0,  # soft deadline = 280.0
        wrapup_reserve_seconds=120,
    )
    bounded = ToolTimeoutMiddleware(budget=budget, clock=lambda: now)
    assert bounded.effective_timeout("execute") == 180.0
    assert bounded.effective_timeout("search_docs") == 180.0

    # Closer to soft deadline: shrinks cleanly below configured timeout
    tight = ToolTimeoutMiddleware(budget=budget, clock=lambda: 260.0)
    assert tight.effective_timeout("execute") == 20.0

    # Inside wrapup reserve (past soft_deadline=280, before hard=400): caps against hard deadline - 1
    in_wrapup = ToolTimeoutMiddleware(budget=budget, clock=lambda: 350.0)
    assert in_wrapup.effective_timeout("search_docs") == 49.0


def test_tool_timeout_returns_structured_error_and_propagates_cancellation():
    mw = ToolTimeoutMiddleware(default_timeout_seconds=0.02)

    async def slow_handler(_req):
        await asyncio.sleep(1.0)
        return ToolMessage(content="never", tool_call_id="c1", name="slow_mcp")

    msg = asyncio.run(mw.awrap_tool_call(_request("slow_mcp", "c1"), slow_handler))
    assert isinstance(msg, ToolMessage)
    assert msg.status == "error"
    assert msg.tool_call_id == "c1"
    assert "超时" in msg.text

    async def cancel_run():
        started = asyncio.Event()

        async def blocked(_req):
            started.set()
            await asyncio.sleep(1.0)

        task = asyncio.create_task(
            mw.awrap_tool_call(_request("slow_mcp", "c2"), blocked)
        )
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(cancel_run())

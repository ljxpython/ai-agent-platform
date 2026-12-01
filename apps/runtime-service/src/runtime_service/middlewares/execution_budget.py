"""Budget notices layered on the official counters and graph managed values."""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping
from typing import Annotated, Any, Literal, NotRequired

from langchain.agents.middleware import ModelRequest, hook_config
from langchain.agents.middleware.model_call_limit import (
    ModelCallLimitExceededError,
    ModelCallLimitMiddleware,
    ModelCallLimitState,
)
from langchain.agents.middleware.tool_call_limit import (
    ToolCallLimitMiddleware,
    ToolCallLimitState,
)
from langchain.agents.middleware.types import PrivateStateAttr
from langchain.agents.structured_output import ToolStrategy
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.channels import UntrackedValue
from langgraph.config import get_config
from langgraph.errors import GraphBubbleUp
from langgraph.managed.is_last_step import RemainingStepsManager
from typing_extensions import TypedDict

from runtime_service.observability.diagnostics import log_diagnostic

WRAPUP_INSTRUCTION = (
    "【最高优先级紧急通知：执行预算即将耗尽 / Critical Execution Budget Alert】\n"
    "模型调用额度接近上限，这是最后几次调用机会。必须立即停止一切探索性调研与工具调用（严禁调用 fetch_page、execute、read_file 等搜索/探索工具），"
    "必须立即利用当前已有信息整合并输出最终答复与产物。明确列出已完成结论、未完成项与后续建议，严禁继续漫游或因求证次要细节导致调用耗尽。\n"
    "Execution budget is running low. Finish the current task using the information "
    "already available. Do not start new investigations or delegate new work. "
    "Clearly report completed and unfinished items and a useful continuation point. "
    "Do not perform unapproved writes or claim unfinished work is complete."
)

TOOL_APPROACHING_INSTRUCTION = (
    "【最高优先级预算提醒：工具调用次数即将见底】\n"
    "当前运行剩余工具调用额度已不多，禁止继续扩查新用例、禁止无意义的日志翻页或分散多次计算；"
    "请立即收束调查，必要时一次性整合调用关键工具后，立刻整理并输出完整简体中文结论与优化建议。"
)

TOOL_WRAPUP_INSTRUCTION = (
    "【最高优先级强制收尾：工具调用额度已用尽】\n"
    "本轮已禁用全部工具调用，这是最后一次收尾回复机会。"
    "严禁输出任何工具调用意图或英文错误借口，必须严格基于对话中已经获取到的真实证据，"
    "用简体中文输出完整的结论报告、已核实证据锚点与未覆盖边界。"
)


class GraphBudgetState(TypedDict):
    remaining_steps: Annotated[int, PrivateStateAttr, RemainingStepsManager]
    runtime_budget_latches: NotRequired[
        Annotated[set[str], UntrackedValue, PrivateStateAttr]
    ]
    runtime_budget_wrapup: NotRequired[
        Annotated[bool, UntrackedValue, PrivateStateAttr]
    ]


class ExecutionBudgetState(ModelCallLimitState, GraphBudgetState):
    pass


class ToolBudgetState(ToolCallLimitState, GraphBudgetState):
    pass


def build_budget_notice(
    *,
    code: str,
    budget_scope: str,
    unit: str,
    scope: str = "primary",
    graph_key: str = "agent",
    limit: int | float | None = None,
    used: int | float | None = None,
    remaining: int | float | None = None,
) -> dict[str, Any] | None:
    try:
        config = get_config()
    except RuntimeError:
        return None
    run_id = (config.get("metadata") or {}).get("run_id")
    if not isinstance(run_id, str) or not 0 < len(run_id) <= 128:
        return None
    # Node task IDs change every step; only the enclosing graph identifies this budget.
    node_ns = str((config.get("configurable") or {}).get("checkpoint_ns", ""))
    graph_ns = node_ns.rsplit("|", 1)[0] if "|" in node_ns else ""
    namespace_id = hashlib.sha256(f"{graph_key}:{graph_ns}".encode()).hexdigest()[:20]
    return {
        "version": 1,
        "type": "runtime_budget_notice",
        "notice_id": f"budget:{run_id}:{namespace_id}:{budget_scope}:{code}",
        "run_id": run_id,
        "scope": scope,
        "budget_scope": budget_scope,
        "code": code,
        "limit": limit,
        "used": used,
        "remaining": remaining,
        "unit": unit,
    }


def emit_budget_notice(notice, runtime, *, writer=None) -> None:
    if notice is None:
        return
    log_diagnostic("runtime.budget.notice", notice)
    try:
        (writer or runtime.stream_writer)(notice)
    except GraphBubbleUp:
        raise
    except Exception:
        log_diagnostic(
            "runtime.budget.notice_delivery_failed",
            {
                "run_id": notice["run_id"],
                "code": notice["code"],
                "scope": notice["scope"],
            },
        )


def add_wrapup_instruction(
    request: ModelRequest, instruction: str = WRAPUP_INSTRUCTION
) -> ModelRequest:
    message = request.system_message
    content = message.content if message is not None else ""
    if isinstance(content, list):
        if any(
            instruction
            in (block if isinstance(block, str) else str(block.get("text", "")))
            for block in content
        ):
            return request
        content = [*content, {"type": "text", "text": instruction}]
    elif instruction in content:
        return request
    else:
        content = f"{content}\n\n{instruction}" if content else instruction
    from langchain_core.messages import SystemMessage

    system_message = (
        message.model_copy(update={"content": content})
        if message
        else SystemMessage(content=content)
    )
    return request.override(system_message=system_message)


def _collect_budget_notices(
    state: Mapping[str, Any],
    runtime,
    *,
    entries: tuple[tuple[str, int | None, int], ...],
    warning_calls: int,
    unit: str,
    prefix: str,
    scope: str,
    graph_key: str,
    writer: Callable | None,
    reached: bool,
):
    latches = set(state.get("runtime_budget_latches", ()))
    notices = []
    for budget_scope, limit, used in entries:
        if limit is None:
            continue
        remaining = max(0, limit - used)
        if (reached and used < limit) or (not reached and remaining > warning_calls):
            continue
        code = f"{prefix}_{'reached' if reached else 'approaching'}"
        key = f"{budget_scope}:{code}"
        notice = build_budget_notice(
            code=code,
            budget_scope=budget_scope,
            unit=unit,
            scope=scope,
            graph_key=graph_key,
            limit=limit,
            used=used,
            remaining=remaining,
        )
        if key not in latches:
            emit_budget_notice(notice, runtime, writer=writer)
            latches.add(key)
        if notice is not None:
            notices.append(notice)
    return latches, notices


def disable_tool_calls(request: ModelRequest) -> ModelRequest:
    if isinstance(request.response_format, ToolStrategy):
        # SDK adds only the declared response schema; no executable tools remain.
        return request.override(
            tools=[],
            tool_choice=None,
            model_settings={
                k: v for k, v in request.model_settings.items() if k != "tool_choice"
            },
        )
    choice = {"type": "none"} if request.model._llm_type == "anthropic-chat" else "none"
    # Empty-tool binding ignores request.tool_choice; pass it as a model setting.
    return request.override(
        tools=[],
        tool_choice=choice,
        model_settings={**request.model_settings, "tool_choice": choice},
    )


def check_graph_budget(
    state: Mapping[str, Any],
    runtime,
    *,
    warning_steps: int = 8,
    scope: str = "primary",
    graph_key: str = "agent",
    writer=None,
) -> dict[str, Any]:
    remaining = state.get("remaining_steps")
    latches = set(state.get("runtime_budget_latches", ()))
    if type(remaining) is not int or remaining > warning_steps:
        return {}
    key = "graph_step_limit_approaching"
    if key not in latches:
        config = get_config()
        limit = config.get("recursion_limit")
        limit = limit if type(limit) is int else None
        emit_budget_notice(
            build_budget_notice(
                code=key,
                budget_scope="graph",
                unit="graph_supersteps",
                scope=scope,
                graph_key=graph_key,
                limit=limit,
                used=max(0, limit - remaining) if limit is not None else None,
                remaining=max(0, remaining),
            ),
            runtime,
            writer=writer,
        )
        latches.add(key)
    return {"runtime_budget_latches": latches, "runtime_budget_wrapup": True}


class ExecutionBudgetMiddleware(ModelCallLimitMiddleware):
    state_schema = ExecutionBudgetState

    def __init__(
        self,
        *,
        run_limit: int | None = None,
        thread_limit: int | None = None,
        exit_behavior: Literal["end", "error"] = "end",
        warning_calls: int = 3,
        warning_steps: int = 8,
        scope: Literal["primary", "subagent"] = "primary",
        graph_key: str = "agent",
        writer: Callable | None = None,
        wrapup_requested: bool = False,
    ) -> None:
        super().__init__(
            run_limit=run_limit, thread_limit=thread_limit, exit_behavior=exit_behavior
        )
        if any(
            type(value) is not int or value < 0
            for value in (warning_calls, warning_steps)
        ):
            raise ValueError("budget warning margins must be non-negative integers")
        self.warning_calls = warning_calls
        self.warning_steps = warning_steps
        self.scope = scope
        self.graph_key = graph_key
        self.writer = writer
        self.wrapup_requested = wrapup_requested

    def _model_notices(self, state, runtime, *, reached: bool):
        return _collect_budget_notices(
            state,
            runtime,
            entries=(
                ("thread", self.thread_limit, state.get("thread_model_call_count", 0)),
                ("run", self.run_limit, state.get("run_model_call_count", 0)),
            ),
            warning_calls=self.warning_calls,
            unit="model_calls",
            prefix="model_call_limit",
            scope=self.scope,
            graph_key=self.graph_key,
            writer=self.writer,
            reached=reached,
        )

    @hook_config(can_jump_to=["end"])
    def before_model(self, state, runtime):
        try:
            result = super().before_model(state, runtime)
        except ModelCallLimitExceededError:
            self._model_notices(state, runtime, reached=True)
            raise
        if result is not None:
            latches, notices = self._model_notices(state, runtime, reached=True)
            if notices:
                result["messages"] = [
                    message.model_copy(
                        update={
                            "additional_kwargs": {
                                **message.additional_kwargs,
                                "runtime_budget_notice": notices[0],
                            }
                        }
                    )
                    for message in result["messages"]
                ]
            return {**result, "runtime_budget_latches": latches}
        latches, _ = self._model_notices(state, runtime, reached=False)
        graph_update = check_graph_budget(
            {**state, "runtime_budget_latches": latches},
            runtime,
            warning_steps=self.warning_steps,
            scope=self.scope,
            graph_key=self.graph_key,
            writer=self.writer,
        )
        return {
            "runtime_budget_latches": latches,
            **graph_update,
            "runtime_budget_wrapup": bool(
                latches or graph_update or state.get("runtime_budget_wrapup")
            ),
        }

    def _delivery_request(self, request):
        last_call = any(
            limit is not None and request.state.get(counter, 0) >= limit - 1
            for limit, counter in (
                (self.run_limit, "run_model_call_count"),
                (self.thread_limit, "thread_model_call_count"),
            )
        )
        if last_call:
            # Keep the final model call for delivery instead of another tool round.
            request = disable_tool_calls(request)
        return (
            add_wrapup_instruction(request)
            if last_call
            or self.wrapup_requested
            or request.state.get("runtime_budget_wrapup")
            else request
        )

    def wrap_model_call(self, request, handler):
        return handler(self._delivery_request(request))

    async def awrap_model_call(self, request, handler):
        return await handler(self._delivery_request(request))

    @hook_config(can_jump_to=["end"])
    def after_model(self, state, runtime):
        update = super().after_model(state, runtime)
        last = state["messages"][-1]
        if getattr(last, "tool_calls", None) and any(
            limit is not None and update[counter] >= limit
            for limit, counter in (
                (self.run_limit, "run_model_call_count"),
                (self.thread_limit, "thread_model_call_count"),
            )
        ):
            # Providers can ignore tool_choice; enforce delivery before tools run.
            latches, notices = self._model_notices(
                {**state, **update}, runtime, reached=True
            )
            if self.exit_behavior == "error":
                raise ModelCallLimitExceededError(
                    thread_count=update["thread_model_call_count"],
                    run_count=update["run_model_call_count"],
                    thread_limit=self.thread_limit,
                    run_limit=self.run_limit,
                )
            return {
                **update,
                "jump_to": "end",
                "runtime_budget_latches": latches,
                "messages": [
                    AIMessage(
                        id=last.id,
                        content="模型调用额度已耗尽；收尾响应仍请求工具，已拒绝执行。本次任务尚未完成。",
                        additional_kwargs={"runtime_budget_notice": notices[0]}
                        if notices
                        else {},
                    )
                ],
            }
        return update


class SoftToolCallBudgetMiddleware(ToolCallLimitMiddleware):
    """Tool-call budget middleware that warns early and forces a final Chinese delivery turn instead of hard-ending."""

    state_schema = ToolBudgetState  # type: ignore[assignment]

    def __init__(
        self,
        *,
        tool_name: str | None = None,
        run_limit: int | None = None,
        thread_limit: int | None = None,
        warning_calls: int = 5,
        scope: Literal["primary", "subagent"] = "primary",
        graph_key: str = "agent",
        writer: Callable | None = None,
    ) -> None:
        super().__init__(
            tool_name=tool_name,
            thread_limit=thread_limit,
            run_limit=run_limit,
            exit_behavior="continue",
        )
        if type(warning_calls) is not int or warning_calls < 0:
            raise ValueError("budget warning margins must be non-negative integers")
        self.warning_calls = warning_calls
        self.scope = scope
        self.graph_key = graph_key
        self.writer = writer

    def _tool_entries(
        self, state: Mapping[str, Any]
    ) -> tuple[tuple[str, int | None, int], ...]:
        key = self.tool_name or "__all__"
        thread_counts = state.get("thread_tool_call_count") or {}
        run_counts = state.get("run_tool_call_count") or {}
        return (
            ("thread", self.thread_limit, int(thread_counts.get(key, 0))),
            ("run", self.run_limit, int(run_counts.get(key, 0))),
        )

    def _is_exhausted(self, state: Mapping[str, Any]) -> bool:
        return any(
            limit is not None and used >= limit
            for _, limit, used in self._tool_entries(state)
        )

    def _is_approaching(self, state: Mapping[str, Any]) -> bool:
        return any(
            limit is not None and 0 < limit - used <= self.warning_calls
            for _, limit, used in self._tool_entries(state)
        )

    def _tool_notices(self, state: Mapping[str, Any], runtime, *, reached: bool):
        return _collect_budget_notices(
            state,
            runtime,
            entries=self._tool_entries(state),
            warning_calls=self.warning_calls,
            unit="tool_calls",
            prefix="tool_call_limit",
            scope=self.scope,
            graph_key=self.graph_key,
            writer=self.writer,
            reached=reached,
        )

    def before_model(self, state, runtime):
        if self._is_exhausted(state):
            latches, _ = self._tool_notices(state, runtime, reached=True)
            return {"runtime_budget_latches": latches, "runtime_budget_wrapup": True}
        if self._is_approaching(state):
            latches, _ = self._tool_notices(state, runtime, reached=False)
            return {"runtime_budget_latches": latches, "runtime_budget_wrapup": True}
        return None

    def _delivery_request(self, request: ModelRequest) -> ModelRequest:
        if self._is_exhausted(request.state):
            return add_wrapup_instruction(
                disable_tool_calls(request), TOOL_WRAPUP_INSTRUCTION
            )
        if self._is_approaching(request.state):
            return add_wrapup_instruction(request, TOOL_APPROACHING_INSTRUCTION)
        if request.state.get("runtime_budget_wrapup"):
            return add_wrapup_instruction(request)
        return request

    def wrap_model_call(self, request, handler):
        return handler(self._delivery_request(request))

    async def awrap_model_call(self, request, handler):
        return await handler(self._delivery_request(request))

    @hook_config(can_jump_to=["end"])
    def after_model(self, state, runtime):
        prior_exhausted = self._is_exhausted(state)
        last_ai = next(
            (
                msg
                for msg in reversed(state.get("messages", []))
                if isinstance(msg, AIMessage)
            ),
            None,
        )
        if (
            prior_exhausted
            and last_ai is not None
            and getattr(last_ai, "tool_calls", None)
        ):
            latches, notices = self._tool_notices(state, runtime, reached=True)
            return {
                "jump_to": "end",
                "runtime_budget_latches": latches,
                "messages": [
                    AIMessage(
                        id=last_ai.id,
                        content="工具调用额度已耗尽；收尾响应仍请求工具，已拒绝执行。本次任务尚未完成。",
                        additional_kwargs={"runtime_budget_notice": notices[0]}
                        if notices
                        else {},
                    )
                ],
            }
        update = super().after_model(state, runtime)
        if update is None:
            return None
        if update.get("messages"):
            update["messages"] = [
                msg.model_copy(
                    update={
                        "content": "工具调用已达本轮上限，该次调用未执行；请立即停止扩查并基于已有证据输出最终简体中文总结。"
                    }
                )
                if isinstance(msg, ToolMessage)
                else msg
                for msg in update["messages"]
            ]
        merged = {**state, **update}
        if self._is_exhausted(merged) or self._is_approaching(merged):
            update["runtime_budget_wrapup"] = True
        return update

    @hook_config(can_jump_to=["end"])
    async def aafter_model(self, state, runtime):
        return self.after_model(state, runtime)


__all__ = [
    "ExecutionBudgetMiddleware",
    "ExecutionBudgetState",
    "GraphBudgetState",
    "SoftToolCallBudgetMiddleware",
    "TOOL_APPROACHING_INSTRUCTION",
    "TOOL_WRAPUP_INSTRUCTION",
    "ToolBudgetState",
    "add_wrapup_instruction",
    "build_budget_notice",
    "check_graph_budget",
    "emit_budget_notice",
]

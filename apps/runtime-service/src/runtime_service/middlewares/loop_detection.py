"""Bounded, checkpointed protection against consecutive identical read batches."""

from __future__ import annotations

import hashlib
import json
import math
import os
from collections.abc import Iterable
from typing import Annotated, Any, NotRequired
from uuid import uuid4

from langchain.agents.middleware import AgentMiddleware, AgentState
from langchain.agents.middleware.types import PrivateStateAttr
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.config import get_config

from runtime_service.errors import RuntimeExecutionError
from runtime_service.middlewares.conversation_offloading import (
    is_conversation_maintenance,
)
from runtime_service.middlewares.execution_budget import (
    add_wrapup_instruction,
    build_budget_notice,
    emit_budget_notice,
)
from runtime_service.observability.diagnostics import log_diagnostic
from runtime_service.observability.langfuse import record_diagnostic_event

READ_TOOLS = frozenset(
    {"ls", "read_file", "glob", "grep", "read_reference", "github_query"}
)
WARN_THRESHOLD = 3
HARD_LIMIT = 5
MAX_MESSAGES = 64
MAX_CALLS = 32
MAX_TEXT = 65536
MAX_BATCH_TEXT = 262144


class LoopDetectionState(AgentState):
    runtime_loop_state: NotRequired[Annotated[dict[str, Any], PrivateStateAttr]]


def loop_detection_enabled() -> bool:
    value = os.getenv("AGENT_LOOP_DETECTION_ENABLED", "0")
    if value not in {"0", "1"}:
        raise ValueError("AGENT_LOOP_DETECTION_ENABLED must be 0 or 1")
    return value == "1"


def loop_observation_enabled() -> bool:
    value = os.getenv("AGENT_LOOP_OBSERVATION_ENABLED", "0")
    if value not in {"0", "1"}:
        raise ValueError("AGENT_LOOP_OBSERVATION_ENABLED must be 0 or 1")
    return value == "1"


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode(errors="surrogatepass")).hexdigest()


def _message_id(message) -> str | None:
    return _hash(message.id) if isinstance(message.id, str) and message.id else None


def _json_signature(args: dict) -> str | None:
    pending, visited = [(args, 0)], 0
    while pending:
        value, depth = pending.pop()
        visited += 1
        if visited > 1024 or depth > 16:
            return None
        if isinstance(value, dict):
            if len(value) > 1024 or any(type(key) is not str for key in value):
                return None
            pending.extend((item, depth + 1) for item in value.values())
        elif isinstance(value, list):
            if len(value) > 1024:
                return None
            pending.extend((item, depth + 1) for item in value)
        elif type(value) not in (str, int, float, bool, type(None)) or (
            type(value) is float and not math.isfinite(value)
        ):
            return None
        elif isinstance(value, str) and len(value) > 16384:
            return None
    try:
        encoded = json.dumps(
            args, sort_keys=True, allow_nan=False, separators=(",", ":")
        )
        return _hash(encoded) if len(encoded) <= 16384 else None
    except (ValueError, TypeError, OverflowError):
        return None


def _result_text(message: ToolMessage) -> str | None:
    content = message.content
    if (
        not isinstance(content, str)
        or len(content) > MAX_TEXT
        or message.artifact is not None
        or message.additional_kwargs.get("lc_evicted_to")
        or message.additional_kwargs.get("_runtime_tool_call_repaired")
        or any(
            marker in content
            for marker in (
                "Tool result too large, the result of this tool call ",
                "[Output was truncated",
                "[results truncated",
                "Note: the search stopped early",
            )
        )
    ):
        return None
    return content


# Only inspect the tail: missing or oversized evidence must not cause a hard stop.
def _completed_batch(messages, observed_tools) -> tuple[str, str] | None:
    results = {}
    ai = None
    for message in reversed(messages[-MAX_MESSAGES:]):
        if isinstance(message, ToolMessage):
            if message.tool_call_id in results or len(results) >= MAX_CALLS:
                return None
            results[message.tool_call_id] = message
        elif isinstance(message, AIMessage):
            ai = message
            break
        else:
            return None
    if ai is None or ai.invalid_tool_calls or not 0 < len(ai.tool_calls) <= MAX_CALLS:
        return None
    cursor = _message_id(ai)
    ids = [call.get("id") for call in ai.tool_calls]
    if not cursor or len(set(ids)) != len(ids) or set(ids) != set(results):
        return None
    rows, text_size = [], 0
    for call in ai.tool_calls:
        name, args = call.get("name"), call.get("args")
        if name not in observed_tools or not isinstance(args, dict):
            return None
        args = {"offset": 0, "limit": 100, **args} if name == "read_file" else args
        args_hash = _json_signature(args)
        result = results[call["id"]]
        text = _result_text(result)
        if (
            args_hash is None
            or text is None
            or result.status not in {"success", "error"}
        ):
            return None
        if result.name is not None and result.name != name:
            return None
        text_size += len(text)
        if text_size > MAX_BATCH_TEXT:
            return None
        rows.append((name, args_hash, result.status, _hash(text)))
    return cursor, _hash(json.dumps(sorted(rows), separators=(",", ":")))


def _last_user(messages) -> str | None:
    return next(
        (
            _message_id(message)
            for message in reversed(messages[-MAX_MESSAGES:])
            if isinstance(message, HumanMessage)
            and message.additional_kwargs.get("lc_source") != "summarization"
        ),
        None,
    )


def _graph_namespace(config) -> str:
    namespace = str((config.get("configurable") or {}).get("checkpoint_ns", ""))
    return namespace.rpartition("|")[0]


def _latest_completed_error_batch(
    messages,
) -> tuple[str, str | None, bool] | None:
    """Inspect the latest completed batch for consecutive tool-error tracking.

    Returns `(cursor, single_error_tool_name, all_errors)` or `None` when incomplete.
    """

    results: dict[str, ToolMessage] = {}
    ai = None
    for message in reversed(messages[-MAX_MESSAGES:]):
        if isinstance(message, ToolMessage):
            if message.tool_call_id in results or len(results) >= MAX_CALLS:
                return None
            results[message.tool_call_id] = message
        elif isinstance(message, AIMessage):
            ai = message
            break
        else:
            return None
    if ai is None or ai.invalid_tool_calls or not 0 < len(ai.tool_calls) <= MAX_CALLS:
        return None
    cursor = _message_id(ai)
    ids = [call.get("id") for call in ai.tool_calls]
    if not cursor or len(set(ids)) != len(ids) or set(ids) != set(results):
        return None
    error_names: list[str] = []
    for call in ai.tool_calls:
        result = results[call["id"]]
        if result.status == "error":
            error_names.append(str(call.get("name") or result.name or "tool"))
        else:
            return cursor, None, False
    unique_names = set(error_names)
    single_tool = next(iter(unique_names)) if len(unique_names) == 1 else None
    return cursor, single_tool, True


class LoopDetectionMiddleware(AgentMiddleware):
    state_schema = LoopDetectionState

    def __init__(
        self,
        tool_names,
        *,
        observed_tools: Iterable[str] | None = None,
        scope="primary",
        graph_key="agent",
        metadata=None,
        observe_only=False,
        consecutive_error_warn: int | None = None,
        consecutive_error_hard: int | None = None,
    ):
        allowed = READ_TOOLS if observed_tools is None else frozenset(observed_tools)
        self.observed_tools = allowed.intersection(tool_names)
        self.scope = scope
        self.graph_key = graph_key
        self.metadata = dict(metadata or {})
        self.observe_only = observe_only
        if consecutive_error_warn is not None and (
            type(consecutive_error_warn) is not int or consecutive_error_warn < 1
        ):
            raise ValueError("consecutive_error_warn must be a positive integer")
        if consecutive_error_hard is not None and (
            type(consecutive_error_hard) is not int or consecutive_error_hard < 1
        ):
            raise ValueError("consecutive_error_hard must be a positive integer")
        if (
            consecutive_error_warn is not None
            and consecutive_error_hard is not None
            and consecutive_error_hard < consecutive_error_warn
        ):
            raise ValueError("consecutive_error_hard must be >= consecutive_error_warn")
        self.consecutive_error_warn = consecutive_error_warn
        self.consecutive_error_hard = consecutive_error_hard

    def _owner(self, runtime, config) -> str | None:
        info = runtime.execution_info
        run_id = (getattr(info, "run_id", None) if info else None) or (
            config.get("metadata") or {}
        ).get("run_id")
        return (
            _hash(f"{run_id}:{self.graph_key}:{_graph_namespace(config)}")
            if run_id
            else None
        )

    def before_agent(self, state, runtime):
        if is_conversation_maintenance(runtime):
            return None
        owner = self._owner(runtime, get_config())
        previous = state.get("runtime_loop_state", {})
        if owner is not None and previous.get("owner") == owner:
            return None
        messages = state.get("messages", [])
        completed = _completed_batch(messages, self.observed_tools)
        marker = {
            "owner": owner or _hash(uuid4().hex),
            "cursor": completed[0]
            if completed
            else _message_id(messages[-1])
            if messages
            else None,
            "user": _last_user(messages),
            "signature": None,
            "sequence": None,
            "repetitions": 0,
            "error_cursor": completed[0]
            if completed
            else _message_id(messages[-1])
            if messages
            else None,
            "error_tool": None,
            "tool_error_count": 0,
            "total_error_count": 0,
        }
        if self.observe_only:
            marker.update(eligible_batches=0, ineligible_batches=0, signals=0)
            self._observe("runtime.loop.observation.started", marker, get_config())
        return {"runtime_loop_state": marker}

    async def abefore_agent(self, state, runtime):
        return self.before_agent(state, runtime)

    def _observe(self, event, marker, config, **fields):
        try:
            payload = {
                **self.metadata,
                "run_id": (config.get("metadata") or {}).get("run_id"),
                "scope": self.scope,
                "observation_id": marker["owner"],
                "event_id": _hash(
                    f"{marker['owner']}:{event}:{fields.get('content_hash', '')}"
                ),
                "detector_version": "1",
                "signal_source": "rule",
                **fields,
            }
            log_diagnostic(event, payload)
            record_diagnostic_event(event, payload)
        except Exception:
            pass

    def after_agent(self, state, runtime):
        if self.observe_only and not is_conversation_maintenance(runtime):
            marker = state.get("runtime_loop_state", {})
            if marker:
                self._observe(
                    "runtime.loop.observation.completed",
                    marker,
                    get_config(),
                    **{
                        key: marker.get(key, 0)
                        for key in ("eligible_batches", "ineligible_batches", "signals")
                    },
                )

    async def aafter_agent(self, state, runtime):
        return self.after_agent(state, runtime)

    def _transition(self, marker, runtime, config):
        repetitions = marker["repetitions"]
        if self.observe_only:
            fields = {
                "code": "tool_alternation_suspected"
                if marker.get("alternating")
                else "tool_no_progress_suspected",
                "repetitions": repetitions,
                "threshold": WARN_THRESHOLD,
                "outcome": "suspected",
                "confirmation_status": "suspected",
                "content_hash": _hash(f"{marker['owner']}:{marker['sequence']}"),
            }
            # Observation failures must not change model requests or execution outcomes.
            self._observe("runtime.loop.observation", marker, config, **fields)
            return
        code = (
            "tool_loop_reached"
            if repetitions == HARD_LIMIT
            else "tool_loop_approaching"
        )
        emit_budget_notice(
            build_budget_notice(
                code=code,
                budget_scope="run",
                unit="tool_rounds",
                scope=self.scope,
                graph_key=f"{self.graph_key}:{marker['sequence']}",
                limit=HARD_LIMIT,
                used=repetitions,
                remaining=HARD_LIMIT - repetitions,
            ),
            runtime,
        )
        fields = {
            **self.metadata,
            "run_id": (config.get("metadata") or {}).get("run_id"),
            "scope": self.scope,
            "namespace": _graph_namespace(config).split("|")
            if _graph_namespace(config)
            else [],
            "code": code,
            "repetitions": repetitions,
            "threshold": repetitions,
        }
        log_diagnostic("runtime.loop.transition", fields)
        try:
            record_diagnostic_event("runtime.loop.transition", fields)
        except Exception:
            pass

    def before_model(self, state, runtime):
        if is_conversation_maintenance(runtime):
            return None
        config = get_config()
        marker = dict(state.get("runtime_loop_state", {}))
        owner = self._owner(runtime, config)
        if not marker or owner is not None and marker.get("owner") != owner:
            return self.before_agent(state, runtime)
        messages = state.get("messages", [])
        user = _last_user(messages)
        if user is not None and user != marker.get("user"):
            marker.update(
                user=user,
                signature=None,
                sequence=None,
                repetitions=0,
                error_tool=None,
                tool_error_count=0,
                total_error_count=0,
            )
            if self.observe_only:
                marker.update(recent=[], alternating_signaled=False)
        batch = _completed_batch(messages, self.observed_tools)
        if batch is None:
            marker.update(signature=None, sequence=None, repetitions=0)
            if self.observe_only:
                marker.update(recent=[], alternating_signaled=False)
                cursor = _message_id(messages[-1]) if messages else None
                if (
                    messages
                    and isinstance(messages[-1], ToolMessage)
                    and cursor
                    and cursor != marker.get("ineligible_cursor")
                ):
                    marker["ineligible_batches"] = (
                        marker.get("ineligible_batches", 0) + 1
                    )
                    marker["ineligible_cursor"] = cursor
        elif batch[0] != marker.get("cursor"):
            cursor, signature = batch
            repeated = signature == marker.get("signature")
            marker.update(
                cursor=cursor,
                signature=signature,
                sequence=marker.get("sequence") if repeated else cursor,
                repetitions=marker["repetitions"] + 1 if repeated else 1,
            )
            if self.observe_only:
                marker["eligible_batches"] = marker.get("eligible_batches", 0) + 1
            if marker["repetitions"] in (
                {WARN_THRESHOLD} if self.observe_only else {WARN_THRESHOLD, HARD_LIMIT}
            ):
                if self.observe_only:
                    marker["signals"] = marker.get("signals", 0) + 1
                self._transition(marker, runtime, config)
            if self.observe_only:
                recent = [*marker.get("recent", []), signature][-6:]
                alternating = (
                    len(recent) == 6
                    and recent[0] != recent[1]
                    and recent == recent[:2] * 3
                )
                if alternating and not marker.get("alternating_signaled"):
                    marker["signals"] = marker.get("signals", 0) + 1
                    self._transition(
                        {**marker, "alternating": True, "repetitions": 3},
                        runtime,
                        config,
                    )
                marker.update(recent=recent, alternating_signaled=alternating)
        if (
            self.consecutive_error_warn is not None
            or self.consecutive_error_hard is not None
        ):
            err_batch = _latest_completed_error_batch(messages)
            if err_batch is not None and err_batch[0] != marker.get("error_cursor"):
                err_cursor, err_tool, all_errors = err_batch
                marker["error_cursor"] = err_cursor
                if all_errors:
                    prev_tool_count = marker.get("tool_error_count", 0)
                    prev_total_count = marker.get("total_error_count", 0)
                    new_total_count = prev_total_count + 1
                    if err_tool is not None:
                        new_tool_count = (
                            prev_tool_count + 1
                            if marker.get("error_tool") == err_tool
                            else 1
                        )
                    else:
                        new_tool_count = 0
                    marker["error_tool"] = err_tool
                    marker["tool_error_count"] = new_tool_count
                    marker["total_error_count"] = new_total_count
                    peak_errors = max(new_tool_count, new_total_count)
                    warn_at = self.consecutive_error_warn
                    hard_at = self.consecutive_error_hard
                    hit_warn = warn_at is not None and peak_errors == warn_at
                    hit_hard = hard_at is not None and peak_errors >= hard_at
                    if hit_warn or hit_hard:
                        if self.observe_only:
                            marker["signals"] = marker.get("signals", 0) + 1
                            self._observe(
                                "runtime.loop.observation",
                                marker,
                                config,
                                code="consecutive_tool_errors_suspected",
                                error_tool=err_tool,
                                consecutive_errors=peak_errors,
                                threshold=warn_at or hard_at,
                                outcome="suspected",
                                confirmation_status="suspected",
                                content_hash=_hash(
                                    f"{marker['owner']}:{err_cursor}:{err_tool}"
                                ),
                            )
                        else:
                            code = (
                                "tool_loop_reached"
                                if hit_hard
                                else "tool_loop_approaching"
                            )
                            limit_val = hard_at if hard_at is not None else warn_at
                            emit_budget_notice(
                                build_budget_notice(
                                    code=code,
                                    budget_scope="run",
                                    unit="tool_rounds",
                                    scope=self.scope,
                                    graph_key=f"{self.graph_key}:{err_cursor}",
                                    limit=limit_val,
                                    used=peak_errors,
                                    remaining=max(0, limit_val - peak_errors),
                                ),
                                runtime,
                            )
                            log_diagnostic(
                                "runtime.loop.transition",
                                {
                                    **self.metadata,
                                    "run_id": (config.get("metadata") or {}).get(
                                        "run_id"
                                    ),
                                    "scope": self.scope,
                                    "code": code,
                                    "error_tool": err_tool,
                                    "consecutive_errors": peak_errors,
                                    "threshold": peak_errors,
                                },
                            )
                else:
                    marker["error_tool"] = None
                    marker["tool_error_count"] = 0
                    marker["total_error_count"] = 0
        error_hard_hit = (
            self.consecutive_error_hard is not None
            and max(
                marker.get("tool_error_count", 0), marker.get("total_error_count", 0)
            )
            >= self.consecutive_error_hard
        )
        if not self.observe_only and (
            marker["repetitions"] >= HARD_LIMIT or error_hard_hit
        ):
            raise RuntimeExecutionError("runtime.loop.detected")
        return (
            {"runtime_loop_state": marker}
            if marker != state.get("runtime_loop_state")
            else None
        )

    async def abefore_model(self, state, runtime):
        return self.before_model(state, runtime)

    def _should_warn(self, request) -> bool:
        if self.observe_only:
            return False
        loop_state = request.state.get("runtime_loop_state", {})
        if loop_state.get("repetitions", 0) >= WARN_THRESHOLD:
            return True
        if self.consecutive_error_warn is not None:
            peak_errors = max(
                loop_state.get("tool_error_count", 0),
                loop_state.get("total_error_count", 0),
            )
            if peak_errors >= self.consecutive_error_warn:
                return True
        return False

    def wrap_model_call(self, request, handler):
        return handler(
            add_wrapup_instruction(request) if self._should_warn(request) else request
        )

    async def awrap_model_call(self, request, handler):
        return await handler(
            add_wrapup_instruction(request) if self._should_warn(request) else request
        )


__all__ = [
    "LoopDetectionMiddleware",
    "LoopDetectionState",
    "loop_detection_enabled",
    "loop_observation_enabled",
]

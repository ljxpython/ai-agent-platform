"""Platform assistant domain adapter for shared WorkingMemoryMiddleware."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Annotated, Any, NotRequired

from deepagents.graph import DeepAgentState
from langchain.agents.middleware.types import PrivateStateAttr
from langchain_core.messages import ToolMessage

from runtime_service.middlewares.working_memory import (
    WorkingMemoryMiddleware as _BaseWorkingMemoryMiddleware,
)
from runtime_service.middlewares.working_memory import (
    WorkingMemoryProfile,
    append_unique,
    compact_text,
    message_text,
)

_UUID_RE = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b",
    re.IGNORECASE,
)


class AssistantState(DeepAgentState):
    """Shared graph state preserving DeltaChannel plus persistent working memory."""

    assistant_working_memory: NotRequired[Annotated[dict[str, Any], PrivateStateAttr]]


def _extract_assistant_tool_fact(
    message: ToolMessage,
    facts: list[str],
    gaps: list[str],
    pinned: dict[str, list[str]],
) -> None:
    raw = message_text(message).strip()
    if not raw:
        return
    tool_name = getattr(message, "name", "") or "tool"
    if not raw.startswith("{"):
        if "assistant_" in raw or "ToolException" in raw or "错误" in raw:
            append_unique(gaps, f"{tool_name}: {compact_text(raw, 110)}", limit=4)
        return
    try:
        payload = json.loads(raw)
    except ValueError:
        return
    if not isinstance(payload, Mapping):
        return
    evidence_id = payload.get("evidence_id")
    ev_tag = (
        f"[证据:{evidence_id}]"
        if isinstance(evidence_id, str) and len(evidence_id) == 36
        else ""
    )
    scope = payload.get("scope")
    if isinstance(scope, Mapping):
        for key in ("project_id", "target_project_id"):
            val = scope.get(key)
            if isinstance(val, str) and _UUID_RE.fullmatch(val):
                append_unique(pinned.setdefault("project_id", []), val.lower(), limit=3)
    data = payload.get("data")
    if not isinstance(data, Mapping):
        return
    for key in ("thread_id", "run_id"):
        val = data.get(key)
        if isinstance(val, str) and _UUID_RE.fullmatch(val):
            append_unique(pinned.setdefault(key, []), val.lower(), limit=3)

    parts: list[str] = []
    if isinstance(data.get("run_status"), str):
        parts.append(f"run_status={data['run_status']}")
    if isinstance(data.get("match_status"), str):
        parts.append(f"match={data['match_status']}")
    if isinstance(data.get("availability"), str) and data["availability"] in {
        "unavailable",
        "disabled",
        "denied",
    }:
        reason = data.get("unavailable_reason") or data["availability"]
        append_unique(gaps, f"{tool_name} 资料状态={reason}", limit=4)
    model_errors = data.get("model_errors")
    if isinstance(model_errors, list) and model_errors:
        first = model_errors[0]
        if isinstance(first, Mapping):
            err_desc = "/".join(
                str(first[k])
                for k in ("code", "error_type", "error_stage")
                if first.get(k)
            )
            if err_desc:
                parts.append(f"model_error={err_desc}")
            if (
                isinstance(first.get("safe_error_summary"), str)
                and first["safe_error_summary"]
            ):
                parts.append(f"summary={compact_text(first['safe_error_summary'], 60)}")
    if parts:
        body = compact_text(", ".join(parts), 110)
        fact = (
            f"{tool_name} {ev_tag}: {body}".strip()
            if ev_tag
            else f"{tool_name}: {body}"
        )
        append_unique(facts, fact, limit=6)


ASSISTANT_MEMORY_PROFILE = WorkingMemoryProfile(
    state_key="assistant_working_memory",
    reset_markers=("故障诊断数据包", "错误现场上下文", "Diagnostic Packet"),
    fact_extractor=_extract_assistant_tool_fact,
)


class WorkingMemoryMiddleware(_BaseWorkingMemoryMiddleware):
    """Platform assistant working memory middleware bound to AssistantState."""

    def __init__(self) -> None:
        super().__init__(ASSISTANT_MEMORY_PROFILE, state_schema=AssistantState)

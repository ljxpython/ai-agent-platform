"""Working memory profile and combined state schema for dearflow_agent."""

from __future__ import annotations

import json
import re
from typing import Annotated, Any, NotRequired

from langchain.agents.middleware.types import PrivateStateAttr
from langchain_core.messages import ToolMessage

from runtime_service.middlewares.conversation_offloading import OffloadingState
from runtime_service.middlewares.working_memory import (
    WorkingMemoryMiddleware,
    WorkingMemoryProfile,
    append_unique,
    compact_text,
    message_text,
)

_DEARFLOW_LABELED_ID_RE = re.compile(
    r"\b(task_id|run_id|thread_id|artifact_id|job_id|pr_number|issue_number)"
    r"\s*[:=]\s*[\"']?([A-Za-z0-9_.:/#-]{2,64})[\"']?",
    re.IGNORECASE,
)
_WORKSPACE_PATH_RE = re.compile(r"(/workspace/[A-Za-z0-9_./-]+)")

_MAX_FACTS = 16
_MAX_FACT_CHARS = 180


class DearFlowAgentState(OffloadingState):
    """Combined DeepAgent + Offloading + Private working memory state for dearflow_agent."""

    working_memory: NotRequired[Annotated[dict[str, Any], PrivateStateAttr]]


def _extract_dearflow_facts(
    msg: ToolMessage,
    verified_facts: list[str],
    open_gaps: list[str],
    pinned_entities: dict[str, list[str]],
) -> None:
    tool_name = str(getattr(msg, "name", "") or "").strip()
    if not tool_name:
        return
    raw = message_text(msg)
    if not raw:
        return

    paths = pinned_entities.setdefault("paths", [])
    ids = pinned_entities.setdefault("ids", [])
    for match in _WORKSPACE_PATH_RE.findall(raw):
        cleaned = match.rstrip(".,;:)]}'\"")
        append_unique(paths, cleaned, limit=12)

    status = str(getattr(msg, "status", "") or "").lower()
    if status == "error":
        append_unique(
            open_gaps,
            f"error:{tool_name}: {compact_text(raw, _MAX_FACT_CHARS)}",
            limit=_MAX_FACTS,
        )
        return

    if tool_name in {"write_file", "edit_file"}:
        # FilesystemMiddleware returns concise confirmation containing the path.
        append_unique(
            verified_facts,
            f"{tool_name}: {compact_text(raw, _MAX_FACT_CHARS)}",
            limit=_MAX_FACTS,
        )
    elif tool_name in {
        "execute",
        "background_execute",
        "parse_document",
        "present_artifacts",
        "deploy_preview",
        "generate_image",
        "edit_image",
    }:
        summary = compact_text(raw, _MAX_FACT_CHARS)
        try:
            parsed = json.loads(raw)
        except Exception:
            parsed = None
        if isinstance(parsed, dict):
            task_id = parsed.get("task_id") or parsed.get("id")
            if isinstance(task_id, str) and task_id:
                append_unique(ids, task_id, limit=24)
            url = parsed.get("url") or parsed.get("preview_url")
            if isinstance(url, str) and url:
                append_unique(ids, url, limit=24)
            err = parsed.get("error")
            if err:
                summary = compact_text(f"error={err}", _MAX_FACT_CHARS)
        append_unique(verified_facts, f"{tool_name}: {summary}", limit=_MAX_FACTS)


DEARFLOW_MEMORY_PROFILE = WorkingMemoryProfile(
    state_key="working_memory",
    labeled_id_pattern=_DEARFLOW_LABELED_ID_RE,
    extra_patterns=(("paths", _WORKSPACE_PATH_RE),),
    reset_markers=(
        "new task",
        "start over",
        "新任务",
        "重新开始",
        "换个任务",
    ),
    fact_extractor=_extract_dearflow_facts,
    anchor_header="[Working Memory — Active Goal, Workspace Paths & Confirmed Facts]\n",
)


class DearFlowWorkingMemoryMiddleware(WorkingMemoryMiddleware):
    """Working memory anchoring tailored for dearflow_agent across offloading/summarization."""

    state_schema = DearFlowAgentState

    def __init__(self) -> None:
        super().__init__(DEARFLOW_MEMORY_PROFILE, state_schema=DearFlowAgentState)


__all__ = [
    "DEARFLOW_MEMORY_PROFILE",
    "DearFlowAgentState",
    "DearFlowWorkingMemoryMiddleware",
]

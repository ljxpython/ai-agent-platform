"""Enterprise office domain adapter for shared WorkingMemoryMiddleware."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Annotated, Any, NotRequired

from langchain.agents.middleware.types import PrivateStateAttr
from langchain_core.messages import ToolMessage

from runtime_service.middlewares.working_memory import (
    WorkingMemoryMiddleware as _BaseWorkingMemoryMiddleware,
)
from runtime_service.middlewares.working_memory import (
    WorkingMemoryProfile,
    WorkingMemoryState,
    append_unique,
    compact_text,
    message_text,
)

_OFFICE_ID_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("project_code", re.compile(r"\b(PRJ-[A-Z0-9-]+)\b", re.IGNORECASE)),
    ("task_code", re.compile(r"\b(TASK-[A-Z0-9-]+)\b", re.IGNORECASE)),
    ("approval_code", re.compile(r"\b(APR-[A-Z0-9-]+)\b", re.IGNORECASE)),
    ("meeting_code", re.compile(r"\b(MTG-[A-Z0-9-]+)\b", re.IGNORECASE)),
    ("employee_code", re.compile(r"\b(EMP-[A-Z0-9-]+)\b", re.IGNORECASE)),
    ("doc_code", re.compile(r"\b(DOC-[A-Z0-9-]+)\b", re.IGNORECASE)),
    ("target_date", re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")),
)


class OfficeAgentState(WorkingMemoryState):
    """Shared graph state preserving DeltaChannel plus office working memory."""

    office_working_memory: NotRequired[Annotated[dict[str, Any], PrivateStateAttr]]


def _extract_office_tool_fact(
    message: ToolMessage,
    facts: list[str],
    gaps: list[str],
    pinned: dict[str, list[str]],
) -> None:
    raw = message_text(message).strip()
    if not raw:
        return
    tool_name = getattr(message, "name", "") or "tool"
    for key, pattern in _OFFICE_ID_PATTERNS:
        for match in pattern.findall(raw):
            token = match.upper() if key != "target_date" else match
            append_unique(pinned.setdefault(key, []), token, limit=5)

    if not raw.startswith("{"):
        if "ToolException" in raw or "error" in raw.lower():
            append_unique(gaps, f"{tool_name}: {compact_text(raw, 110)}", limit=4)
        return
    try:
        payload = json.loads(raw)
    except ValueError:
        return
    if not isinstance(payload, Mapping):
        return

    status = payload.get("status")
    if status in {"no_hit", "unbound", "error", "ambiguous"}:
        append_unique(gaps, f"{tool_name}: status={status}", limit=4)
    elif isinstance(status, str):
        append_unique(facts, f"{tool_name}: status={status}", limit=6)


OFFICE_MEMORY_PROFILE = WorkingMemoryProfile(
    state_key="office_working_memory",
    extra_patterns=_OFFICE_ID_PATTERNS,
    fact_extractor=_extract_office_tool_fact,
)


class OfficeWorkingMemoryMiddleware(_BaseWorkingMemoryMiddleware):
    """Zero-LLM working memory anchor specialized for enterprise office workflows."""

    state_schema = OfficeAgentState

    def __init__(self) -> None:
        super().__init__(profile=OFFICE_MEMORY_PROFILE)

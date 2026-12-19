"""Enterprise office domain adapter for shared WorkingMemoryMiddleware."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Mapping, Sequence
from typing import Annotated, Any, NotRequired

from langchain.agents.middleware.types import PrivateStateAttr
from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)

from runtime_service.middlewares.turn_context import (
    inject_turn_context,
    is_real_human_message,
    is_turn_context_message,
)
from runtime_service.middlewares.working_memory import (
    WorkingMemoryMiddleware as _BaseWorkingMemoryMiddleware,
)
from runtime_service.middlewares.working_memory import (
    WorkingMemoryProfile,
    WorkingMemoryState,
    append_unique,
    compact_text,
    extract_working_memory,
    format_working_memory_anchor,
    message_text,
)

logger = logging.getLogger(__name__)
_SUMMARY_TRIGGER_TURNS = 16
_SUMMARY_KEEP_RECENT = 8
_SUMMARY_MAX_CHARS = 800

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


def merge_office_working_memory(
    messages: Sequence[BaseMessage],
    existing: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Deterministically extract & merge office entities and facts without LLM calls."""
    return extract_working_memory(list(messages), existing, OFFICE_MEMORY_PROFILE)


def _conversation_turns(messages: Sequence[BaseMessage]) -> list[BaseMessage]:
    turns: list[BaseMessage] = []
    for msg in messages:
        if not isinstance(msg, (HumanMessage, AIMessage)):
            continue
        if is_turn_context_message(msg):
            continue
        text = message_text(msg).strip()
        if not text:
            continue
        cls = HumanMessage if isinstance(msg, HumanMessage) else AIMessage
        turns.append(cls(content=text))
    return turns


def build_office_model_messages(
    system_msg: SystemMessage,
    history: Sequence[BaseMessage],
    *,
    user_query: str = "",
    summary: str = "",
    working_memory: Mapping[str, Any] | None = None,
    max_recent: int = _SUMMARY_KEEP_RECENT,
) -> list[BaseMessage]:
    """Assemble prompt keeping SystemMessage static and injecting turn context ephemerally."""
    turns = _conversation_turns(history)[-max_recent:]
    cleaned_query = (user_query or "").strip()
    if cleaned_query and (
        not turns or message_text(turns[-1]).strip() != cleaned_query
    ):
        turns.append(HumanMessage(content=cleaned_query))

    anchor_parts: list[str] = []
    if summary.strip():
        anchor_parts.append(f"[早期对话滚动摘要]\n{summary.strip()}")
    if working_memory:
        wm_text = format_working_memory_anchor(working_memory, OFFICE_MEMORY_PROFILE)
        if wm_text:
            anchor_parts.append(wm_text)

    if anchor_parts and any(is_real_human_message(m) for m in turns):
        turns = inject_turn_context(
            turns,
            "office_turn_context",
            "\n\n".join(anchor_parts),
        )
    return [system_msg, *turns]


async def maybe_roll_office_summary(
    flash_model: Any,
    messages: Sequence[BaseMessage],
    *,
    existing_summary: str = "",
    summarized_until: int = 0,
    trigger_turns: int = _SUMMARY_TRIGGER_TURNS,
    keep_recent: int = _SUMMARY_KEEP_RECENT,
) -> tuple[str, int]:
    """Incrementally summarize overflowed early turns when conversation grows long."""
    if flash_model is None:
        return existing_summary, summarized_until
    turns = _conversation_turns(messages)
    cutoff = len(turns) - keep_recent
    if (
        len(turns) <= trigger_turns
        or cutoff <= summarized_until
        or cutoff - summarized_until < 4
    ):
        return existing_summary, summarized_until

    slice_to_fold = turns[summarized_until:cutoff]
    transcript = "\n".join(
        f"{'用户' if isinstance(m, HumanMessage) else '助手'}: {compact_text(message_text(m), 300)}"
        for m in slice_to_fold
    )
    prompt_parts = [
        "请将以下企业办公对话历史压缩成一段简洁事实摘要（不超过 500 字），务必保留人名、工号/项目/审批单编号、已确认结论与待处理诉求，不编造："
    ]
    if existing_summary.strip():
        prompt_parts.append(f"已有早期摘要：\n{existing_summary.strip()}")
    prompt_parts.append(f"新增需合并对话：\n{transcript}")
    try:
        resp = await flash_model.ainvoke(
            [
                SystemMessage(content="你是对话上下文压缩助手，只输出纯文本摘要。"),
                HumanMessage(content="\n\n".join(prompt_parts)),
            ],
            config={"tags": ["nostream", "langsmith:nostream"]},
        )
        new_summary = compact_text(message_text(resp), _SUMMARY_MAX_CHARS)
        if new_summary:
            return new_summary, cutoff
    except Exception:
        logger.warning(
            "Office rolling summary failed; keeping existing window", exc_info=True
        )
    return existing_summary, summarized_until

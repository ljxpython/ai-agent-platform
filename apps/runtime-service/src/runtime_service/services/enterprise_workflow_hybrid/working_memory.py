"""Working memory anchoring, anaphora guard, and in-memory rolling summarization."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from langchain_core.messages import AnyMessage, HumanMessage, SystemMessage

from runtime_service.middlewares.working_memory import (
    WorkingMemoryProfile,
    extract_working_memory,
    message_text,
)
from runtime_service.runtime import with_internal_llm_tags
from runtime_service.runtime.model_caller import ResilientModelCaller
from runtime_service.services.enterprise_workflow_hybrid.prompts import SUMMARY_PROMPT

_ANAPHORA_MARKERS = (
    "刚才",
    "上面",
    "前面",
    "这个",
    "那个",
    "继续",
    "重新",
    "为什么",
    "怎么回事",
    "它",
    "他们",
    "她们",
)

HYBRID_MEMORY_PROFILE = WorkingMemoryProfile(
    extra_patterns=(
        ("employee_ids", re.compile(r"\bEMP-(?:[A-Z]+-)?\d+\b")),
        ("project_ids", re.compile(r"\bPRJ-[A-Z0-9-]+\b")),
        ("contract_ids", re.compile(r"\bCTR-[A-Z0-9-]+\b")),
        ("precedent_ids", re.compile(r"\bPREC-\d+-\d+\b")),
        ("redline_ids", re.compile(r"\bLAW-RED-\d+\b")),
        ("meeting_ids", re.compile(r"\bMTG-[A-Z0-9-]+\b")),
        ("ticket_ids", re.compile(r"\bTKT-[A-Z0-9-]+\b")),
        ("approval_ids", re.compile(r"\bAPP-[A-Z0-9-]+\b")),
    ),
    reset_markers=("新需求", "重新开始一个", "换个话题"),
)


def has_anaphoric_reference(query: str) -> bool:
    """Return True when the query references prior turn context and must bypass L0."""
    cleaned = query.strip()
    return any(marker in cleaned for marker in _ANAPHORA_MARKERS)


def refresh_working_memory(
    messages: Sequence[AnyMessage], existing: Mapping[str, Any] | None
) -> dict[str, Any]:
    """Extract regex-anchored entity IDs and verified facts without extra LLM calls."""
    return extract_working_memory(list(messages), existing, HYBRID_MEMORY_PROFILE)


def format_working_memory_block(
    working_memory: Mapping[str, Any] | None, rolling_summary: str | None
) -> str:
    """Format compact pinned anchors and rolling summary for Planner/Synthesizer prompts."""
    parts: list[str] = []
    if isinstance(working_memory, Mapping):
        goal = str(working_memory.get("original_goal") or "").strip()
        pinned = working_memory.get("pinned_entities") or {}
        if goal:
            parts.append(f"初始目标: {goal}")
        if isinstance(pinned, Mapping) and pinned:
            formatted = "; ".join(
                f"{k}={','.join(str(v) for v in vals[:4])}"
                for k, vals in pinned.items()
                if vals
            )
            if formatted:
                parts.append(f"关键实体锚点: {formatted}")
        facts = working_memory.get("verified_facts") or []
        if isinstance(facts, list) and facts:
            parts.append("已核实事实: " + " | ".join(str(f) for f in facts[-4:]))
    if rolling_summary and rolling_summary.strip():
        parts.append(f"历史滚动摘要: {rolling_summary.strip()}")
    return "\n".join(parts)


async def maybe_roll_summary(
    messages: Sequence[AnyMessage],
    existing_summary: str | None,
    flash_caller: ResilientModelCaller | None,
    *,
    trigger_messages: int = 14,
) -> str:
    """Compact older conversation messages in memory when exceeding trigger length."""
    current = (existing_summary or "").strip()
    if len(messages) <= trigger_messages or flash_caller is None:
        return current
    excerpt_lines = [
        f"{type(msg).__name__}: {message_text(msg)[:240]}"
        for msg in list(messages)[:-4]
    ]
    prompt = f"已有摘要：{current or '无'}\n\n待压缩对话片段：\n" + "\n".join(
        excerpt_lines[-12:]
    )
    try:
        outcome = await flash_caller.ainvoke_with_outcome(
            [SystemMessage(content=SUMMARY_PROMPT), HumanMessage(content=prompt)],
            config=with_internal_llm_tags(),
        )
        rolled = message_text(outcome.message).strip()
        return rolled[:360] if rolled else current
    except Exception:
        return current

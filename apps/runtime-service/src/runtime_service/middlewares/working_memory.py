"""Configurable deterministic working memory anchoring across unbounded turns."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Annotated, Any, NotRequired

from deepagents.graph import DeepAgentState
from langchain.agents.middleware import AgentMiddleware, ModelRequest
from langchain.agents.middleware.types import PrivateStateAttr
from langchain_core.messages import (
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)

_UUID_RE = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b",
    re.IGNORECASE,
)
_MAX_MEMORY_CHARS = 1500

FactExtractor = Callable[
    [ToolMessage, list[str], list[str], dict[str, list[str]]], None
]


class WorkingMemoryState(DeepAgentState):
    """Shared state preserving DeltaChannel plus persistent private working memory."""

    working_memory: NotRequired[Annotated[dict[str, Any], PrivateStateAttr]]


def message_text(message: BaseMessage) -> str:
    content = getattr(message, "content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                text = block.get("text")
                if isinstance(text, str):
                    parts.append(text)
            elif isinstance(block, str):
                parts.append(block)
        return "\n".join(parts)
    return str(content or "")


def compact_text(text: str, limit: int) -> str:
    cleaned = " ".join(text.split()).strip()
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: max(1, limit - 1)].rstrip() + "…"


def append_unique(target: list[str], value: str, *, limit: int) -> None:
    if not value:
        return
    if value in target:
        target.remove(value)
    target.append(value)
    if len(target) > limit:
        del target[: len(target) - limit]


@dataclass(frozen=True, slots=True)
class WorkingMemoryProfile:
    """Domain-specific entity & fact extraction rules for WorkingMemoryMiddleware."""

    state_key: str = "working_memory"
    labeled_id_pattern: re.Pattern[str] = field(
        default_factory=lambda: re.compile(
            r"(project_id|target_project_id|thread_id|target_thread_id|run_id|target_run_id|suite_id|baseline_run_id|model_id)"
            r"[\s:=`\"'\uFF1A]+([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})",
            re.IGNORECASE,
        )
    )
    extra_patterns: tuple[tuple[str, re.Pattern[str]], ...] = ()
    reset_markers: tuple[str, ...] = ()
    fact_extractor: FactExtractor | None = None
    anchor_header: str = "工作记忆锚点（持久保留用户最初目标与已核实标识；即使历史对话已折叠或摘要，回答仍须紧扣以下初始问题并沿用已核实事实，不得编造未列出的证据）：\n"


def _extract_entities(
    text: str, pinned: dict[str, list[str]], profile: WorkingMemoryProfile
) -> None:
    for raw_key, raw_uuid in profile.labeled_id_pattern.findall(text):
        key = raw_key.lower().removeprefix("target_")
        append_unique(pinned.setdefault(key, []), raw_uuid.lower(), limit=4)
    for bucket_name, pattern in profile.extra_patterns:
        for match in pattern.findall(text):
            val = match if isinstance(match, str) else next((x for x in match if x), "")
            if val:
                append_unique(pinned.setdefault(bucket_name, []), val.strip(), limit=5)
    if not any(pinned.values()):
        for raw_uuid in _UUID_RE.findall(text)[:3]:
            append_unique(pinned.setdefault("other_ids", []), raw_uuid.lower(), limit=3)


def extract_working_memory(
    messages: list[BaseMessage],
    existing: Mapping[str, Any] | None,
    profile: WorkingMemoryProfile,
) -> dict[str, Any]:
    """Build bounded structured working memory without any model call."""

    memory: dict[str, Any] = {
        "original_goal": (
            existing.get("original_goal", "") if isinstance(existing, Mapping) else ""
        ),
        "latest_user_intent": (
            existing.get("latest_user_intent", "")
            if isinstance(existing, Mapping)
            else ""
        ),
        "pinned_entities": {
            key: list(values[:5])
            for key, values in (
                existing.get("pinned_entities", {})
                if isinstance(existing, Mapping)
                and isinstance(existing.get("pinned_entities"), Mapping)
                else {}
            ).items()
            if isinstance(values, list)
        },
        "verified_facts": list(
            (existing.get("verified_facts") or [])[-6:]
            if isinstance(existing, Mapping)
            and isinstance(existing.get("verified_facts"), list)
            else []
        ),
        "open_gaps": list(
            (existing.get("open_gaps") or [])[-4:]
            if isinstance(existing, Mapping)
            and isinstance(existing.get("open_gaps"), list)
            else []
        ),
    }

    humans = [m for m in messages if isinstance(m, HumanMessage)]
    if humans:
        if not memory["original_goal"]:
            memory["original_goal"] = compact_text(message_text(humans[0]), 260)
        latest_text = message_text(humans[-1])
        memory["latest_user_intent"] = compact_text(latest_text, 220)
        if profile.reset_markers and any(
            marker in latest_text for marker in profile.reset_markers
        ):
            memory["original_goal"] = compact_text(latest_text, 260)
        for human in humans:
            _extract_entities(message_text(human), memory["pinned_entities"], profile)

    if profile.fact_extractor is not None:
        for message in messages:
            if isinstance(message, ToolMessage):
                profile.fact_extractor(
                    message,
                    memory["verified_facts"],
                    memory["open_gaps"],
                    memory["pinned_entities"],
                )

    return memory


def format_working_memory_anchor(
    memory: Mapping[str, Any], profile: WorkingMemoryProfile
) -> str:
    if not memory or not (
        memory.get("original_goal")
        or memory.get("pinned_entities")
        or memory.get("verified_facts")
    ):
        return ""
    payload = json.dumps(memory, ensure_ascii=False)
    if len(payload) > _MAX_MEMORY_CHARS:
        trimmed = {
            "original_goal": memory.get("original_goal", ""),
            "latest_user_intent": memory.get("latest_user_intent", ""),
            "pinned_entities": memory.get("pinned_entities", {}),
            "verified_facts": list(memory.get("verified_facts", []))[-3:],
            "open_gaps": list(memory.get("open_gaps", []))[-2:],
        }
        payload = json.dumps(trimmed, ensure_ascii=False)[:_MAX_MEMORY_CHARS]
    return profile.anchor_header + payload


class WorkingMemoryMiddleware(AgentMiddleware):
    """Maintain deterministic goal, entity, and fact anchors across turns."""

    state_schema = WorkingMemoryState

    def __init__(
        self,
        profile: WorkingMemoryProfile | None = None,
        *,
        state_schema: type[DeepAgentState] | None = None,
    ) -> None:
        super().__init__()
        self.profile = profile or WorkingMemoryProfile()
        if state_schema is not None:
            self.state_schema = state_schema

    def _refresh(self, state: Mapping[str, Any]) -> dict[str, Any]:
        messages = list(state.get("messages") or [])
        existing = state.get(self.profile.state_key)
        return {
            self.profile.state_key: extract_working_memory(
                messages, existing, self.profile
            )
        }

    def before_agent(self, state, runtime):
        return self._refresh(state)

    async def abefore_agent(self, state, runtime):
        return self._refresh(state)

    def after_model(self, state, runtime):
        return self._refresh(state)

    async def aafter_model(self, state, runtime):
        return self._refresh(state)

    def _inject(self, request: ModelRequest) -> ModelRequest:
        messages = list(request.messages or [])
        existing = request.state.get(self.profile.state_key)
        memory = extract_working_memory(messages, existing, self.profile)
        anchor = format_working_memory_anchor(memory, self.profile)
        if not anchor:
            return request
        content = (
            list(request.system_message.content_blocks)
            if request.system_message
            else []
        )
        content.append({"type": "text", "text": anchor})
        return request.override(system_message=SystemMessage(content=content))

    def wrap_model_call(self, request, handler):
        return handler(self._inject(request))

    async def awrap_model_call(self, request, handler):
        return await handler(self._inject(request))


__all__ = [
    "FactExtractor",
    "WorkingMemoryMiddleware",
    "WorkingMemoryProfile",
    "WorkingMemoryState",
    "append_unique",
    "compact_text",
    "extract_working_memory",
    "format_working_memory_anchor",
    "message_text",
]

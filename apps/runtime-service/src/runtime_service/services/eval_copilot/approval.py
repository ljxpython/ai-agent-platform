"""HITL policy and working memory configuration for eval_copilot."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Annotated, Any, NotRequired

from deepagents.graph import DeepAgentState
from langchain.agents.middleware import HumanInTheLoopMiddleware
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

_CASE_KEY_RE = re.compile(r"case_key[:=\s`\"'\uFF1A]+([a-zA-Z0-9_.-]{1,128})")
_SUITE_CTX_RE = re.compile(r"\[上下文关联ID[:：\s]+([a-zA-Z0-9_-]{4,64})\]")


class EvalCopilotState(DeepAgentState):
    """Shared state for eval_copilot preserving DeltaChannel."""

    copilot_working_memory: NotRequired[Annotated[dict[str, Any], PrivateStateAttr]]


def _extract_copilot_tool_fact(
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
        return
    try:
        payload = json.loads(raw)
    except ValueError:
        return
    if not isinstance(payload, Mapping):
        return
    if payload.get("ok") is False and payload.get("error"):
        append_unique(
            gaps, f"{tool_name}: {compact_text(str(payload['error']), 90)}", limit=4
        )
        return
    if isinstance(payload.get("suite_id"), str):
        append_unique(pinned.setdefault("suite_id", []), payload["suite_id"], limit=3)
    if isinstance(payload.get("id"), str) and tool_name == "launch_trial_run":
        append_unique(pinned.setdefault("trial_run_id", []), payload["id"], limit=3)
        append_unique(facts, f"已发起试跑 run_id={payload['id']}", limit=6)
    if tool_name == "validate_case":
        valid = payload.get("valid")
        if valid is False and isinstance(payload.get("errors"), list):
            errs = ",".join(str(e) for e in payload["errors"][:3])
            append_unique(
                gaps, f"validate_case 校验未通过: {compact_text(errs, 90)}", limit=4
            )
        elif valid is True:
            append_unique(facts, "validate_case 校验通过", limit=6)
    if tool_name in {
        "create_new_eval_cases",
        "update_existing_eval_cases",
    } and payload.get("suite_id"):
        count = payload.get("created") or payload.get("updated") or payload.get("saved")
        append_unique(
            facts,
            f"{tool_name} 已落库 suite={payload['suite_id']} count={count}",
            limit=6,
        )
    if tool_name == "get_run_progress_and_evidence" and payload.get("status"):
        append_unique(
            facts,
            f"试跑状态 status={payload.get('status')} run_id={payload.get('run_id', '')}",
            limit=6,
        )


COPILOT_MEMORY_PROFILE = WorkingMemoryProfile(
    state_key="copilot_working_memory",
    extra_patterns=(
        ("suite_id", _SUITE_CTX_RE),
        ("case_key", _CASE_KEY_RE),
    ),
    fact_extractor=_extract_copilot_tool_fact,
    anchor_header=(
        "出题工作记忆锚点（持久保留初始出题需求、目标评测集/用例及已校验试跑事实；即使对话历史已被压缩，后续修改与试跑仍须紧扣以下上下文）：\n"
    ),
)


class CopilotWorkingMemoryMiddleware(_BaseWorkingMemoryMiddleware):
    """Working memory middleware bound to EvalCopilotState."""

    def __init__(self) -> None:
        super().__init__(COPILOT_MEMORY_PROFILE, state_schema=EvalCopilotState)


def _build_hitl_middleware() -> HumanInTheLoopMiddleware:
    return HumanInTheLoopMiddleware(
        interrupt_on={
            "create_new_eval_cases": {
                "allowed_decisions": ["approve", "edit", "reject"],
                "description": "此操作将向指定题库新增评测用例草稿。请在下方核对或调整目标题库与用例后决定是否写入。",
            },
            "update_existing_eval_cases": {
                "allowed_decisions": ["approve", "edit", "reject"],
                "description": "此操作将修改/覆写题库已有用例（或批量 >=5 题写入草稿）。请确认是否允许保存。",
            },
            "launch_trial_run": {
                "allowed_decisions": ["approve", "edit", "reject"],
                "description": "此操作将自动发布试跑快照版本并在隔离靶场拉起真实定向试跑（限 <=5 题、单并发，会调用模型并计费）。请在下方确认或修改执行项目、Agent 与模型后允许执行。",
            },
            "cancel_external_eval_run": {
                "allowed_decisions": ["approve", "reject"],
                "description": "此操作将终止非本对话发起的评测任务，请核对 Run ID 后决定是否终止。",
            },
        }
    )

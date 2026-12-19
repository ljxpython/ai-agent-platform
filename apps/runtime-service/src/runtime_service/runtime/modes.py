"""Shared execution modes and model reasoning controls across Runtime graphs."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from runtime_service.errors import RuntimeResolutionError

ModeName = Literal["flash", "standard", "pro", "ultra"]


@dataclass(frozen=True)
class AgentMode:
    name: ModeName
    planning: bool
    delegation: bool
    reasoning_effort: str | None
    model_limit: int
    tool_limit: int


MODES: dict[ModeName, AgentMode] = {
    "flash": AgentMode("flash", False, False, None, 24, 50),
    "standard": AgentMode("standard", False, False, None, 50, 100),
    "pro": AgentMode("pro", True, True, "medium", 100, 200),
    "ultra": AgentMode("ultra", True, True, "high", 200, 500),
}


def resolve_mode(value: str | None) -> AgentMode:
    if value is not None and value not in MODES:
        raise RuntimeResolutionError("runtime.context.invalid_value", "execution_mode")
    return MODES[value or "standard"]


def _apply_extra_body(model, applied: dict[str, object]):
    return model.model_copy(
        update={"extra_body": {**(getattr(model, "extra_body", None) or {}), **applied}}
    ), {"reasoning": applied}


def apply_reasoning(model, mode: AgentMode):
    """Only set parameters for explicitly verified provider/model families."""
    from langchain_deepseek import ChatDeepSeek
    from langchain_openai import ChatOpenAI

    if not isinstance(model, (ChatDeepSeek, ChatOpenAI)):
        return model, {
            "reasoning": "model_default",
            "reason": "model_reasoning_control_not_supported",
        }

    name = str(
        getattr(model, "model_name", None) or getattr(model, "model", "")
    ).lower()
    disable = mode.name in {"flash", "standard"}

    if name.startswith("deepseek-v4"):
        applied: dict[str, object] = {
            "thinking": {"type": "disabled" if disable else "enabled"}
        }
        if not disable and mode.reasoning_effort:
            applied["reasoning_effort"] = mode.reasoning_effort
        return _apply_extra_body(model, applied)

    if name.startswith("glm-5"):
        applied = {"thinking": {"type": "disabled" if disable else "enabled"}}
        return _apply_extra_body(model, applied)

    if name.startswith("qwen3"):
        applied = {"enable_thinking": not disable}
        return _apply_extra_body(model, applied)

    return model, {
        "reasoning": "model_default",
        "reason": "model_reasoning_control_not_supported",
    }


__all__ = ["AgentMode", "MODES", "ModeName", "apply_reasoning", "resolve_mode"]

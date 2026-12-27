"""Stable error projection preserving valid codes, types, and stages."""

from langchain.agents.middleware.model_call_limit import ModelCallLimitExceededError
from langchain.agents.middleware.tool_call_limit import ToolCallLimitExceededError
from langgraph.errors import GraphRecursionError

from runtime_service.error_redaction import (
    valid_error_code,
    valid_error_stage,
    valid_error_type,
)
from runtime_service.errors import WORKSPACE_ERROR_CODES, RuntimeErrorBase
from runtime_service.observability.errors import MODEL_ERROR_CODES, is_control_flow

MODEL_FAILURE_CODES = frozenset(
    {
        "runtime.model.retry_exhausted",
        "runtime.model.retry_budget_exceeded",
        "runtime.model.stream_interrupted",
        "runtime.model.provider_rejected",
        "runtime.model.fallback_incompatible",
        "runtime.gateway_budget.exhausted",
        "runtime.gateway_budget.unverifiable",
    }
)


def project_terminal_outcome(exc: BaseException) -> dict[str, str | None]:
    if is_control_flow(exc):
        return {}
    err_type = valid_error_type(type(exc).__name__)
    stage = valid_error_stage(getattr(exc, "stage", None))
    for kind, code in (
        (GraphRecursionError, "runtime_graph_step_limit_reached"),
        (ModelCallLimitExceededError, "runtime_model_call_limit_reached"),
        (ToolCallLimitExceededError, "runtime_tool_call_limit_reached"),
    ):
        if isinstance(exc, kind):
            return {
                "reason_code": code,
                "model_error_code": None,
                "error_type": err_type,
                "stage": stage,
            }
    raw_code = getattr(exc, "code", None)
    code = valid_error_code(raw_code)
    if code in WORKSPACE_ERROR_CODES or code in MODEL_FAILURE_CODES:
        model = getattr(exc, "model_error_code", None)
        return {
            "reason_code": code,
            "model_error_code": model if model in MODEL_ERROR_CODES else None,
            "error_type": err_type,
            "stage": stage,
        }
    if isinstance(exc, RuntimeErrorBase):
        model = getattr(exc, "model_error_code", None)
        if code in MODEL_ERROR_CODES:
            return {
                "reason_code": "runtime_execution_failed",
                "model_error_code": code,
                "error_type": err_type,
                "stage": stage,
            }
        return {
            "reason_code": code or "runtime_execution_failed",
            "model_error_code": model if model in MODEL_ERROR_CODES else None,
            "error_type": err_type,
            "stage": stage,
        }
    return {
        "reason_code": "runtime_execution_failed",
        "model_error_code": None,
        "error_type": err_type,
        "stage": stage,
    }

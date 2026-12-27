"""Stable Runtime errors without sensitive payloads."""

from __future__ import annotations

from typing import Any


def http_error_detail(
    code: str,
    message: str,
    *,
    safe_public: bool = True,
    error_type: str | None = None,
    stage: str | None = None,
    retryable: bool | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "code": code,
        "message": message,
        "safe_public": bool(safe_public),
    }
    if error_type:
        payload["error_type"] = error_type
    if stage:
        payload["stage"] = stage
    if retryable is not None:
        payload["retryable"] = bool(retryable)
    return payload


class RuntimeHttpError(RuntimeError):
    """Self-describing HTTP error logged and serialized centrally by webapp.py."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        *,
        safe_public: bool = True,
        error_type: str | None = None,
        stage: str | None = None,
        retryable: bool | None = None,
    ) -> None:
        self.status_code = status_code
        self.code = code
        self.message = message
        self.safe_public = safe_public
        self.error_type = error_type
        self.stage = stage
        self.retryable = retryable
        super().__init__(f"{code}: {message}" if message else code)


class RuntimeErrorBase(ValueError):
    """Base error carrying only a stable code and optional safe metadata."""

    def __init__(
        self,
        code: str,
        field: str | None = None,
        *,
        message: str | None = None,
        stage: str | None = None,
        safe_public: bool = False,
    ) -> None:
        self.code = code
        self.field = field
        self.model_error_code: str | None = None
        self.public_message = message
        self.stage = stage
        self.safe_public = safe_public
        display = message or (f"{code}: {field}" if field else code)
        super().__init__(display)


class RuntimeResolutionError(RuntimeErrorBase):
    """Invalid Runtime contract or policy decision."""


class RuntimeAuthError(RuntimeErrorBase):
    """Invalid or unverifiable Runtime Delegation token."""


class RuntimeExecutionError(RuntimeErrorBase):
    """Confirmed execution failure; Worker must not requeue it as infrastructure failure."""


class TokenBudgetExceededError(RuntimeExecutionError):
    """A new operation was refused after the native Run token cap."""

    def __init__(self) -> None:
        super().__init__("runtime.token_budget.exhausted")


class TokenBudgetUnverifiableError(RuntimeExecutionError):
    """A new operation was refused because usage cannot be verified."""

    def __init__(self) -> None:
        super().__init__("runtime.token_budget.unverifiable")


class RuntimePrivacyError(RuntimeExecutionError):
    """Privacy guard failure; raw model input must never be retried or sent."""


class RuntimeWorkspaceError(RuntimeError):
    """Must escape filesystem tools' ValueError-to-parameter-error handling."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class BackgroundTaskNotStarted(RuntimeWorkspaceError):
    """Expected start restriction after a successful lookup found no submission."""


class WorkspaceExecutionNotStarted(RuntimeWorkspaceError):
    """A trusted Node receipt confirms rejection before container creation."""


WORKSPACE_ERROR_CODES = frozenset(
    {
        "runtime.workspace.unavailable",
        "runtime.workspace.execution_unavailable",
        "runtime.workspace.backend_invalid",
        "runtime.workspace.image_invalid",
        "runtime.workspace.execution_outcome_unknown",
    }
)

PLAN_ERROR_CODES = frozenset(
    {
        "runtime.plan.tool_denied",
        "runtime.plan.batch_invalid",
        "runtime.plan.tool_invalid",
        "runtime.plan.tools_unavailable",
        "runtime.plan.state_invalid",
        "runtime.plan.execution_missing",
        "runtime.plan.content_invalid",
        "runtime.plan.response_invalid",
        "runtime.plan.unsupported",
    }
)


def workspace_error_code(error: BaseException | None) -> str | None:
    if isinstance(error, RuntimeWorkspaceError) and error.code in WORKSPACE_ERROR_CODES:
        return error.code
    return None


def plan_error_code(error: BaseException | None) -> str | None:
    if isinstance(error, RuntimeResolutionError) and error.code in PLAN_ERROR_CODES:
        return error.code
    return None

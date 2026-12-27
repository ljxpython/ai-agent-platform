from __future__ import annotations

import json
import logging
import math
import re
from collections.abc import Mapping
from typing import Any

import httpx
import langgraph_sdk

from platform_api.core.errors import PlatformApiError, UpstreamServiceError
from platform_api.core.errors.payload import safe_error_headers, safe_validation_details
from platform_api.core.errors.redaction import (
    redact_error_text,
    sanitize_public_message,
    valid_error_code,
    valid_error_stage,
    valid_error_type,
    valid_trace_id,
)
from platform_api.core.runtime_contract import is_runtime_history_file_path

logger = logging.getLogger(__name__)

FORWARDED_HEADER_KEYS = ("x-request-id",)

# Only semantic copy overrides remain here; valid Runtime error codes pass through openly.
_PUBLIC_MESSAGES = {
    "invalid_usage_analytics_query": "Invalid usage query; reduce the range or correct the filters",
    "usage_aggregate_range_exceeded": "Usage total exceeds the numeric limit; select a smaller range",
    "runtime.privacy.redaction_failed": "隐私保护处理失败，本次模型请求未发送。",
    "memory_storage_unavailable": "Memory storage unavailable",
    "stop_storage_unavailable": "Stop storage unavailable",
    "background_task_storage_unavailable": "Background task unavailable",
    "background_task_control_unavailable": "Background task unavailable",
    "workspace_directory_changed": "Directory changed",
    "cursor_expired": "Event cursor expired",
    "thread_active_run_conflict": "Thread already has an active run",
    "run_start_in_progress": "Run start is in progress",
    "idempotency_key_conflict": "Idempotency key conflict",
    "runtime.tool.not_allowed": "Tool access denied",
}


_THREAD_PATH_RE = re.compile(
    r"/threads/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})", re.I
)
_SAFE_LOG_DISALLOWED_RE = re.compile(
    r"(?i)http://|https://|sk-|bearer|secret|password|token"
)


def _safe_log_summary(value: Any) -> str:
    redacted = redact_error_text(value, max_length=200)
    if not redacted:
        return ""
    cleaned = redacted.replace("[", "(").replace("]", ")")
    cleaned = _SAFE_LOG_DISALLOWED_RE.sub("redacted", cleaned)
    cleaned = re.sub(r"[^A-Za-z0-9 _.,:;()/+-]+", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:200]


def _current_correlation_context() -> tuple[str | None, str | None, str | None]:
    try:
        from platform_api.core.context import get_current_request_context

        ctx = get_current_request_context()
        if ctx and ctx.request:
            project_id = ctx.project.project_id if ctx.project else None
            return ctx.request.request_id, ctx.request.trace_id, project_id
    except RuntimeError:
        pass
    return None, None, None


def _log_upstream_error(
    *,
    status_code: int | None,
    upstream_path: str | None,
    upstream_code: Any,
    public_code: str,
    upstream_error_type: str | None = None,
    upstream_stage: str | None = None,
    upstream_trace_id: str | None = None,
    raw_summary: Any = None,
) -> None:
    req_id, trace_id, project_id = _current_correlation_context()
    clean_path = (
        upstream_path.split("?", 1)[0] if isinstance(upstream_path, str) else None
    )
    thread_match = _THREAD_PATH_RE.search(clean_path or "")
    level_name = "error" if (status_code is None or status_code >= 500) else "warning"
    log_fn = logger.error if level_name == "error" else logger.warning
    record: dict[str, Any] = {
        "service": "platform-api",
        "level": level_name,
        "event": "runtime.upstream_error",
        "code": public_code,
    }
    if project_id:
        record["project_id"] = project_id
    if trace_id or upstream_trace_id:
        record["trace_id"] = trace_id or upstream_trace_id
    if req_id:
        record["request_id"] = req_id
    if thread_match:
        record["thread_id"] = thread_match.group(1)
    if status_code is not None:
        record["status_code"] = status_code
    clean_upstream_code = valid_error_code(upstream_code)
    if clean_upstream_code:
        record["error_code"] = clean_upstream_code
    if upstream_error_type:
        record["error_type"] = upstream_error_type
    if upstream_stage:
        record["error_stage"] = upstream_stage
    summary = _safe_log_summary(raw_summary)
    if summary:
        record["safe_error_summary"] = summary
    log_fn("%s", json.dumps(record, ensure_ascii=False, separators=(",", ":")))


def _log_transport_error(
    exc: BaseException,
    *,
    public_code: str,
    upstream_path: str | None = None,
) -> None:
    req = getattr(exc, "request", None)
    url = getattr(req, "url", None)
    path = upstream_path or (getattr(url, "path", None) if url is not None else None)
    _log_upstream_error(
        status_code=None,
        upstream_path=path,
        upstream_code=public_code,
        public_code=public_code,
        upstream_error_type=valid_error_type(type(exc).__name__),
        upstream_stage="http.transport",
        raw_summary=exc,
    )


def build_forward_headers(
    headers: Mapping[str, str | None],
    *,
    request_id: str | None = None,
) -> dict[str, str]:
    return {"x-request-id": request_id} if request_id else {}


def get_langgraph_client(
    *,
    base_url: str,
    api_key: str | None = None,
    forwarded_headers: Mapping[str, str] | None = None,
    timeout_seconds: float | None = None,
) -> Any:
    return langgraph_sdk.get_client(
        url=base_url,
        api_key=api_key if api_key else None,
        headers=dict(forwarded_headers or {}),
        timeout=timeout_seconds,
    )


# Closed exception type whitelist removed: valid Python identifiers pass through openly.

_BUDGET_EXECUTION_ERRORS = {
    "GatewayBudgetExceededError": (
        "runtime_gateway_budget_exhausted",
        "预算已用尽，后续模型调用已停止。",
    ),
    "GatewayBudgetUnverifiableError": (
        "runtime_gateway_budget_unverifiable",
        "预算账务无法确认，后续模型调用已停止。",
    ),
    "GraphRecursionError": (
        "runtime_graph_step_limit_reached",
        "Graph step limit reached",
    ),
    "ModelCallLimitExceededError": (
        "runtime_model_call_limit_reached",
        "Model call limit reached",
    ),
    "ToolCallLimitExceededError": (
        "runtime_tool_call_limit_reached",
        "Tool call limit reached",
    ),
    "RunTimedOut": ("runtime_run_timeout", "Run time limit reached"),
    "TokenBudgetExceededError": (
        "runtime_token_budget_exhausted",
        "本次执行因 Token 额度停止，任务可能未完成。",
    ),
    "TokenBudgetUnverifiableError": (
        "runtime_token_budget_unverifiable",
        "用量无法确认，本次执行已停止新增工作。",
    ),
}

_TOKEN_BUDGET_ERRORS = {
    "runtime.gateway_budget.exhausted": "GatewayBudgetExceededError",
    "runtime.gateway_budget.unverifiable": "GatewayBudgetUnverifiableError",
    "runtime_gateway_budget_exhausted": "GatewayBudgetExceededError",
    "runtime_gateway_budget_unverifiable": "GatewayBudgetUnverifiableError",
    "runtime.token_budget.exhausted": "TokenBudgetExceededError",
    "runtime.token_budget.unverifiable": "TokenBudgetUnverifiableError",
    "runtime_token_budget_exhausted": "TokenBudgetExceededError",
    "runtime_token_budget_unverifiable": "TokenBudgetUnverifiableError",
}

_WORKSPACE_EXECUTION_MESSAGES = {
    "runtime.workspace.unavailable": "工作区暂不可用，本次运行已停止。",
    "runtime.workspace.execution_unavailable": "执行环境暂不可用，本次运行已停止。",
    "runtime.workspace.backend_invalid": "工作区执行配置不可用。",
    "runtime.workspace.image_invalid": "工作区执行配置不可用。",
    "runtime.workspace.execution_outcome_unknown": (
        "命令执行结果尚不确定，本次运行已停止，请先核对工作区结果。"
    ),
}

_PLAN_EXECUTION_MESSAGES = {
    "runtime.plan.tool_denied": "规划期间不可执行此工具。",
    "runtime.plan.batch_invalid": "计划工具必须单独执行。",
    "runtime.plan.tool_invalid": "计划工具配置不可用。",
    "runtime.plan.tools_unavailable": "计划工具不可用，本次运行已停止。",
    "runtime.plan.state_invalid": "计划状态不可用，请重新核对当前计划。",
    "runtime.plan.execution_missing": "计划执行标识不可用。",
    "runtime.plan.content_invalid": "计划正文不符合格式或大小限制。",
    "runtime.plan.response_invalid": "计划审批回复无效。",
    "runtime.plan.unsupported": "当前智能体不支持规划模式。",
}

_MODEL_EXECUTION_CODES = frozenset(
    {
        "runtime.model.retry_exhausted",
        "runtime.model.retry_budget_exceeded",
        "runtime.model.stream_interrupted",
        "runtime.model.provider_rejected",
        "runtime.model.fallback_incompatible",
    }
)

_LOOP_EXECUTION_CODE = "runtime.loop.detected"
_LOOP_EXECUTION_MESSAGE = "检测到工具重复调用，本次运行已停止，请调整任务后继续。"

_PRIVACY_CODE = "runtime.privacy.redaction_failed"


def _privacy_execution_error(value: Any) -> dict[str, str] | str | None:
    if isinstance(value, str):
        return value if value == _PRIVACY_CODE else None
    if not isinstance(value, dict):
        return None
    if (
        value.get("type") == "RuntimePrivacyError"
        and value.get("message") == _PRIVACY_CODE
        and value.get("code", _PRIVACY_CODE) == _PRIVACY_CODE
    ) or (
        set(value) <= {"type", "code", "message"}
        and value.get("type", "RuntimePrivacyError") == "RuntimePrivacyError"
        and value.get("code") == _PRIVACY_CODE
        and value.get("message") == _PUBLIC_MESSAGES[_PRIVACY_CODE]
    ):
        return {
            "code": _PRIVACY_CODE,
            "message": _PUBLIC_MESSAGES[_PRIVACY_CODE],
            "type": "RuntimePrivacyError",
        }
    return None


def project_budget_notice(value: Any) -> dict[str, Any] | None:
    if (
        not isinstance(value, dict)
        or type(value.get("version")) is not int
        or value.get("version") != 1
        or value.get("type") != "runtime_budget_notice"
    ):
        return None
    for key, maximum in (("run_id", 128), ("notice_id", 256)):
        item = value.get(key)
        if (
            not isinstance(item, str)
            or not 0 < len(item) <= maximum
            or any(c in item for c in ("\n", "\r", "/", "\\"))
        ):
            return None
    if value.get("scope") not in ("primary", "subagent"):
        return None
    combinations = {
        "model_call_limit_approaching": ("model_calls", ("run", "thread")),
        "model_call_limit_reached": ("model_calls", ("run", "thread")),
        "graph_step_limit_approaching": ("graph_supersteps", ("graph",)),
        "wrapup_started": ("seconds", ("run",)),
        "token_budget_approaching": ("tokens_total", ("run",)),
        "token_budget_exhausted": ("tokens_total", ("run",)),
        "token_budget_unverifiable": ("tokens_total", ("run",)),
        "tool_loop_approaching": ("tool_rounds", ("run",)),
        "tool_loop_reached": ("tool_rounds", ("run",)),
    }
    combination = (
        combinations.get(value.get("code"))
        if isinstance(value.get("code"), str)
        else None
    )
    if (
        combination is None
        or value.get("unit") != combination[0]
        or value.get("budget_scope") not in combination[1]
    ):
        return None
    for key in ("limit", "used", "remaining"):
        item = value.get(key)
        if item is None:
            continue
        if (
            type(item) not in (int, float)
            or item < 0
            or item > 9007199254740991
            or not math.isfinite(item)
            or (combination[0] != "seconds" and type(item) is not int)
        ):
            return None
    if combination[0] == "tokens_total":
        limit, used, remaining = (
            value.get(key) for key in ("limit", "used", "remaining")
        )
        if value.get("scope") != "primary" or type(limit) is not int or limit <= 0:
            return None
        if value["code"] == "token_budget_unverifiable":
            if remaining is not None:
                return None
        elif (
            type(used) is not int
            or type(remaining) is not int
            or remaining != max(0, limit - used)
            or value["code"] == "token_budget_approaching"
            and not (limit * 4 + 4) // 5 <= used < limit
        ):
            return None
    elif combination[0] == "tool_rounds":
        used = 3 if value["code"] == "tool_loop_approaching" else 5
        if (value.get("limit"), value.get("used"), value.get("remaining")) != (
            5,
            used,
            5 - used,
        ):
            return None
    return {
        key: value.get(key)
        for key in (
            "version",
            "type",
            "notice_id",
            "run_id",
            "scope",
            "budget_scope",
            "code",
            "limit",
            "used",
            "remaining",
            "unit",
        )
    }


def project_execution_error(value: Any) -> Any:
    """Preserve SDK error shapes while discarding exception bodies and stacks."""
    if value is None:
        return None
    privacy = _privacy_execution_error(value)
    if privacy is not None:
        return privacy
    if not isinstance(value, dict):
        if isinstance(value, str):
            if value == _LOOP_EXECUTION_CODE:
                return value
            if value in _TOKEN_BUDGET_ERRORS:
                kind = _TOKEN_BUDGET_ERRORS[value]
                code, message = _BUDGET_EXECUTION_ERRORS[kind]
                return {"code": code, "message": message, "type": kind}
            if value in _PLAN_EXECUTION_MESSAGES:
                return {"code": value, "message": _PLAN_EXECUTION_MESSAGES[value]}
            if (
                value in _WORKSPACE_EXECUTION_MESSAGES
                or value in _MODEL_EXECUTION_CODES
            ):
                return value
            if "CANARY" not in value:
                if "GraphRecursionError" in value or "Recursion limit of" in value:
                    code, message = _BUDGET_EXECUTION_ERRORS["GraphRecursionError"]
                    return {
                        "message": message,
                        "code": code,
                        "type": "GraphRecursionError",
                    }
                if (
                    "ModelCallLimitExceededError" in value
                    or "Model call limit" in value
                ):
                    code, message = _BUDGET_EXECUTION_ERRORS[
                        "ModelCallLimitExceededError"
                    ]
                    return {
                        "message": message,
                        "code": code,
                        "type": "ModelCallLimitExceededError",
                    }
                if "ToolCallLimitExceededError" in value or "Tool call limit" in value:
                    code, message = _BUDGET_EXECUTION_ERRORS[
                        "ToolCallLimitExceededError"
                    ]
                    return {
                        "message": message,
                        "code": code,
                        "type": "ToolCallLimitExceededError",
                    }
                if "RunTimedOut" in value or "Run time limit" in value:
                    code, message = _BUDGET_EXECUTION_ERRORS["RunTimedOut"]
                    return {"message": message, "code": code, "type": "RunTimedOut"}
        return "Runtime execution failed"

    loop_error_type = value.get("type") or value.get("error")
    if (
        loop_error_type == "RuntimeExecutionError"
        and value.get("code", value.get("message")) == _LOOP_EXECUTION_CODE
    ) or (
        value.get("code") == _LOOP_EXECUTION_CODE
        and value.get("message") == _LOOP_EXECUTION_MESSAGE
        and set(value) <= {"code", "message"}
    ):
        return {
            "code": _LOOP_EXECUTION_CODE,
            "message": _LOOP_EXECUTION_MESSAGE,
            **{
                key: "RuntimeExecutionError"
                for key in ("type", "error")
                if key in value
            },
        }

    plan_code = value.get("code") or value.get("message")
    if (
        isinstance(plan_code, str)
        and plan_code in _PLAN_EXECUTION_MESSAGES
        and (
            value.get("type") == "RuntimeResolutionError"
            or set(value) <= {"code", "message"}
        )
    ):
        return {"code": plan_code, "message": _PLAN_EXECUTION_MESSAGES[plan_code]}
    if (
        isinstance(value.get("message"), str)
        and value["message"] in _MODEL_EXECUTION_CODES
        and (
            isinstance(value.get("type"), str)
            and value["type"] in {"RuntimeResolutionError", "RuntimeExecutionError"}
            or set(value) <= {"code", "message"}
        )
    ):
        return {
            "message": value["message"],
            **({"code": value["message"]} if "code" in value else {}),
            **({"type": value["type"]} if "type" in value else {}),
        }
    code = value.get("code")
    if isinstance(code, str) and code in _TOKEN_BUDGET_ERRORS:
        kind = _TOKEN_BUDGET_ERRORS[code]
        code, message = _BUDGET_EXECUTION_ERRORS[kind]
        return {"code": code, "message": message, "type": kind}
    if value.get("type") == "RuntimeWorkspaceError":
        code = code if isinstance(code, str) else value.get("message")
    elif (
        isinstance(code, str)
        and code in _WORKSPACE_EXECUTION_MESSAGES
        and value.get("message") == _WORKSPACE_EXECUTION_MESSAGES[code]
        and set(value) <= {"code", "message"}
    ):
        pass
    else:
        code = None
    known_workspace = isinstance(code, str) and code in _WORKSPACE_EXECUTION_MESSAGES
    if known_workspace:
        result = {
            "message": _WORKSPACE_EXECUTION_MESSAGES[code],
            "code": code,
        }
    else:
        raw_code = value.get("code")
        code_ok = valid_error_code(raw_code)
        safe_public = type(value.get("safe_public")) is bool and value["safe_public"]
        public_msg = (
            sanitize_public_message(value.get("message")) if safe_public else None
        )
        result = {
            "message": public_msg or "Runtime execution failed",
            "code": code_ok or "runtime_execution_failed",
        }
        error_type = value.get("type") or value.get("error")
        if isinstance(error_type, str):
            if error_type in _BUDGET_EXECUTION_ERRORS:
                code, message = _BUDGET_EXECUTION_ERRORS[error_type]
                result = {"message": message, "code": code}
            elif (
                "GraphRecursionError" in error_type
                or "Recursion limit of" in error_type
            ):
                code, message = _BUDGET_EXECUTION_ERRORS["GraphRecursionError"]
                result = {"message": message, "code": code}
            elif (
                "ModelCallLimitExceededError" in error_type
                or "Model call limit" in error_type
            ):
                code, message = _BUDGET_EXECUTION_ERRORS["ModelCallLimitExceededError"]
                result = {"message": message, "code": code}
            elif (
                "ToolCallLimitExceededError" in error_type
                or "Tool call limit" in error_type
            ):
                code, message = _BUDGET_EXECUTION_ERRORS["ToolCallLimitExceededError"]
                result = {"message": message, "code": code}
            elif "RunTimedOut" in error_type:
                code, message = _BUDGET_EXECUTION_ERRORS["RunTimedOut"]
                result = {"message": message, "code": code}
        stage = valid_error_stage(value.get("stage"))
        if stage:
            result["stage"] = stage
        if not public_msg and result.get("code") == "runtime_execution_failed":
            _log_upstream_error(
                status_code=None,
                upstream_path=None,
                upstream_code=raw_code,
                public_code=result["code"],
                upstream_error_type=valid_error_type(error_type),
                upstream_stage=stage,
                raw_summary=value.get("message") or error_type,
            )
    for key in ("type", "error"):
        if key in value:
            result[key] = valid_error_type(value[key]) or "RuntimeError"
    return result


def redact_execution_fields(value: Any) -> Any:
    if not isinstance(value, dict):
        return value
    return {
        key: project_execution_error(item) if key == "error" else item
        for key, item in value.items()
        if key not in {"stack", "traceback", "body", "provider_response"}
    }


def redact_runtime_private_fields(
    value: Any,
    *,
    _resource: bool = True,
    _execution_errors: bool = True,
    _planning_state: bool = True,
) -> Any:
    if isinstance(value, dict):
        if _planning_state and "runtime_plan" in value:
            from platform_api.modules.runtime_gateway.application.planning import (
                project_agent_plan,
            )

            plan = project_agent_plan(value["runtime_plan"])
            value = {key: item for key, item in value.items() if key != "runtime_plan"}
            if plan is not None:
                value["agent_plan"] = plan
        if value.get("type") == "runtime_budget_notice":
            return project_budget_notice(value)
        if value.get("type") == "conversation_offloading":
            return _offloading_status(value)
        if (
            _execution_errors
            and value.get("error") is not None
            and (
                value.get("event") in ("lifecycle", "failed")
                or "thread_id" in value
                and "status" in value
                or {"id", "name", "result", "interrupts"}.issubset(value)
            )
        ):
            error = value["error"]
            privacy = _privacy_execution_error(error)
            projected = project_execution_error(error)
            safe_error: Any = (
                privacy if privacy is not None else "runtime.execution_failed"
            )
            if privacy is None:
                if isinstance(projected, dict) and projected.get("code") in {
                    "runtime_gateway_budget_exhausted",
                    "runtime_gateway_budget_unverifiable",
                    "runtime_token_budget_exhausted",
                    "runtime_token_budget_unverifiable",
                }:
                    safe_error = projected
                elif isinstance(error, str) and error in _MODEL_EXECUTION_CODES:
                    safe_error = error
                elif (
                    isinstance(error, dict)
                    and isinstance(error.get("message"), str)
                    and error["message"] in _MODEL_EXECUTION_CODES
                ):
                    safe_error = project_execution_error(error)
                elif isinstance(error, dict):
                    if isinstance(projected, dict):
                        safe_error = {
                            k: v
                            for k, v in projected.items()
                            if k in {"code", "message", "type", "error", "stage"}
                        }
                    else:
                        safe_error = {"message": "runtime.execution_failed"}
                    category = valid_error_type(error.get("type"))
                    if category:
                        safe_error["type"] = category
            if projected == _LOOP_EXECUTION_CODE or (
                isinstance(projected, dict)
                and projected.get("code") == _LOOP_EXECUTION_CODE
            ):
                safe_error = projected
            value = {**value, "error": safe_error}

        # CompositeBackend removes route prefixes from checkpoint file keys.
        result = {
            key: {
                path: data
                for path, data in item.items()
                if not is_runtime_history_file_path(path)
            }
            if key == "files" and isinstance(item, dict)
            else item
            for key, item in value.items()
        }
        if "runtime_budget_notice" in result:
            notice = project_budget_notice(result["runtime_budget_notice"])
            if notice is not None and notice["code"] == "model_call_limit_reached":
                result["runtime_budget_notice"] = notice
            else:
                result.pop("runtime_budget_notice")
        if _resource and "thread_id" in result and "error" in result:
            result["error"] = project_execution_error(result["error"])
        if (
            _resource
            and isinstance(result.get("tasks"), list)
            and any(key in result for key in ("values", "checkpoint", "next"))
        ):
            result["tasks"] = [
                redact_execution_fields(task) for task in result["tasks"]
            ]
        public = {
            key: _offloading_status(item)
            if key == "conversation_offloading" and type(item) is not bool
            else redact_runtime_private_fields(
                item,
                _resource=_resource
                and result.get("type") != "tool"
                and key
                not in {
                    "values",
                    "messages",
                    "input",
                    "output",
                    "metadata",
                    "args",
                    "content",
                    "artifact",
                    "result",
                },
                _execution_errors=_execution_errors
                and key not in {"content", "artifact", "metadata", "values", "result"},
                _planning_state=_planning_state
                and key
                not in {"messages", "content", "artifact", "args", "additional_kwargs"},
            )
            for key, item in result.items()
            if not (
                str(key).startswith("_runtime_")
                or _planning_state
                and key in {"plan_execution_id", "plan_bootstrap_required"}
                or key
                in {
                    "callback_context",
                    "runtime_resource_bindings",
                    "__graphharbor_thread_metadata",
                    "origin_ref",
                    "runtime_context_token",
                    "__graphharbor_runtime_context",
                    "pii_redaction",
                    "pii_config",
                    "pii_token_secret",
                    "pii_scope",
                    "pii_detectors",
                    "__graphharbor_run_budget",
                    "runtime_model_ref",
                    "runtime_message_claim",
                    "authorization_ref",
                    "dear_skill_snapshot",
                    "dear_memory_source",
                    "_summarization_event",
                    "_summarization_session_id",
                    "remaining_steps",
                    "runtime_budget_latches",
                    "runtime_budget_wrapup",
                    "runtime_wrapup_start",
                    "runtime_wrapup_started",
                    "thread_model_call_count",
                    "run_model_call_count",
                    "thread_tool_call_count",
                    "run_tool_call_count",
                    "_platform_model_resilience",
                    "model_resilience",
                    "fallback_model_id",
                    "fallback_connection",
                    "resilience_version",
                    "runtime_prepare",
                    "token_budget",
                    "token_budget_policy",
                    "token_budget_stop_code",
                    "runtime_loop_state",
                    "platform_background_completion",
                    "evaluation_target",
                }
            )
        }
        if _planning_state:
            from platform_api.modules.runtime_gateway.application.planning import (
                mark_plan_review,
            )

            return mark_plan_review(public)
        return public
    if isinstance(value, list):
        return [
            redact_runtime_private_fields(
                item,
                _resource=_resource,
                _execution_errors=_execution_errors,
                _planning_state=_planning_state,
            )
            for item in value
        ]
    return value


def _offloading_status(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) or value.get("type") != "conversation_offloading":
        return {}
    if value.get("status") not in (
        "started",
        "completed",
        "skipped",
        "failed",
    ) or value.get("trigger") not in ("automatic", "manual"):
        return {}
    result = {
        "type": "conversation_offloading",
        "status": value["status"],
        "trigger": value["trigger"],
    }
    for key in ("operation_id", "run_id"):
        item = value.get(key)
        if isinstance(item, str) and 0 < len(item) <= 128:
            result[key] = item
    if type(value.get("history_saved")) is bool:
        result["history_saved"] = value["history_saved"]
    if value.get("reason_code") in (
        "nothing_to_offload",
        "cancelled",
        "summary_timeout",
        "run_failed",
        "history_save_failed",
        "media_save_failed",
        "input_budget_exceeded",
        "summary_input_budget_exceeded",
    ):
        result["reason_code"] = value["reason_code"]
    return result


def create_runtime_upstream_error(
    *,
    status_code: int,
    detail: Any,
    fallback_code: str,
    upstream_path: str | None = None,
    headers: Mapping[str, str] | None = None,
) -> UpstreamServiceError:
    selected: Mapping[str, Any] | None = None
    if isinstance(detail, Mapping):
        for candidate in (detail.get("error"), detail.get("detail"), detail):
            if not isinstance(candidate, Mapping):
                continue
            if candidate.get("code") is not None or (
                isinstance(candidate.get("message"), str)
                and bool(candidate["message"].strip())
            ):
                selected = candidate
                break
    raw_code = (
        selected.get("code")
        if selected is not None
        else detail
        if isinstance(detail, str)
        else None
    )
    valid_code = valid_error_code(raw_code)
    safe_public = bool(
        selected is not None
        and type(selected.get("safe_public")) is bool
        and selected["safe_public"]
    )
    raw_message = selected.get("message") if selected is not None else None
    public_message = sanitize_public_message(raw_message) if safe_public else None
    upstream_error_type = (
        valid_error_type(selected.get("error_type") or selected.get("type"))
        if selected is not None
        else None
    )
    upstream_stage = valid_error_stage(selected.get("stage")) if selected else None
    retryable = (
        selected.get("retryable")
        if (selected is not None and type(selected.get("retryable")) is bool)
        else None
    )
    upstream_trace_id = (
        valid_trace_id(headers.get("x-trace-id")) if headers is not None else None
    )

    if status_code == 401:
        public_status, code, message = (
            502,
            "runtime_delegation_rejected",
            "Runtime authentication failed",
        )
    elif status_code >= 500:
        public_status = 502
        code = valid_code or "langgraph_upstream_request_failed"
        message = (
            _PUBLIC_MESSAGES.get(code) or public_message or "Runtime request failed"
        )
    elif valid_code is not None:
        public_status, code = status_code, valid_code
        message = (
            _PUBLIC_MESSAGES.get(code)
            or public_message
            or {
                403: "Permission denied",
                422: "Validation failed",
                429: "Runtime request rate limited",
            }.get(status_code, code.replace("_", " ").capitalize())
        )
    else:
        public_status = status_code
        code, message = {
            403: ("forbidden", "Permission denied"),
            422: ("validation_failed", "Validation failed"),
            429: ("langgraph_upstream_rate_limited", "Runtime request rate limited"),
        }.get(status_code, (fallback_code, "Runtime request failed"))

    if status_code >= 500 or not safe_public or valid_code is None:
        _log_upstream_error(
            status_code=status_code,
            upstream_path=upstream_path,
            upstream_code=raw_code,
            public_code=code,
            upstream_error_type=upstream_error_type,
            upstream_stage=upstream_stage,
            upstream_trace_id=upstream_trace_id,
            raw_summary=raw_message if raw_message is not None else detail,
        )

    extra: dict[str, Any] = {}
    if upstream_error_type:
        extra["upstream_error_type"] = upstream_error_type
    if upstream_stage:
        extra["upstream_stage"] = upstream_stage
    if upstream_trace_id:
        extra["upstream_trace_id"] = upstream_trace_id
    if retryable is not None:
        extra["retryable"] = retryable
    if code == "cursor_expired" and isinstance(detail, Mapping):
        candidates = (selected.get("extra") if selected else None, selected, detail)
        recovery = None
        for candidate in candidates:
            if isinstance(candidate, Mapping):
                nested = candidate.get("upstream_detail")
                value = (
                    nested.get("recovery")
                    if isinstance(nested, Mapping)
                    else candidate.get("recovery")
                )
                if value == "thread_snapshot":
                    recovery = value
                    break
        if recovery:
            extra["upstream_detail"] = {"recovery": recovery}
    raw_details = (
        detail
        if isinstance(detail, list)
        else (detail.get("detail") if isinstance(detail, Mapping) else None)
    )
    details = (
        safe_validation_details(raw_details)
        if status_code == 422 and isinstance(raw_details, list)
        else []
    )
    return UpstreamServiceError(
        upstream="langgraph",
        upstream_status_code=status_code,
        code=code,
        status_code=public_status,
        message=message,
        details=details,
        extra=extra,
        headers=safe_error_headers(public_status, headers, platform=False),
    )


def raise_runtime_upstream_error(
    exc: Exception, *, fallback_detail: str, upstream_path: str | None = None
) -> None:
    if isinstance(exc, (PlatformApiError, UpstreamServiceError)):
        raise exc

    req = getattr(exc, "request", None)
    url = getattr(req, "url", None)
    derived_path = upstream_path or (
        getattr(url, "path", None) if url is not None else None
    )

    if isinstance(exc, httpx.TimeoutException):
        _log_transport_error(
            exc,
            public_code="langgraph_upstream_timeout",
            upstream_path=derived_path,
        )
        raise UpstreamServiceError(
            upstream="langgraph",
            status_code=504,
            code="langgraph_upstream_timeout",
            message="LangGraph upstream timed out",
            extra={"upstream_error_type": valid_error_type(type(exc).__name__)},
        ) from exc

    response = getattr(exc, "response", None)
    status_code = getattr(response, "status_code", None)
    if isinstance(status_code, int):
        try:
            detail: Any = response.json()
        except (ValueError, TypeError):
            detail = getattr(response, "text", None) or fallback_detail
        raise create_runtime_upstream_error(
            status_code=status_code,
            detail=detail,
            fallback_code=fallback_detail,
            upstream_path=derived_path,
            headers=getattr(response, "headers", None),
        ) from exc

    _log_transport_error(
        exc,
        public_code="langgraph_upstream_unavailable",
        upstream_path=derived_path,
    )
    raise UpstreamServiceError(
        upstream="langgraph",
        status_code=502,
        code="langgraph_upstream_unavailable",
        message="LangGraph upstream is unavailable",
        extra={"upstream_error_type": valid_error_type(type(exc).__name__)},
    ) from exc

"""Safe local diagnostic events and deterministic Run-to-trace association."""

from __future__ import annotations

import hashlib
import json
import logging
import math
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from runtime_service.errors import WORKSPACE_ERROR_CODES
from runtime_service.runtime.auth import VerifiedDelegation

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


def _ensure_diagnostic_handler() -> None:
    """Attach a StreamHandler only when no root INFO handler is configured (e.g. structlog worker)."""
    root_handlers = logging.getLogger().handlers
    if any(handler.level <= logging.INFO for handler in root_handlers):
        return
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setLevel(logging.INFO)
        logger.addHandler(handler)


_FIELDS = frozenset(
    {
        "graph_id",
        "run_id",
        "thread_id",
        "tenant_id",
        "project_id",
        "request_id",
        "platform_trace_id",
        "model_id",
        "callback_run_id",
        "model_call_id",
        "scope",
        "namespace",
        "code",
        "error_type",
        "provider_status",
        "error_stage",
        "safe_error_summary",
        "duration_ms",
        "outcome",
        "error_code",
        "phase",
        "ordinal",
        "started_at",
        "ended_at",
        "factory_id",
        "budget_scope",
        "limit",
        "used",
        "remaining",
        "component",
        "unit",
        "role",
        "attempts",
        "backend",
        "command_state",
        "retry_wait_ms",
        "plan_id",
        "revision",
        "content_hash",
        "actor_id",
        "decision",
        "repetitions",
        "threshold",
        "event_id",
        "observation_id",
        "detector_version",
        "signal_source",
        "confirmation_status",
        "eligible_batches",
        "ineligible_batches",
        "signals",
        "context_management_enabled",
        "loop_detection_enabled",
        "loop_observation_enabled",
        "token_budget_enabled",
        "token_budget_exit_behavior",
        "model_circuit_breaker_enabled",
        "tool_cache_enabled",
        "gateway_budget_enabled",
        "usage_enabled",
        "state_size_warn_bytes",
    }
)


def uuid_string(value: Any) -> str | None:
    try:
        return str(UUID(str(value))) if value is not None else None
    except (ValueError, TypeError, AttributeError):
        return None


def diagnostic_metadata(
    config: Mapping[str, Any], graph_id: str, facts: VerifiedDelegation
) -> dict[str, Any]:
    metadata = config.get("metadata") or {}
    configurable = config.get("configurable") or {}
    return {
        "graph_id": graph_id,
        "run_id": uuid_string(metadata.get("run_id")),
        "thread_id": uuid_string(
            facts.scope.thread_id or configurable.get("thread_id")
        ),
        "tenant_id": facts.principal.tenant_id,
        "project_id": facts.principal.project_id,
        "request_id": facts.request_id,
        "platform_trace_id": facts.platform_trace_id,
    }


def trace_id_for(metadata: Mapping[str, Any]) -> str | None:
    # 优先继承上游显式传入的 platform_trace_id
    upstream_trace_id = metadata.get("platform_trace_id")
    if isinstance(upstream_trace_id, str):
        candidate = upstream_trace_id.strip().lower()
        if len(candidate) == 32 and all(c in "0123456789abcdef" for c in candidate):
            return candidate

    # 尝试从当前 HTTP 上下文中获取继承的 trace_id
    try:
        from runtime_service.observability.context import get_current_trace_context

        ctx = get_current_trace_context()
        if ctx and ctx.trace_id:
            return ctx.trace_id
    except Exception:
        pass

    values = [metadata.get(key) for key in ("tenant_id", "project_id", "run_id")]
    if not all(isinstance(value, str) and value for value in values) or not uuid_string(
        values[2]
    ):
        return None
    seed = "runtime:v1:" + ":".join(values)
    return hashlib.sha256(seed.encode()).digest()[:16].hex()


def safe_fields(fields: Mapping[str, Any]) -> dict[str, Any]:
    result = {}
    for key, value in fields.items():
        if key not in _FIELDS or value is None:
            continue
        if key == "namespace" and isinstance(value, (list, tuple)):
            result[key] = [
                part
                for part in value[:8]
                if isinstance(part, str)
                and re.fullmatch(r"[\w:.-]{1,128}", part, flags=re.ASCII)
            ]
        elif (
            isinstance(value, str)
            and len(value) <= 256
            and not any(c in value for c in ("\n", "\r", "/", "\\"))
        ):
            result[key] = value
        elif isinstance(value, bool):
            result[key] = value
        elif type(value) in (int, float) and math.isfinite(value) and value >= 0:
            result[key] = value
    return result


def workspace_execution_fields(fields: Mapping[str, Any]) -> dict[str, Any] | None:
    """Validate only the execution summary; identity comes from the callback."""
    for key, allowed in (
        ("backend", {"docker"}),
        ("phase", {"start", "execute", "cleanup"}),
        ("outcome", {"recovered", "failed", "cancelled"}),
        ("command_state", {"not_started", "started", "unknown"}),
    ):
        if not isinstance(fields.get(key), str) or fields[key] not in allowed:
            return None
    attempts = fields.get("attempts")
    wait = fields.get("retry_wait_ms")
    if type(attempts) is not int or not 1 <= attempts <= 4:
        return None
    if type(wait) not in (int, float) or not math.isfinite(wait) or wait < 0:
        return None
    code = fields.get("code")
    if code is not None and (
        not isinstance(code, str) or code not in WORKSPACE_ERROR_CODES
    ):
        return None
    duration = fields.get("duration_ms")
    return {
        **{
            key: fields[key] for key in ("backend", "phase", "outcome", "command_state")
        },
        "attempts": attempts,
        "retry_wait_ms": wait,
        "code": code,
        "duration_ms": duration
        if type(duration) in (int, float) and math.isfinite(duration) and duration >= 0
        else None,
    }


def log_diagnostic(event: str, fields: Mapping[str, Any]) -> None:
    try:
        _ensure_diagnostic_handler()
        payload = {
            "schema_version": 1,
            "event": event,
            "ts": datetime.now(UTC).isoformat(),
            **safe_fields(fields),
        }
        logger.info(
            json.dumps(
                payload, ensure_ascii=True, allow_nan=False, separators=(",", ":")
            )
        )
    except Exception:  # Diagnostics cannot replace the execution result.
        return


def loop_detection_fields(fields: Mapping[str, Any]) -> dict[str, Any] | None:
    code = fields.get("code")
    expected = {"tool_loop_approaching": 3, "tool_loop_reached": 5}
    if not isinstance(code, str) or code not in expected:
        return None
    if any(
        type(fields.get(key)) is not int or fields[key] != expected[code]
        for key in ("repetitions", "threshold")
    ):
        return None
    namespace = fields.get("namespace", [])
    if (
        fields.get("scope") not in ("primary", "subagent")
        or not isinstance(namespace, list)
        or len(namespace) > 8
    ):
        return None
    if any(
        not isinstance(part, str)
        or not re.fullmatch(r"[\w:.-]{1,128}", part, flags=re.ASCII)
        for part in namespace
    ):
        return None
    return {
        key: fields.get(key, [])
        for key in ("scope", "namespace", "code", "repetitions", "threshold")
    }


__all__ = [
    "diagnostic_metadata",
    "log_diagnostic",
    "safe_fields",
    "trace_id_for",
    "uuid_string",
    "loop_detection_fields",
]

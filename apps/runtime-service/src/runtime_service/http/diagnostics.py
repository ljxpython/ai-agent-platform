"""Thread-bound diagnostics reader with a current platform ACL check."""

import asyncio
from uuid import UUID

import psycopg
from fastapi import APIRouter, Header, HTTPException, Response

from runtime_service.auth.platform import authenticate, authorize_thread_targets
from runtime_service.errors import RuntimeHttpError
from runtime_service.observability.query import (
    query_run_diagnostics,
    query_run_trace_spans,
    query_thread_traces,
)

router = APIRouter(prefix="/internal/threads/{thread_id}/runs", tags=["diagnostics"])
thread_traces_router = APIRouter(
    prefix="/internal/threads/{thread_id}", tags=["diagnostics"]
)


async def _authorize_diagnostics_read(
    thread_id: UUID, authorization: str | None
) -> tuple[dict, dict]:
    facts = await authenticate(authorization)
    scope = facts.get("runtime_scope", {})
    principal = facts.get("runtime_principal", {})
    if (
        scope.get("operation") != "diagnostics-read"
        or scope.get("thread_id") != str(thread_id)
        or not scope.get("assistant_id")
        or scope.get("tenant_id") != principal.get("tenant_id")
        or scope.get("project_id") != principal.get("project_id")
    ):
        raise HTTPException(403, {"code": "diagnostics_scope_denied"})
    await authorize_thread_targets(facts, [str(thread_id)], action="read")
    return scope, principal


@router.get("/{run_id}/execution-evidence")
async def execution_evidence_endpoint(
    thread_id: UUID,
    run_id: UUID,
    response: Response,
    authorization: str | None = Header(default=None),
) -> dict:
    from runtime_service.observability.execution_evidence import read_execution

    facts = await authenticate(authorization)
    scope, principal = (
        facts.get("runtime_scope", {}),
        facts.get("runtime_principal", {}),
    )
    if (
        scope.get("operation") != "diagnostics-read"
        or scope.get("thread_id") != str(thread_id)
        or not scope.get("assistant_id")
        or scope.get("tenant_id") != principal.get("tenant_id")
        or scope.get("project_id") != principal.get("project_id")
    ):
        raise HTTPException(403, {"code": "diagnostics_scope_denied"})
    await authorize_thread_targets(facts, [str(thread_id)], action="read")
    try:
        result = await asyncio.to_thread(
            read_execution,
            principal["tenant_id"],
            principal["project_id"],
            str(thread_id),
            str(run_id),
        )
    except psycopg.Error as exc:
        raise RuntimeHttpError(
            503,
            "execution_evidence_storage_failed",
            "Execution evidence storage is temporarily unavailable",
            error_type=type(exc).__name__,
            stage="http.diagnostics",
            retryable=True,
        ) from exc
    except KeyError as exc:
        raise RuntimeHttpError(
            503,
            "execution_evidence_schema_invalid",
            "Execution evidence record is missing required fields",
            error_type=type(exc).__name__,
            stage="http.diagnostics",
            retryable=False,
        ) from exc
    if not result or result["graph_id"] != scope["assistant_id"]:
        raise RuntimeHttpError(
            404,
            "execution_evidence_missing",
            "Execution evidence not found",
            stage="http.diagnostics",
            retryable=False,
        )
    response.headers["Cache-Control"] = "no-store"
    return result


@router.get("/{run_id}/diagnostics")
async def run_diagnostics_endpoint(
    thread_id: UUID,
    run_id: UUID,
    response: Response,
    authorization: str | None = Header(default=None),
) -> dict:
    scope, principal = await _authorize_diagnostics_read(thread_id, authorization)
    response.headers["Cache-Control"] = "no-store"
    return await query_run_diagnostics(
        tenant_id=principal["tenant_id"],
        project_id=principal["project_id"],
        graph_id=scope["assistant_id"],
        thread_id=str(thread_id),
        run_id=str(run_id),
    )


@router.get("/{run_id}/trace-spans")
async def run_trace_spans_endpoint(
    thread_id: UUID,
    run_id: UUID,
    response: Response,
    focus: str = "waterfall",
    span_id: str = "",
    offset: int = 0,
    limit: int = 12000,
    authorization: str | None = Header(default=None),
) -> dict:
    scope, principal = await _authorize_diagnostics_read(thread_id, authorization)
    safe_focus = (
        focus if focus in {"waterfall", "errors", "span_detail"} else "waterfall"
    )
    safe_offset = max(0, int(offset or 0))
    safe_limit = max(1000, min(20000, int(limit or 12000)))
    response.headers["Cache-Control"] = "no-store"
    return await query_run_trace_spans(
        tenant_id=principal["tenant_id"],
        project_id=principal["project_id"],
        graph_id=scope["assistant_id"],
        thread_id=str(thread_id),
        run_id=str(run_id),
        focus=safe_focus,
        span_id=span_id,
        offset=safe_offset,
        limit=safe_limit,
    )


@thread_traces_router.get("/traces")
async def thread_traces_endpoint(
    thread_id: UUID,
    response: Response,
    authorization: str | None = Header(default=None),
) -> dict:
    _scope, principal = await _authorize_diagnostics_read(thread_id, authorization)
    response.headers["Cache-Control"] = "no-store"
    return await query_thread_traces(
        project_id=principal["project_id"],
        thread_id=str(thread_id),
    )

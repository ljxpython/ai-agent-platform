"""Agent Server application lifespan owned by Runtime Service."""

import asyncio
import base64
import binascii
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

import httpx
from fastapi import FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from langgraph_sdk.auth import exceptions as auth_exceptions
from prometheus_client import CONTENT_TYPE_LATEST
from pydantic import BaseModel, ConfigDict, Field, field_validator

from runtime_service.auth.acl_client import acl_client_lifespan
from runtime_service.auth.platform import authenticate
from runtime_service.background_tasks.service import background_tasks_lifespan
from runtime_service.error_redaction import redact_error_text, valid_error_type
from runtime_service.errors import (
    RuntimeHttpError,
    RuntimePrivacyError,
    RuntimeWorkspaceError,
    http_error_detail,
)
from runtime_service.gateway_budget.service import budget_lifespan
from runtime_service.http.background_tasks import router as background_tasks_router
from runtime_service.http.crons import router as crons_router
from runtime_service.http.dear_governance import router as dear_governance_router
from runtime_service.http.dear_memory import router as dear_memory_router
from runtime_service.http.dear_skills import router as dear_skills_router
from runtime_service.http.diagnostics import (
    router as diagnostics_router,
)
from runtime_service.http.diagnostics import (
    thread_traces_router,
)
from runtime_service.http.documents import router as documents_router
from runtime_service.http.gateway_budgets import router as gateway_budgets_router
from runtime_service.http.images import router as images_router
from runtime_service.http.run_control import router as run_control_router
from runtime_service.http.suggestions import router as suggestions_router
from runtime_service.http.terminal import router as terminal_router
from runtime_service.http.title_summary import router as title_summary_router
from runtime_service.http.usage import router as usage_router
from runtime_service.http.usage_analytics import router as usage_analytics_router
from runtime_service.http.workspace import router as workspace_router
from runtime_service.messaging import MessageInbox
from runtime_service.messaging.reconcile import reconcile_run
from runtime_service.middlewares.timeout_wrapup import resolve_wrapup_after_seconds
from runtime_service.observability import (
    close_langfuse,
    initialize_langfuse,
    runtime_metrics,
)
from runtime_service.observability.evaluation_environment import (
    environment_retention_lifespan,
)
from runtime_service.observability.query import diagnostics_client_lifespan
from runtime_service.observability.usage_projection import usage_projection_lifespan
from runtime_service.run_control.service import run_control_lifespan
from runtime_service.runtime.pii import load_pii_redaction_config
from runtime_service.workspace.file_refs import validate_file_ref
from runtime_service.workspace.image_refs import validate_image_ref


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    from runtime_service.middlewares import loop_detection_enabled
    from runtime_service.observability.startup import log_guardrail_startup_audit

    loop_detection_enabled()
    load_pii_redaction_config()
    resolve_wrapup_after_seconds()
    log_guardrail_startup_audit()
    from runtime_service.workspace.target import NodeConnection, sandbox_target

    if sandbox_target() == "remote":
        NodeConnection.load()
    initialize_langfuse()
    from runtime_service.observability.mlflow_tracer import initialize_mlflow

    initialize_mlflow()
    try:
        async with (
            acl_client_lifespan(),
            diagnostics_client_lifespan(),
            run_control_lifespan(),
            usage_projection_lifespan(),
            budget_lifespan(),
            environment_retention_lifespan(),
            background_tasks_lifespan(),
        ):
            yield
    finally:
        from runtime_service.workspace.terminal import terminals

        await asyncio.to_thread(terminals.shutdown)
        from runtime_service.workspace.node_client import close_clients

        await asyncio.to_thread(close_clients)
        from runtime_service.runtime.http_pool import close_shared_async_clients

        await close_shared_async_clients()
        close_langfuse(timeout_seconds=5.0)


app = FastAPI(lifespan=lifespan)
app.include_router(images_router)
app.include_router(documents_router)
app.include_router(crons_router)
app.include_router(workspace_router)
app.include_router(terminal_router)
app.include_router(dear_governance_router)
app.include_router(dear_skills_router)
app.include_router(dear_memory_router)
app.include_router(title_summary_router)
app.include_router(suggestions_router)
app.include_router(diagnostics_router)
app.include_router(thread_traces_router)
app.include_router(usage_router)
app.include_router(gateway_budgets_router)
app.include_router(usage_analytics_router)
app.include_router(run_control_router)
app.include_router(background_tasks_router)


@app.middleware("http")
async def traceparent_middleware(request: Request, call_next):
    from runtime_service.observability.context import (
        parse_or_create_traceparent,
        reset_current_trace_context,
        set_current_trace_context,
    )

    raw_traceparent = request.headers.get("traceparent")
    raw_trace_id = request.headers.get("x-trace-id")
    raw_request_id = request.headers.get("x-request-id")
    ctx = parse_or_create_traceparent(raw_traceparent, raw_trace_id, raw_request_id)
    request.state.trace_id = ctx.trace_id
    token = set_current_trace_context(ctx)
    try:
        response = await call_next(request)
        response.headers["traceparent"] = ctx.traceparent
        response.headers["x-trace-id"] = ctx.trace_id
        return response
    finally:
        reset_current_trace_context(token)


@app.get("/metrics", include_in_schema=False)
async def prometheus_metrics() -> Response:
    return Response(
        content=runtime_metrics.render_prometheus_metrics(),
        media_type=CONTENT_TYPE_LATEST,
    )


@app.exception_handler(auth_exceptions.HTTPException)
async def auth_exception_handler(
    request: Request, exc: auth_exceptions.HTTPException
) -> JSONResponse:
    _log_http_error(
        request,
        status_code=exc.status_code,
        code="auth_rejected",
        stage="http.auth",
        error_type=type(exc).__name__,
        cause=exc,
    )
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})


@app.exception_handler(RuntimeHttpError)
async def runtime_http_exception_handler(
    request: Request, exc: RuntimeHttpError
) -> JSONResponse:
    cause = exc.__cause__ or exc.__context__
    error_type = exc.error_type or (
        type(cause).__name__ if cause is not None else type(exc).__name__
    )
    _log_http_error(
        request,
        status_code=exc.status_code,
        code=exc.code,
        stage=exc.stage,
        error_type=error_type,
        cause=cause or exc,
    )
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "detail": http_error_detail(
                exc.code,
                exc.message,
                safe_public=exc.safe_public,
                error_type=error_type,
                stage=exc.stage,
                retryable=exc.retryable,
            )
        },
    )


@app.exception_handler(HTTPException)
async def fastapi_http_exception_handler(
    request: Request, exc: HTTPException
) -> JSONResponse:
    detail = exc.detail
    cause = exc.__cause__ or exc.__context__
    code = detail.get("code") if isinstance(detail, dict) else None
    stage = detail.get("stage") if isinstance(detail, dict) else None
    error_type = (detail.get("error_type") if isinstance(detail, dict) else None) or (
        type(cause).__name__ if cause is not None else type(exc).__name__
    )
    _log_http_error(
        request,
        status_code=exc.status_code,
        code=code,
        stage=stage,
        error_type=error_type,
        cause=cause or (detail if isinstance(detail, str) else exc),
    )
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": detail},
        headers=exc.headers,
    )


@app.exception_handler(RuntimePrivacyError)
async def privacy_exception_handler(
    request: Request, exc: RuntimePrivacyError
) -> JSONResponse:
    _log_http_error(
        request,
        status_code=500,
        code="runtime.privacy.redaction_failed",
        stage=exc.stage or "http.privacy",
        error_type=type(exc).__name__,
        cause=exc.__cause__ or exc,
    )
    return JSONResponse(
        status_code=500,
        content={
            "detail": http_error_detail(
                "runtime.privacy.redaction_failed",
                "隐私保护处理失败，本次模型请求未发送。",
                safe_public=True,
                error_type=type(exc).__name__,
                stage=exc.stage or "http.privacy",
                retryable=False,
            )
        },
    )


@app.exception_handler(RuntimeWorkspaceError)
async def workspace_exception_handler(
    request: Request, exc: RuntimeWorkspaceError
) -> JSONResponse:
    cause = exc.__cause__
    missing = request.method == "GET" and isinstance(cause, FileNotFoundError)
    code = exc.code
    if missing:
        if request.url.path.endswith("/images/content"):
            code = "image_not_found"
        elif request.query_params.get("path", "").startswith("/workspace/outputs/"):
            code = "artifact_not_found"
        elif request.url.path.endswith("/files/content"):
            code = "file_not_found"
        elif request.url.path.endswith(("/workspace/content", "/workspace/preview")):
            code = "workspace_file_unavailable"
        else:
            code = "workspace_not_found"
    error_type = type(cause).__name__ if cause is not None else type(exc).__name__
    _log_http_error(
        request,
        status_code=404 if missing else 500,
        code=code,
        stage="http.workspace",
        error_type=error_type,
        cause=cause or exc,
    )
    return JSONResponse(
        status_code=404 if missing else 500,
        content={
            "detail": http_error_detail(
                code,
                "Workspace not found" if missing else "Workspace unavailable",
                safe_public=True,
                error_type=error_type,
                stage="http.workspace",
                retryable=not missing,
            )
        },
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    location = exc.__traceback__
    while location and location.tb_next:
        location = location.tb_next
    where = (
        f"{location.tb_frame.f_code.co_filename}:{location.tb_lineno}"
        if location
        else "unknown"
    )
    error_type = valid_error_type(type(exc).__name__) or "Exception"
    trace_id = _log_http_error(
        request,
        status_code=500,
        code="runtime_internal_error",
        stage="http.unhandled",
        error_type=error_type,
        cause=exc,
        location=where,
    )
    resp_headers = {"x-trace-id": trace_id} if trace_id and trace_id != "-" else None
    return JSONResponse(
        status_code=500,
        headers=resp_headers,
        content={
            "detail": http_error_detail(
                "runtime_internal_error",
                "Internal runtime error",
                safe_public=False,
                error_type=error_type,
                stage="http.unhandled",
            )
        },
    )


logger = logging.getLogger(__name__)


def _safe_log_summary(value: object) -> str:
    import re

    redacted = redact_error_text(value, max_length=200)
    if not redacted:
        return ""
    cleaned = redacted.replace("[", "(").replace("]", ")")
    cleaned = re.sub(
        r"(?i)http://|https://|sk-|bearer|secret|password|token", "redacted", cleaned
    )
    cleaned = re.sub(r"[^A-Za-z0-9 _.,:;()/+-]+", " ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()[:200]


def _log_http_error(
    request: Request,
    *,
    status_code: int,
    code: str | None,
    stage: str | None,
    error_type: str | None,
    cause: object = None,
    location: str | None = None,
) -> str:
    import json
    import re

    from runtime_service.observability.context import get_current_trace_context

    trace_ctx = get_current_trace_context()
    trace_id = (
        (trace_ctx.trace_id if trace_ctx else None)
        or getattr(request.state, "trace_id", None)
        or request.headers.get("x-trace-id")
        or "-"
    )
    request_id = request.headers.get("x-request-id") or ""
    project_id = request.headers.get("x-project-id") or ""
    level_name = (
        "error" if status_code >= 500 else "info" if status_code == 404 else "warning"
    )
    log_fn = (
        logger.error
        if level_name == "error"
        else logger.info
        if level_name == "info"
        else logger.warning
    )
    record: dict[str, object] = {
        "service": "runtime-service",
        "level": level_name,
        "event": "runtime.http_error",
        "status_code": status_code,
    }
    if project_id and re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", project_id):
        record["project_id"] = project_id
    if trace_id != "-":
        record["trace_id"] = trace_id
    if request_id and re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", request_id):
        record["request_id"] = request_id
    thread_match = re.search(
        r"/threads/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})",
        request.url.path,
        re.I,
    )
    if thread_match:
        record["thread_id"] = thread_match.group(1)
    if code:
        record["code"] = redact_error_text(code, max_length=96)
    if stage:
        record["error_stage"] = redact_error_text(stage, max_length=64)
    if error_type:
        record["error_type"] = redact_error_text(error_type, max_length=64)
    summary = _safe_log_summary(cause)
    if summary:
        record["safe_error_summary"] = summary
    log_fn("%s", json.dumps(record, ensure_ascii=False, separators=(",", ":")))
    return trace_id


class EnqueueMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target_run_id: UUID
    client_message_id: UUID
    idempotency_key: str = Field(min_length=1, max_length=128)
    content: str | list[dict]
    authorization_ref: str

    @field_validator("content")
    @classmethod
    def validate_content(cls, content: str | list[dict]) -> str | list[dict]:
        if not content or isinstance(content, str) and not content.strip():
            raise ValueError("empty_message")
        if isinstance(content, str):
            return content
        for block in content:
            if block.get("type") == "text":
                if set(block) <= {"type", "text"} and isinstance(
                    block.get("text"), str
                ):
                    continue
                if (
                    set(block) <= {"type", "text", "extras"}
                    and isinstance(block.get("text"), str)
                    and isinstance(block.get("extras"), dict)
                ):
                    extras = block["extras"]
                    if set(extras) == {"runtime_file"}:
                        validate_file_ref(extras["runtime_file"])
                        continue
                    if set(extras) <= {"runtime_image"} and "runtime_image" in extras:
                        try:
                            validate_image_ref(extras["runtime_image"])
                            continue
                        except Exception:
                            pass
            elif block.get("type") in {"image", "file"}:
                allowed = (
                    {"image/jpeg", "image/png", "image/gif", "image/webp"}
                    if block["type"] == "image"
                    else {"application/pdf"}
                )
                if (
                    set(block) <= {"type", "mimeType", "data", "metadata"}
                    and block.get("mimeType") in allowed
                    and isinstance(block.get("data"), str)
                ):
                    try:
                        if base64.b64decode(block["data"], validate=True):
                            continue
                    except (ValueError, binascii.Error):
                        pass
            raise ValueError("unsupported_message_block")
        return content


async def _verified_run_read_authorization(
    facts: dict, authorization: str | None, thread_id: str
) -> str:
    if authorization is None:
        raise HTTPException(401, "Unauthorized")
    read_facts = await authenticate(authorization)
    read_scope = read_facts.get("runtime_scope", {})
    if (
        read_scope.get("operation") != "read"
        or read_scope.get("thread_id") not in {None, thread_id}
        or any(
            read_facts.get(key) != facts.get(key)
            for key in ("identity", "tenant_id", "project_id", "runtime_credential_id")
        )
    ):
        raise HTTPException(403, "run read delegation mismatch")
    return authorization


@app.post("/internal/threads/{thread_id}/messages", status_code=202)
async def enqueue_message(
    thread_id: str,
    payload: EnqueueMessage,
    authorization: str | None = Header(default=None),
    x_runtime_run_read_authorization: str | None = Header(default=None),
) -> dict:
    facts = await authenticate(authorization)
    scope = facts.get("runtime_scope", {})
    if (
        scope.get("operation") != "message-enqueue"
        or scope.get("thread_id") != thread_id
        or scope.get("project_id") is None
        or scope.get("assistant_id")
        not in {"reference_agent", "showcase_demo", "dearflow_agent"}
    ):
        raise HTTPException(403, "thread scope denied")
    run_read_authorization = await _verified_run_read_authorization(
        facts, x_runtime_run_read_authorization, thread_id
    )
    dsn = os.getenv("DATABASE_URI")
    if not dsn:
        raise HTTPException(503, "message inbox unavailable")
    if os.getenv("RUNTIME_MESSAGE_QUEUE_ENABLED", "true").lower() not in {"true", "1"}:
        existing = await asyncio.to_thread(
            MessageInbox(dsn).has_message,
            thread_id=thread_id,
            sender_id=str(facts["identity"]),
            message_id=str(payload.client_message_id),
        )
        if not existing:
            raise HTTPException(409, "queue_disabled")
    async with httpx.AsyncClient(
        base_url=os.getenv("RUNTIME_SELF_URL", "http://127.0.0.1:8123"),
        headers={"authorization": run_read_authorization},
        timeout=10,
        trust_env=False,
    ) as client:
        response = await client.get(
            f"/threads/{thread_id}/runs/{payload.target_run_id}"
        )
        response.raise_for_status()
        if response.json().get("status") != "running":
            # Resolve an earlier accepted request even after its Run ended.
            existing = await asyncio.to_thread(
                MessageInbox(dsn).has_message,
                thread_id=thread_id,
                sender_id=str(facts["identity"]),
                message_id=str(payload.client_message_id),
            )
            if not existing:
                raise HTTPException(409, "run_changed")
    try:
        receipt = await asyncio.to_thread(
            MessageInbox(dsn).enqueue,
            thread_id=thread_id,
            target_run_id=str(payload.target_run_id),
            sender_id=str(facts.get("identity", "")),
            client_message_id=str(payload.client_message_id),
            idempotency_key=payload.idempotency_key,
            content=payload.content,
            authorization_ref=payload.authorization_ref,
        )
    except ValueError as exc:
        status = {"payload_too_large": 413, "queue_full": 429}.get(str(exc), 409)
        logger.info(
            "runtime_message_intake_rejected reason=%s status=%s", str(exc), status
        )
        raise HTTPException(status, str(exc)) from exc
    return receipt.__dict__


@app.get("/internal/threads/{thread_id}/messages")
async def list_messages(
    thread_id: str,
    authorization: str | None = Header(default=None),
    x_runtime_run_read_authorization: str | None = Header(default=None),
    pending_only: bool = False,
) -> dict:
    facts = await authenticate(authorization)
    scope = facts.get("runtime_scope", {})
    if (
        scope.get("operation") not in {"message-read", "message-enqueue"}
        or scope.get("thread_id") != thread_id
    ):
        raise HTTPException(403, "thread scope denied")
    if pending_only:
        dsn = os.getenv("DATABASE_URI")
        if not dsn:
            raise HTTPException(503, "message inbox unavailable")
        return {
            "has_pending_input": await asyncio.to_thread(
                MessageInbox(dsn).has_pending, thread_id=thread_id
            )
        }
    run_read_authorization = await _verified_run_read_authorization(
        facts, x_runtime_run_read_authorization, thread_id
    )
    dsn = os.getenv("DATABASE_URI")
    if not dsn:
        raise HTTPException(503, "message inbox unavailable")
    from langgraph_runtime_pg.checkpoint import get_checkpointer

    inbox = MessageInbox(dsn)
    pending_runs = await asyncio.to_thread(
        inbox.pending_runs, thread_id=thread_id, sender_id=str(facts["identity"])
    )
    async with httpx.AsyncClient(
        base_url=os.getenv("RUNTIME_SELF_URL", "http://127.0.0.1:8123"),
        headers={"authorization": run_read_authorization},
        timeout=10,
        trust_env=False,
    ) as client:
        for run_id in pending_runs:
            response = await client.get(f"/threads/{thread_id}/runs/{run_id}")
            response.raise_for_status()
            status = response.json()["status"]
            from runtime_service.run_control.repository import run_stop_pending

            stopping = await asyncio.to_thread(run_stop_pending, thread_id, run_id)
            reason = (
                None
                if stopping
                else (
                    "run_cancelled"
                    if status in {"cancelled", "interrupted"}
                    else "run_ended"
                )
                if status in {"success", "error", "timeout", "cancelled", "interrupted"}
                else None
            )
            await reconcile_run(
                inbox,
                get_checkpointer(),
                thread_id=thread_id,
                run_id=run_id,
                terminal_reason=reason,
            )
    rows = await asyncio.to_thread(
        inbox.list, thread_id=thread_id, sender_id=str(facts["identity"])
    )
    return {"messages": [item.__dict__ for item in rows]}


@app.get("/internal/capabilities/tools")
async def tool_catalog(authorization: str | None = Header(default=None)) -> dict:
    """Display declarations only; catalog freshness never grants tools."""
    facts = await authenticate(authorization)
    if facts.get("runtime_scope", {}).get("operation") == "usage-read":
        raise HTTPException(403, "usage scope denied")
    from runtime_service.runtime.capabilities import tool_catalog as catalog

    return catalog()


__all__ = ["app", "lifespan"]


@app.get("/internal/capabilities/graphs/{graph_id}")
async def graph_capability(
    graph_id: str, authorization: str | None = Header(default=None)
) -> dict:
    from runtime_service.runtime.capabilities import graph_capabilities

    facts = await authenticate(authorization)
    if (
        facts.get("runtime_scope", {}).get("assistant_id") != graph_id
        or facts.get("runtime_scope", {}).get("operation") == "usage-read"
    ):
        raise HTTPException(403, "graph scope denied")
    result = graph_capabilities(graph_id)
    if result.get("evaluable"):
        from runtime_service.observability.evaluation_hooks import (
            read_evaluation_capabilities,
        )

        scope = facts["runtime_scope"]
        result = {
            **result,
            "evaluation": await read_evaluation_capabilities(
                scope["tenant_id"], scope["project_id"], result
            ),
        }
    return result

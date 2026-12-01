from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Query, Request, Response

from platform_api.entrypoints.http.dependencies.context import get_actor_context
from platform_api.modules.observability.models import TraceLogsResponse
from platform_api.modules.platform_assistant.logs import authorized_logs

router = APIRouter(prefix="/api/v1/observability", tags=["observability"])


@router.get("/traces/{trace_id}/logs", response_model=TraceLogsResponse)
async def get_trace_logs(
    trace_id: str,
    request: Request,
    response: Response,
    hours: int | None = Query(default=None, ge=1, le=24),
    actor=Depends(get_actor_context),
) -> TraceLogsResponse:
    response.headers["Cache-Control"] = "private, no-store"
    start = ""
    end = ""
    if hours is not None:
        end_dt = datetime.now(UTC)
        start_dt = end_dt - timedelta(hours=hours)
        start = start_dt.isoformat()
        end = end_dt.isoformat()
    return await authorized_logs(
        request,
        actor,
        request.state.platform_context.project.project_id,
        trace_id,
        start=start,
        end=end,
    )

from __future__ import annotations

import pytest
from starlette.testclient import TestClient

from platform_api.main import create_app
from platform_api.modules.observability.service import ObservabilityService


@pytest.fixture
def client() -> TestClient:
    app = create_app()
    return TestClient(app)


def test_invalid_trace_id_format(client: TestClient) -> None:
    resp = client.get("/api/v1/observability/traces/short/logs")
    assert resp.status_code == 401


@pytest.mark.anyio
async def test_observability_service_parse_loki(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from platform_api.config import Settings

    settings = Settings(loki_url="http://127.0.0.1:3100")
    service = ObservabilityService(settings)

    mock_loki_response = {
        "status": "success",
        "data": {
            "resultType": "streams",
            "result": [
                {
                    "stream": {
                        "job": "systemd-journal",
                        "service": "platform-api",
                        "trace_id": "54aaf459b9c5415b90370e5874dbb255",
                    },
                    "values": [
                        [
                            "1792670225737713000",
                            '2026-10-22 19:57:05,737 [INFO] [middleware] {"service": "platform-api", "event": "http.request.completed", "method": "GET", "path": "/health", "status_code": 200, "duration_ms": 0.44, "span_id": "dd806a17b393455b"}',
                        ]
                    ],
                }
            ],
        },
    }

    class MockResponse:
        status_code = 200

        def json(self):
            return mock_loki_response

    class MockAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc_val, exc_tb):
            pass

        async def get(self, *args, **kwargs):
            return MockResponse()

    monkeypatch.setattr("httpx.AsyncClient", MockAsyncClient)

    res = await service.get_trace_logs("54aaf459b9c5415b90370e5874dbb255")
    assert res.total == 1
    assert res.services == ["platform-api"]
    entry = res.logs[0]
    assert entry.service == "platform-api"
    assert entry.event == "http.request.completed"
    assert "GET /health -> 200" in entry.summary
    assert entry.span_id == "dd806a17b393455b"


def test_trace_logs_route_forwards_lookback_hours_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import UTC, datetime, timedelta
    from types import SimpleNamespace

    from fastapi import FastAPI

    from platform_api.core.context.models import ActorContext
    from platform_api.entrypoints.http.dependencies.context import get_actor_context
    from platform_api.modules.observability import router as obs_router
    from platform_api.modules.observability.models import TraceLogsResponse

    captured: dict = {}

    async def fake_authorized_logs(_request, _actor, project_id, trace_id, **kwargs):
        captured["project_id"] = project_id
        captured["trace_id"] = trace_id
        captured.update(kwargs)
        return TraceLogsResponse(trace_id=trace_id, total=0, logs=[])

    monkeypatch.setattr(obs_router, "authorized_logs", fake_authorized_logs)
    app = FastAPI()
    app.include_router(obs_router.router)
    app.dependency_overrides[get_actor_context] = lambda: ActorContext(user_id="u-1")

    @app.middleware("http")
    async def attach_ctx(request, call_next):
        request.state.platform_context = SimpleNamespace(
            project=SimpleNamespace(project_id="proj-1")
        )
        return await call_next(request)

    tc = TestClient(app)
    r_default = tc.get("/api/v1/observability/traces/tr-abc-123456/logs")
    assert r_default.status_code == 200
    assert captured["start"] == "" and captured["end"] == ""

    r_6h = tc.get("/api/v1/observability/traces/tr-abc-123456/logs?hours=6")
    assert r_6h.status_code == 200
    start_dt = datetime.fromisoformat(captured["start"])
    end_dt = datetime.fromisoformat(captured["end"])
    assert abs((end_dt - start_dt) - timedelta(hours=6)) < timedelta(seconds=5)
    assert end_dt.tzinfo == UTC

    assert (
        tc.get("/api/v1/observability/traces/tr-abc-123456/logs?hours=25").status_code
        == 422
    )

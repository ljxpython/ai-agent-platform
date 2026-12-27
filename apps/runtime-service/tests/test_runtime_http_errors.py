import logging

from fastapi.testclient import TestClient

from runtime_service.errors import RuntimeErrorBase, RuntimeHttpError
from runtime_service.run_completion.projector import project_terminal_outcome
from runtime_service.webapp import app


def _make_probe_client():
    route_paths = {route.path for route in app.routes}
    if "/__test_runtime_http_error" not in route_paths:

        @app.get("/__test_runtime_http_error")
        def _http_err():
            raise RuntimeHttpError(
                415,
                "image_mime_unsupported",
                "Unsupported MIME type Bearer canary-secret-token",
                stage="http.images.upload",
                error_type="UnsupportedMediaType",
                retryable=False,
            )

        @app.get("/__test_unhandled_key_error")
        def _unhandled():
            raise KeyError("secret_lookup_key_canary")

    return TestClient(app, raise_server_exceptions=False)


def test_runtime_http_error_returns_self_describing_redacted_detail(caplog):
    client = _make_probe_client()
    with caplog.at_level(logging.WARNING, logger="runtime_service.webapp"):
        resp = client.get(
            "/__test_runtime_http_error",
            headers={
                "x-request-id": "req-rt-001",
                "x-trace-id": "4bf92f3577b34da6a3ce929d0e0e4736",
            },
        )
    assert resp.status_code == 415
    assert resp.json()["detail"] == {
        "code": "image_mime_unsupported",
        "message": "Unsupported MIME type Bearer canary-secret-token",
        "safe_public": True,
        "error_type": "UnsupportedMediaType",
        "stage": "http.images.upload",
        "retryable": False,
    }
    assert "canary-secret-token" not in caplog.text
    assert "4bf92f3577b34da6a3ce929d0e0e4736" in caplog.text
    assert "req-rt-001" in caplog.text
    assert "image_mime_unsupported" in caplog.text


def test_unhandled_exception_keeps_type_and_stage_without_leaking_message(caplog):
    client = _make_probe_client()
    with caplog.at_level(logging.ERROR, logger="runtime_service.webapp"):
        resp = client.get(
            "/__test_unhandled_key_error",
            headers={
                "x-request-id": "req-rt-002",
                "x-trace-id": "11112222333344445555666677778888",
            },
        )
    assert resp.status_code == 500
    assert resp.json()["detail"] == {
        "code": "runtime_internal_error",
        "message": "Internal runtime error",
        "safe_public": False,
        "error_type": "KeyError",
        "stage": "http.unhandled",
    }
    import json

    assert "secret_lookup_key_canary" not in resp.text
    record = json.loads(caplog.records[0].getMessage())
    assert record["service"] == "runtime-service"
    assert record["event"] == "runtime.http_error"
    assert record["trace_id"] == "11112222333344445555666677778888"
    assert record["request_id"] == "req-rt-002"
    assert record["error_type"] == "KeyError"
    assert record["error_stage"] == "http.unhandled"
    assert "lookup_key_canary" in record["safe_error_summary"]
    assert "secret" not in record["safe_error_summary"].lower()


def test_projector_preserves_valid_code_error_type_and_stage():
    custom = RuntimeErrorBase(
        "runtime.custom.failed",
        stage="tool.invoke",
        message="Custom failure",
        safe_public=True,
    )
    assert project_terminal_outcome(custom) == {
        "reason_code": "runtime.custom.failed",
        "model_error_code": None,
        "error_type": "RuntimeErrorBase",
        "stage": "tool.invoke",
    }

    unknown = ValueError("raw secret payload")
    assert project_terminal_outcome(unknown) == {
        "reason_code": "runtime_execution_failed",
        "model_error_code": None,
        "error_type": "ValueError",
        "stage": None,
    }

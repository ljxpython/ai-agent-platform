import unittest

from platform_api.adapters.langgraph.sdk_client import (
    create_runtime_upstream_error,
    project_execution_error,
)
from platform_api.core.errors import UpstreamServiceError


class RuntimeUpstreamErrorsTest(unittest.TestCase):
    def make(self, status, detail, **kwargs):
        return create_runtime_upstream_error(
            status_code=status,
            detail=detail,
            fallback_code="thread_create_failed",
            **kwargs,
        )

    def test_source_and_public_status_are_distinct(self):
        cases = [
            (401, 502, "runtime_delegation_rejected"),
            (403, 403, "forbidden"),
            (422, 422, "validation_failed"),
            (429, 429, "langgraph_upstream_rate_limited"),
            (500, 502, "langgraph_upstream_request_failed"),
        ]
        for source, public, code in cases:
            with self.subTest(source=source):
                with self.assertLogs(
                    "platform_api.adapters.langgraph.sdk_client", level="WARNING"
                ) as logs:
                    error = self.make(
                        source,
                        {"detail": "secret-key"},
                        upstream_path="/internal/test?token=hidden",
                    )
                self.assertIsInstance(error, UpstreamServiceError)
                self.assertEqual(
                    (error.upstream_status_code, error.status_code, error.code),
                    (source, public, code),
                )
                self.assertNotIn("secret-key", str(error.to_payload(request_id="req")))
                import json

                from platform_api.modules.platform_assistant.logs import (
                    SAFE_FIELDS,
                    _is_safe_log_field,
                )

                raw_msg = logs.records[0].getMessage()
                payload = json.loads(raw_msg)
                self.assertEqual(payload["event"], "runtime.upstream_error")
                self.assertEqual(payload["service"], "platform-api")
                self.assertEqual(payload["code"], code)
                self.assertTrue(set(payload) <= SAFE_FIELDS)
                for k, v in payload.items():
                    self.assertTrue(_is_safe_log_field(k, v), f"unsafe {k}={v!r}")
                self.assertNotIn("token=hidden", raw_msg)

    def test_open_passthrough_for_unregistered_self_describing_errors(self):
        err4xx = self.make(
            422,
            {
                "detail": {
                    "code": "brand_new_custom_rule_failed",
                    "message": "Field X rejected because of Bearer canary-token-123",
                    "safe_public": True,
                    "error_type": "CustomRuleError",
                    "stage": "http.demo",
                    "retryable": False,
                    "thread_id": "forged-thread-id",
                    "reconcile_path": "/evil",
                    "stack": "should-not-leak",
                }
            },
            headers={"x-trace-id": "4bf92f3577b34da6a3ce929d0e0e4736"},
        )
        self.assertEqual(err4xx.status_code, 422)
        self.assertEqual(err4xx.code, "brand_new_custom_rule_failed")
        self.assertNotIn("canary-token-123", err4xx.message)
        self.assertIn("[REDACTED]", err4xx.message)
        self.assertEqual(err4xx.extra["upstream_error_type"], "CustomRuleError")
        self.assertEqual(err4xx.extra["upstream_stage"], "http.demo")
        self.assertEqual(err4xx.extra["retryable"], False)
        self.assertEqual(
            err4xx.extra["upstream_trace_id"], "4bf92f3577b34da6a3ce929d0e0e4736"
        )
        self.assertNotIn("thread_id", err4xx.extra)
        self.assertNotIn("reconcile_path", err4xx.extra)
        self.assertNotIn("stack", err4xx.extra)

        with self.assertLogs(
            "platform_api.adapters.langgraph.sdk_client", level="ERROR"
        ):
            err5xx = self.make(
                503,
                {
                    "detail": {
                        "code": "brand_new_backend_unavailable",
                        "message": "Downstream queue is paused",
                        "safe_public": True,
                        "error_type": "OperationalError",
                        "stage": "http.queue",
                        "retryable": True,
                    }
                },
            )
        self.assertEqual(err5xx.status_code, 502)
        self.assertEqual(err5xx.code, "brand_new_backend_unavailable")
        self.assertEqual(err5xx.message, "Downstream queue is paused")
        self.assertEqual(err5xx.extra["upstream_status_code"], 503)

    def test_401_always_maps_to_delegation_rejected_even_if_safe_public(self):
        error = self.make(
            401,
            {
                "detail": {
                    "code": "custom_auth_error",
                    "message": "raw internal auth text",
                    "safe_public": True,
                }
            },
        )
        self.assertEqual(error.status_code, 502)
        self.assertEqual(error.code, "runtime_delegation_rejected")
        self.assertEqual(error.message, "Runtime authentication failed")
        self.assertEqual(error.extra["upstream_status_code"], 401)

    def test_invalid_code_and_untrusted_message_are_rejected(self):
        error = self.make(
            409,
            {
                "error": {"message": "secret", "code": "INVALID CODE/FORMAT"},
                "detail": {"code": "workspace_directory_changed"},
                "Authorization": "secret",
            },
            upstream_path="/private",
        )
        self.assertEqual(error.code, "thread_create_failed")
        self.assertEqual(error.message, "Runtime request failed")
        self.assertEqual(
            error.extra, {"upstream": "langgraph", "upstream_status_code": 409}
        )

    def test_traceback_message_is_never_public(self):
        error = self.make(
            500,
            {
                "detail": {
                    "code": "runtime_internal_error",
                    "message": 'Traceback (most recent call last):\n  File "x.py", line 1',
                    "safe_public": True,
                    "error_type": "KeyError",
                    "stage": "http.unhandled",
                }
            },
        )
        self.assertEqual(error.status_code, 502)
        self.assertEqual(error.message, "Runtime request failed")
        self.assertEqual(error.extra["upstream_error_type"], "KeyError")
        self.assertEqual(error.extra["upstream_stage"], "http.unhandled")

    def test_project_execution_error_keeps_real_type_code_and_stage(self):
        projected = project_execution_error(
            {
                "code": "runtime.mcp.connect_failed",
                "message": "MCP server refused connection",
                "safe_public": True,
                "type": "ConnectTimeout",
                "stage": "mcp.discover",
            }
        )
        self.assertEqual(
            projected,
            {
                "code": "runtime.mcp.connect_failed",
                "message": "MCP server refused connection",
                "type": "ConnectTimeout",
                "stage": "mcp.discover",
            },
        )

        unknown = project_execution_error(
            {
                "type": "JSONDecodeError",
                "message": "raw secret body",
                "stage": "tool.invoke",
            }
        )
        self.assertEqual(unknown["code"], "runtime_execution_failed")
        self.assertEqual(unknown["type"], "JSONDecodeError")
        self.assertEqual(unknown["stage"], "tool.invoke")
        self.assertEqual(unknown["message"], "Runtime execution failed")

    def test_cursor_recovery_only_uses_exact_value(self):
        for recovery, expected in (
            ("thread_snapshot", {"recovery": "thread_snapshot"}),
            ("secret", None),
        ):
            error = self.make(
                410,
                {
                    "error": {
                        "code": "cursor_expired",
                        "extra": {
                            "upstream_detail": {"recovery": recovery, "token": "secret"}
                        },
                    }
                },
            )
            self.assertEqual(error.extra.get("upstream_detail"), expected)
            self.assertNotIn("secret", str(error.to_payload(request_id=None)))


if __name__ == "__main__":
    unittest.main()

import time

from platform_api.core.errors.redaction import (
    MAX_LOG_SUMMARY_LEN,
    MAX_PUBLIC_MESSAGE_LEN,
    redact_error_text,
    sanitize_public_message,
    valid_error_code,
    valid_error_stage,
    valid_error_type,
    valid_trace_id,
)


def test_redacts_secrets_and_preserves_trace_ids():
    trace_id = "4bf92f3577b34da6a3ce929d0e0e4736"
    uuid_val = "550e8400-e29b-41d4-a716-446655440000"
    raw = (
        f"trace={trace_id} id={uuid_val} "
        "auth=Bearer canary-secret-token-123 "
        "db=postgresql://admin:canarypass@10.0.0.5:5432/app "
        'api_key="canary-api-key-val" '
        '{"password":"canary-db-password"} '
        "key=sk-canary1234567890abcdef "
        "gh=ghp_canary1234567890abcdef "
        "jwt=eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U "
        f"hex={'ab' * 24}"
    )
    cleaned = redact_error_text(raw, max_length=1000)
    assert trace_id in cleaned
    assert uuid_val in cleaned
    for secret in (
        "canary-secret-token-123",
        "canarypass",
        "canary-api-key-val",
        "canary-db-password",
        "sk-canary1234567890abcdef",
        "ghp_canary1234567890abcdef",
        "eyJhbGciOiJIUzI1NiJ9",
        "ab" * 24,
    ):
        assert secret not in cleaned


def test_control_chars_and_length_bounds():
    text = "line1\r\nline2\t" + ("x" * 1000)
    cleaned = redact_error_text(text)
    assert "\r" not in cleaned
    assert "\n" not in cleaned
    assert len(cleaned) <= MAX_LOG_SUMMARY_LEN
    assert cleaned.endswith("...")

    public = sanitize_public_message("ok " + ("y" * 400))
    assert public is not None
    assert len(public) <= MAX_PUBLIC_MESSAGE_LEN


def test_sanitize_public_message_rejects_traceback():
    tb = (
        'Traceback (most recent call last):\n  File "app.py", line 12, in run\nKeyError'
    )
    assert sanitize_public_message(tb) is None
    assert sanitize_public_message(123) is None
    assert sanitize_public_message("   \n  ") is None


def test_identifiers_validation():
    assert valid_error_code("image_mime_unsupported") == "image_mime_unsupported"
    assert valid_error_code("runtime.mcp.tool_missing") == "runtime.mcp.tool_missing"
    assert valid_error_code("BAD CODE") is None
    assert valid_error_code("a") is None
    assert valid_error_code("a" * 97) is None
    assert valid_error_code("foo/bar") is None

    assert valid_error_type("OperationalError") == "OperationalError"
    assert valid_error_type("bad-type") is None
    assert valid_error_stage("http.diagnostics") == "http.diagnostics"
    assert valid_error_stage("HTTP/DIAG") is None
    assert valid_trace_id("4bf92f3577b34da6a3ce929d0e0e4736") is not None
    assert valid_trace_id("bad trace!") is None


def test_large_input_redaction_is_fast():
    payload = ("a=b token=secret123 " * 600)[:10240]
    started = time.perf_counter()
    result = redact_error_text(payload)
    elapsed_ms = (time.perf_counter() - started) * 1000
    assert elapsed_ms < 200
    assert "secret123" not in result

"""Error metadata validation and bounded redaction without external dependencies."""

from __future__ import annotations

import re
from typing import Any

ERROR_CODE_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{1,95}$")
ERROR_TYPE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
ERROR_STAGE_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")
TRACE_ID_RE = re.compile(r"^[A-Fa-f0-9-]{8,64}$")

MAX_RAW_INPUT_LEN = 4096
MAX_PUBLIC_MESSAGE_LEN = 240
MAX_LOG_SUMMARY_LEN = 512

_CONTROL_CHARS_RE = re.compile(r"[\r\n\t\x00-\x1f\x7f]+")
_TRACEBACK_HINT_RE = re.compile(
    r'(?i)traceback\s*\(most recent call last\)|\bfile\s+"[^"]+",\s*line\s+\d+'
)

# Keep patterns linear (no nested quantifiers) to avoid ReDoS on untrusted text.
_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{6,}"), r"\1 [REDACTED]"),
    (
        re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://[^/\s:@]+):([^/\s@]+)@"),
        r"\1:[REDACTED]@",
    ),
    (
        re.compile(
            r'(?i)(["\']?(?:api[_-]?key|access[_-]?token|refresh[_-]?token|'
            r"authorization|cookie|set-cookie|secret|password|passwd|client[_-]?secret|"
            r'x-api-key|token)["\']?\s*[:=]\s*["\']?)([^\s"\',;&}]+)'
        ),
        r"\1[REDACTED]",
    ),
    (
        re.compile(r"\b(?:sk|pk|ghp|gho|xoxb|xoxp)[-_][A-Za-z0-9_-]{12,}\b"),
        "[REDACTED_KEY]",
    ),
    (
        re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"),
        "[REDACTED_JWT]",
    ),
    # >= 40 chars so 32-char trace IDs and 36-char UUIDs stay readable.
    (re.compile(r"\b[A-Fa-f0-9]{40,}\b"), "[REDACTED_HEX]"),
)


def valid_error_code(value: Any) -> str | None:
    return value if isinstance(value, str) and ERROR_CODE_RE.fullmatch(value) else None


def valid_error_type(value: Any) -> str | None:
    return value if isinstance(value, str) and ERROR_TYPE_RE.fullmatch(value) else None


def valid_error_stage(value: Any) -> str | None:
    return value if isinstance(value, str) and ERROR_STAGE_RE.fullmatch(value) else None


def valid_trace_id(value: Any) -> str | None:
    return value if isinstance(value, str) and TRACE_ID_RE.fullmatch(value) else None


def redact_error_text(value: Any, *, max_length: int = MAX_LOG_SUMMARY_LEN) -> str:
    if value is None:
        return ""
    raw = str(value)[:MAX_RAW_INPUT_LEN]
    text = _CONTROL_CHARS_RE.sub(" ", raw).strip()
    if not text:
        return ""
    for pattern, replacement in _SECRET_PATTERNS:
        text = pattern.sub(replacement, text)
    if len(text) > max_length:
        return text[: max(1, max_length - 3)].rstrip() + "..."
    return text


def sanitize_public_message(value: Any) -> str | None:
    """Return a bounded, redacted message only for safe_public=True errors."""
    if not isinstance(value, str):
        return None
    snippet = value[:MAX_RAW_INPUT_LEN]
    if _TRACEBACK_HINT_RE.search(snippet):
        return None
    cleaned = redact_error_text(snippet, max_length=MAX_PUBLIC_MESSAGE_LEN)
    return cleaned or None

"""Shared helpers for hybrid vertical domain handlers."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from runtime_service.services.enterprise_workflow_hybrid.evidence import (
    wrap_untrusted_external,
)


def idem_key_from(args: Mapping[str, Any]) -> str:
    return str(args.get("_idempotency_key") or "")


def fence_text(text: Any, *, source: str, max_chars: int = 2000) -> str:
    return wrap_untrusted_external(str(text or ""), source=source, max_chars=max_chars)

"""Compatibility shim; canonical turn context helpers live in runtime_service.middlewares.turn_context."""

from __future__ import annotations

from datetime import UTC, datetime

from runtime_service.middlewares.turn_context import (
    CurrentDateMiddleware as _BaseCurrentDateMiddleware,
)
from runtime_service.middlewares.turn_context import (
    inject_turn_context as with_turn_context,
)
from runtime_service.middlewares.turn_context import (
    is_turn_context_message as is_turn_context,
)


class CurrentDateMiddleware(_BaseCurrentDateMiddleware):
    """Compatibility wrapper preserving monkeypatchable module-level `datetime`."""

    def __init__(self) -> None:
        super().__init__(now_fn=lambda: datetime.now(UTC))


__all__ = ["CurrentDateMiddleware", "is_turn_context", "with_turn_context"]

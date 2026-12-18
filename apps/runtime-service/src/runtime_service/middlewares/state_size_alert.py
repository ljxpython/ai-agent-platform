"""Fail-soft state / checkpoint serialized size alerting (backend observability only)."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from typing import Any

from langchain.agents.middleware import AgentMiddleware

from runtime_service.observability.logging import log_context_metric

DEFAULT_STATE_SIZE_WARN_BYTES = 524_288  # 512 KB


def resolve_state_size_warn_bytes() -> int:
    """Resolve the state size warning threshold from RUNTIME_STATE_SIZE_WARN_BYTES."""
    raw = os.getenv("RUNTIME_STATE_SIZE_WARN_BYTES")
    if raw is None or not raw.strip():
        return DEFAULT_STATE_SIZE_WARN_BYTES
    try:
        parsed = int(raw.strip())
    except ValueError:
        return DEFAULT_STATE_SIZE_WARN_BYTES
    return max(0, parsed)


def _json_default(obj: Any) -> Any:
    model_dump = getattr(obj, "model_dump", None)
    if callable(model_dump):
        try:
            return model_dump(mode="json")
        except Exception:
            pass
    return repr(obj)


def measure_state_bytes(state: Mapping[str, Any]) -> tuple[int, dict[str, int]]:
    """Estimate UTF-8 JSON serialized size of a graph state snapshot and its top keys."""
    if not isinstance(state, Mapping):
        return 0, {}
    key_sizes: dict[str, int] = {}
    for key, value in state.items():
        try:
            encoded = json.dumps(
                value,
                ensure_ascii=False,
                default=_json_default,
                separators=(",", ":"),
            ).encode("utf-8")
            key_sizes[str(key)] = len(encoded)
        except Exception:
            key_sizes[str(key)] = len(repr(value).encode("utf-8", errors="ignore"))
    # Include JSON object framing overhead cleanly.
    total_bytes = sum(key_sizes.values()) + max(0, len(key_sizes) * 6)
    top_keys = dict(
        sorted(key_sizes.items(), key=lambda item: item[1], reverse=True)[:3]
    )
    return total_bytes, top_keys


class StateSizeAlertMiddleware(AgentMiddleware):
    """Emit a background observability warning if serialized graph state exceeds 512 KB.

    Never fails a conversation, never mutates state, and never emits frontend errors.
    """

    def __init__(
        self,
        *,
        graph_key: str = "agent",
        warn_bytes: int | None = None,
    ) -> None:
        super().__init__()
        self.graph_key = graph_key
        self._warn_bytes_override = warn_bytes

    def _inspect(self, state: Any) -> None:
        try:
            threshold = (
                max(0, int(self._warn_bytes_override))
                if self._warn_bytes_override is not None
                else resolve_state_size_warn_bytes()
            )
            if threshold <= 0 or not isinstance(state, Mapping):
                return
            total_bytes, top_keys = measure_state_bytes(state)
            if total_bytes <= threshold:
                return
            messages = state.get("messages")
            msg_count = len(messages) if isinstance(messages, (list, tuple)) else 0
            log_context_metric(
                {
                    "event": "runtime.checkpoint.size_warning",
                    "graph_key": self.graph_key,
                    "state_bytes": total_bytes,
                    "threshold_bytes": threshold,
                    "message_count": msg_count,
                    "top_keys": top_keys,
                }
            )
        except Exception:
            pass  # Fail-soft observability must never interrupt execution.

    def after_agent(self, state, runtime):
        self._inspect(state)
        return None

    async def aafter_agent(self, state, runtime):
        self._inspect(state)
        return None


__all__ = [
    "DEFAULT_STATE_SIZE_WARN_BYTES",
    "StateSizeAlertMiddleware",
    "measure_state_bytes",
    "resolve_state_size_warn_bytes",
]

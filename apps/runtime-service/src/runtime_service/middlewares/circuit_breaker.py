"""In-process sliding-window circuit breaker for cross-request model resilience."""

from __future__ import annotations

import os
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

BreakerState = Literal["closed", "open", "half_open"]


def circuit_breaker_enabled() -> bool:
    value = os.getenv("RUNTIME_MODEL_CIRCUIT_BREAKER_ENABLED", "1")
    if value not in {"0", "1"}:
        raise ValueError("RUNTIME_MODEL_CIRCUIT_BREAKER_ENABLED must be 0 or 1")
    return value == "1"


@dataclass(frozen=True, slots=True)
class CircuitDecision:
    allowed: bool
    probe: bool
    state: BreakerState


@dataclass(slots=True)
class _BreakerEntry:
    window: deque[bool]
    consecutive_failures: int = 0
    state: BreakerState = "closed"
    opened_at: float = 0.0
    cooldown_seconds: float = 0.0
    trip_count: int = 0
    half_open_in_flight: bool = False


class ModelCircuitBreaker:
    """Thread-safe in-process sliding-window circuit breaker keyed by model_id."""

    def __init__(
        self,
        *,
        window_size: int = 20,
        min_samples: int = 5,
        failure_rate_threshold: float = 0.5,
        consecutive_failure_threshold: int = 5,
        base_cooldown_seconds: float = 30.0,
        max_cooldown_seconds: float = 120.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if window_size < 1 or min_samples < 1 or consecutive_failure_threshold < 1:
            raise ValueError("circuit breaker thresholds must be positive")
        if not 0.0 <= failure_rate_threshold <= 1.0:
            raise ValueError("failure_rate_threshold must be between 0 and 1")
        if base_cooldown_seconds <= 0 or max_cooldown_seconds < base_cooldown_seconds:
            raise ValueError("invalid circuit breaker cooldown configuration")
        self.window_size = window_size
        self.min_samples = min_samples
        self.failure_rate_threshold = failure_rate_threshold
        self.consecutive_failure_threshold = consecutive_failure_threshold
        self.base_cooldown_seconds = base_cooldown_seconds
        self.max_cooldown_seconds = max_cooldown_seconds
        self.clock = clock
        self._lock = threading.Lock()
        self._entries: dict[str, _BreakerEntry] = {}

    def _entry(self, key: str) -> _BreakerEntry:
        entry = self._entries.get(key)
        if entry is None:
            entry = _BreakerEntry(window=deque(maxlen=self.window_size))
            self._entries[key] = entry
        return entry

    def _trip(self, entry: _BreakerEntry, now: float) -> None:
        entry.state = "open"
        entry.opened_at = now
        entry.trip_count += 1
        entry.cooldown_seconds = min(
            self.max_cooldown_seconds,
            self.base_cooldown_seconds * (2 ** (entry.trip_count - 1)),
        )
        entry.half_open_in_flight = False

    def acquire(self, model_id: str) -> CircuitDecision:
        if not model_id:
            return CircuitDecision(allowed=True, probe=False, state="closed")
        now = self.clock()
        with self._lock:
            entry = self._entry(model_id)
            if entry.state == "closed":
                return CircuitDecision(allowed=True, probe=False, state="closed")
            if entry.state == "open":
                if now - entry.opened_at < entry.cooldown_seconds:
                    return CircuitDecision(allowed=False, probe=False, state="open")
                entry.state = "half_open"
                entry.half_open_in_flight = True
                return CircuitDecision(allowed=True, probe=True, state="half_open")
            if entry.half_open_in_flight:
                return CircuitDecision(allowed=False, probe=False, state="half_open")
            entry.half_open_in_flight = True
            return CircuitDecision(allowed=True, probe=True, state="half_open")

    def record_success(self, model_id: str) -> None:
        if not model_id:
            return
        with self._lock:
            entry = self._entry(model_id)
            was_probing = entry.state != "closed"
            entry.state = "closed"
            entry.consecutive_failures = 0
            entry.trip_count = 0
            entry.cooldown_seconds = 0.0
            entry.half_open_in_flight = False
            if was_probing:
                entry.window.clear()
            entry.window.append(True)

    def record_failure(self, model_id: str, *, transient: bool) -> None:
        if not model_id:
            return
        now = self.clock()
        with self._lock:
            entry = self._entry(model_id)
            if not transient:
                if entry.state == "half_open":
                    entry.half_open_in_flight = False
                return
            if entry.state == "half_open":
                self._trip(entry, now)
                return
            if entry.state == "open":
                return
            entry.window.append(False)
            entry.consecutive_failures += 1
            failures = sum(1 for ok in entry.window if not ok)
            rate_tripped = (
                len(entry.window) >= self.min_samples
                and (failures / len(entry.window)) > self.failure_rate_threshold
            )
            if (
                entry.consecutive_failures >= self.consecutive_failure_threshold
                or rate_tripped
            ):
                self._trip(entry, now)

    def release_probe(self, model_id: str) -> None:
        if not model_id:
            return
        with self._lock:
            entry = self._entries.get(model_id)
            if entry is not None and entry.state == "half_open":
                entry.half_open_in_flight = False

    def snapshot(self, model_id: str) -> dict[str, object]:
        with self._lock:
            entry = self._entries.get(model_id)
            if entry is None:
                return {"state": "closed", "consecutive_failures": 0, "samples": 0}
            return {
                "state": entry.state,
                "consecutive_failures": entry.consecutive_failures,
                "samples": len(entry.window),
                "cooldown_seconds": entry.cooldown_seconds,
                "trip_count": entry.trip_count,
            }

    def reset(self) -> None:
        with self._lock:
            self._entries.clear()


_DEFAULT_BREAKER = ModelCircuitBreaker()


def default_model_circuit_breaker() -> ModelCircuitBreaker:
    return _DEFAULT_BREAKER


__all__ = [
    "BreakerState",
    "CircuitDecision",
    "ModelCircuitBreaker",
    "circuit_breaker_enabled",
    "default_model_circuit_breaker",
]

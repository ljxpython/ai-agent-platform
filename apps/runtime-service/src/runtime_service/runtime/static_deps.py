"""Bounded LRU+TTL store for injecting non-serializable per-run deps into static StateGraphs."""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from collections.abc import Mapping
from typing import Any
from uuid import uuid4

from langgraph.graph.state import CompiledStateGraph

from runtime_service.errors import RuntimeAuthError

DEFAULT_STATIC_DEP_CONFIG_KEY = "_static_dep_key"
DEFAULT_MAX_STATIC_DEPS = 512
DEFAULT_STATIC_DEPS_TTL_SECONDS = 3600.0


class StaticRunDepsStore[DepsT]:
    """In-process bounded registry binding live run dependencies via an opaque config key.

    Static StateGraphs compile once per process and cannot embed live ChatModels, locks,
    or dynamic registries into ``State`` or ``RuntimeContext`` (both are serialized and
    integrity-checked). Instead, ``get_agent`` registers the run's live dependencies
    here and injects only the short opaque ``config_key`` onto a lightweight
    ``static_graph.copy(...)`` wrapper, stripping the key before exporting tracing config.
    """

    def __init__(
        self,
        *,
        config_key: str = DEFAULT_STATIC_DEP_CONFIG_KEY,
        max_entries: int = DEFAULT_MAX_STATIC_DEPS,
        ttl_seconds: float = DEFAULT_STATIC_DEPS_TTL_SECONDS,
    ) -> None:
        if max_entries < 1:
            raise ValueError("max_entries must be >= 1")
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be > 0")
        self.config_key = config_key
        self.max_entries = int(max_entries)
        self.ttl_seconds = float(ttl_seconds)
        self._entries: OrderedDict[str, tuple[float, DepsT]] = OrderedDict()
        self._lock = threading.RLock()

    def _evict_expired_locked(self, now: float) -> None:
        stale = [
            key for key, (ts, _) in self._entries.items() if now - ts > self.ttl_seconds
        ]
        for key in stale:
            self._entries.pop(key, None)

    def register(self, deps: DepsT) -> str:
        """Store per-run dependencies and return an opaque lookup key."""
        now = time.monotonic()
        with self._lock:
            self._evict_expired_locked(now)
            while len(self._entries) >= self.max_entries:
                self._entries.popitem(last=False)
            key = uuid4().hex
            self._entries[key] = (now, deps)
            return key

    def resolve(self, config: Mapping[str, Any] | None) -> DepsT:
        """Resolve per-run dependencies or fail closed with runtime.graph.probe_only."""
        configurable = (
            config.get("configurable") if isinstance(config, Mapping) else None
        )
        dep_key = (
            configurable.get(self.config_key)
            if isinstance(configurable, Mapping)
            else None
        )
        if not isinstance(dep_key, str) or not dep_key:
            raise RuntimeAuthError("runtime.graph.probe_only")

        now = time.monotonic()
        with self._lock:
            entry = self._entries.get(dep_key)
            if entry is None:
                raise RuntimeAuthError("runtime.graph.probe_only")
            ts, deps = entry
            if now - ts > self.ttl_seconds:
                self._entries.pop(dep_key, None)
                raise RuntimeAuthError("runtime.graph.probe_only")
            self._entries.move_to_end(dep_key)
            return deps

    def bind(self, static_graph: CompiledStateGraph, deps: DepsT) -> CompiledStateGraph:
        """Return a shallow graph view bound to ``deps`` without recompiling topology."""
        dep_key = self.register(deps)
        return static_graph.copy(
            update={"config": {"configurable": {self.config_key: dep_key}}}
        )

    def release(self, config: Mapping[str, Any] | None) -> bool:
        """Optional explicit cleanup when a caller finishes synchronously outside a graph."""
        configurable = (
            config.get("configurable") if isinstance(config, Mapping) else None
        )
        dep_key = (
            configurable.get(self.config_key)
            if isinstance(configurable, Mapping)
            else None
        )
        if not isinstance(dep_key, str) or not dep_key:
            return False
        with self._lock:
            return self._entries.pop(dep_key, None) is not None

    def __len__(self) -> int:
        with self._lock:
            self._evict_expired_locked(time.monotonic())
            return len(self._entries)


__all__ = [
    "DEFAULT_MAX_STATIC_DEPS",
    "DEFAULT_STATIC_DEPS_TTL_SECONDS",
    "DEFAULT_STATIC_DEP_CONFIG_KEY",
    "StaticRunDepsStore",
]

"""Tenant-isolated, short-TTL in-process cache for strictly read-only idempotent tools."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import threading
import time
import uuid
from collections import OrderedDict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import ToolMessage
from langgraph.config import get_config

from runtime_service.observability.logging import log_context_metric
from runtime_service.runtime.auth import verified_delegation_from_user

DEFAULT_TOOL_CACHE_TTL_SECONDS = 60.0
DEFAULT_TOOL_CACHE_MAX_ENTRIES = 256

DEFAULT_CACHEABLE_READ_TOOLS: frozenset[str] = frozenset(
    {
        "github_query",
        "arxiv_search",
        "fetch_page",
        "search_web",
        "kb_search",
        "read_reference",
        "search_memory",
        "list_skills",
        "review_skill_package",
        "find_skills",
    }
)

_FORBIDDEN_WRITE_TOOLS: frozenset[str] = frozenset(
    {
        "write_file",
        "edit_file",
        "execute",
        "background_execute",
        "deploy_preview",
        "generate_image",
        "edit_image",
        "manage_memory",
        "upload_skill",
        "update_skill",
        "set_skill_enabled",
        "delete_skill",
        "import_skill",
        "request_information",
        "present_artifacts",
        "task",
    }
)


def tool_cache_enabled() -> bool:
    """Return True unless RUNTIME_TOOL_CACHE_ENABLED is explicitly disabled."""
    raw = os.getenv("RUNTIME_TOOL_CACHE_ENABLED", "1").strip().lower()
    return raw not in {"0", "false", "no", "off"}


@dataclass(slots=True)
class _CacheEntry:
    content: Any
    artifact: Any
    additional_kwargs: dict[str, Any]
    expires_at: float


class InMemoryToolCacheStore:
    """Thread-safe bounded LRU + TTL cache shared across primary & child agents within a scope."""

    def __init__(
        self,
        *,
        max_entries: int = DEFAULT_TOOL_CACHE_MAX_ENTRIES,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.max_entries = max(1, int(max_entries))
        self.clock = clock
        self._lock = threading.Lock()
        self._entries: OrderedDict[str, _CacheEntry] = OrderedDict()

    def get(self, key: str) -> _CacheEntry | None:
        now = self.clock()
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            if entry.expires_at <= now:
                self._entries.pop(key, None)
                return None
            self._entries.move_to_end(key)
            return entry

    def set(self, key: str, entry: _CacheEntry) -> None:
        now = self.clock()
        with self._lock:
            # Evict expired entries opportunistically first.
            expired = [k for k, v in self._entries.items() if v.expires_at <= now]
            for k in expired:
                self._entries.pop(k, None)
            self._entries[key] = entry
            self._entries.move_to_end(key)
            while len(self._entries) > self.max_entries:
                self._entries.popitem(last=False)

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)


def _canonical_args(args: Any) -> str:
    return json.dumps(
        args if args is not None else {},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=repr,
    )


def _extract_trusted_scope(
    request: Any,
    explicit_tenant: str | None,
    explicit_project: str | None,
    instance_scope_id: str,
    scope_to_run: bool,
) -> tuple[str, str, str] | None:
    tenant_id = explicit_tenant
    project_id = explicit_project

    runtime = getattr(request, "runtime", None)
    server_info = getattr(runtime, "server_info", None)
    user = getattr(server_info, "user", None)
    if (not tenant_id or not project_id) and user is not None:
        try:
            facts = verified_delegation_from_user(user)
            tenant_id = tenant_id or facts.principal.tenant_id
            project_id = project_id or facts.principal.project_id
        except Exception:
            pass

    cfg: Mapping[str, Any] = {}
    try:
        loaded = get_config()
        if isinstance(loaded, Mapping):
            cfg = loaded
    except RuntimeError:
        cfg = {}

    if not tenant_id or not project_id:
        configurable = cfg.get("configurable")
        if (
            isinstance(configurable, Mapping)
            and configurable.get("langgraph_auth_user") is not None
        ):
            try:
                facts = verified_delegation_from_user(
                    configurable.get("langgraph_auth_user")
                )
                tenant_id = tenant_id or facts.principal.tenant_id
                project_id = project_id or facts.principal.project_id
            except Exception:
                pass

    if not tenant_id or not project_id:
        return None

    if not scope_to_run:
        return tenant_id, project_id, ""

    exec_info = getattr(runtime, "execution_info", None)
    run_id = getattr(exec_info, "run_id", None) or (cfg.get("metadata") or {}).get(
        "run_id"
    )
    return tenant_id, project_id, str(run_id) if run_id else instance_scope_id


class ReadOnlyToolCacheMiddleware(AgentMiddleware):
    """Short-TTL, tenant-scoped read-only tool result cache in awrap_tool_call/wrap_tool_call."""

    def __init__(
        self,
        *,
        allowed_tools: Iterable[str] = DEFAULT_CACHEABLE_READ_TOOLS,
        ttl_seconds: float = DEFAULT_TOOL_CACHE_TTL_SECONDS,
        max_entries: int = DEFAULT_TOOL_CACHE_MAX_ENTRIES,
        tenant_id: str | None = None,
        project_id: str | None = None,
        scope_to_run: bool = True,
        store: InMemoryToolCacheStore | None = None,
        clock: Callable[[], float] = time.monotonic,
        enabled: bool | None = None,
        graph_key: str = "agent",
    ) -> None:
        super().__init__()
        self.allowed_tools = (
            frozenset(str(name) for name in allowed_tools) - _FORBIDDEN_WRITE_TOOLS
        )
        self.ttl_seconds = max(0.0, float(ttl_seconds))
        self.tenant_id = tenant_id
        self.project_id = project_id
        self.scope_to_run = bool(scope_to_run)
        self.clock = clock
        self.store = store or InMemoryToolCacheStore(
            max_entries=max_entries, clock=clock
        )
        self._enabled_override = enabled
        self.graph_key = graph_key
        self._instance_scope_id = uuid.uuid4().hex

    @property
    def enabled(self) -> bool:
        if self._enabled_override is not None:
            return self._enabled_override
        return tool_cache_enabled()

    def _build_cache_key(self, request: Any, tool_name: str, args: Any) -> str | None:
        if (
            not self.enabled
            or self.ttl_seconds <= 0
            or tool_name not in self.allowed_tools
        ):
            return None
        scope = _extract_trusted_scope(
            request,
            self.tenant_id,
            self.project_id,
            self._instance_scope_id,
            self.scope_to_run,
        )
        if scope is None:
            return None
        tenant, project, run_scope = scope
        raw_key = f"{tenant}\x1f{project}\x1f{run_scope}\x1f{tool_name}\x1f{_canonical_args(args)}"
        return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()

    def _make_hit_message(
        self, entry: _CacheEntry, *, tool_call_id: str, tool_name: str
    ) -> ToolMessage:
        extra = dict(entry.additional_kwargs)
        extra["tool_cache_hit"] = True
        kwargs: dict[str, Any] = {
            "content": copy.deepcopy(entry.content),
            "tool_call_id": tool_call_id,
            "name": tool_name,
            "additional_kwargs": extra,
        }
        if entry.artifact is not None:
            kwargs["artifact"] = copy.deepcopy(entry.artifact)
        log_context_metric(
            {
                "event": "runtime.tool_cache.hit",
                "graph_key": self.graph_key,
                "tool_name": tool_name,
            }
        )
        return ToolMessage(**kwargs)

    def _maybe_store(self, key: str, result: Any) -> None:
        if not isinstance(result, ToolMessage):
            return
        if str(getattr(result, "status", "success") or "success").lower() == "error":
            return
        entry = _CacheEntry(
            content=copy.deepcopy(result.content),
            artifact=copy.deepcopy(getattr(result, "artifact", None)),
            additional_kwargs=copy.deepcopy(
                dict(getattr(result, "additional_kwargs", None) or {})
            ),
            expires_at=self.clock() + self.ttl_seconds,
        )
        self.store.set(key, entry)

    def wrap_tool_call(self, request, handler):
        tool_call = request.tool_call
        tool_name = str(tool_call.get("name") or "")
        key = self._build_cache_key(request, tool_name, tool_call.get("args"))
        if key is not None:
            cached = self.store.get(key)
            if cached is not None:
                return self._make_hit_message(
                    cached,
                    tool_call_id=str(tool_call.get("id") or ""),
                    tool_name=tool_name,
                )
        result = handler(request)
        if key is not None:
            self._maybe_store(key, result)
        return result

    async def awrap_tool_call(self, request, handler):
        tool_call = request.tool_call
        tool_name = str(tool_call.get("name") or "")
        key = self._build_cache_key(request, tool_name, tool_call.get("args"))
        if key is not None:
            cached = self.store.get(key)
            if cached is not None:
                return self._make_hit_message(
                    cached,
                    tool_call_id=str(tool_call.get("id") or ""),
                    tool_name=tool_name,
                )
        result = await handler(request)
        if key is not None:
            self._maybe_store(key, result)
        return result


__all__ = [
    "DEFAULT_CACHEABLE_READ_TOOLS",
    "DEFAULT_TOOL_CACHE_MAX_ENTRIES",
    "DEFAULT_TOOL_CACHE_TTL_SECONDS",
    "InMemoryToolCacheStore",
    "ReadOnlyToolCacheMiddleware",
    "tool_cache_enabled",
]

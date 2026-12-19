"""Event-loop-scoped, origin-isolated async HTTP transport pool for Runtime Service."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from urllib.parse import urlsplit
from weakref import WeakKeyDictionary

import httpx

logger = logging.getLogger(__name__)

_PoolKey = tuple[str, str, bool, bool]
_ORIGINAL_HTTPX_ASYNC_CLIENT = httpx.AsyncClient
_LOOP_CLIENTS: WeakKeyDictionary[
    asyncio.AbstractEventLoop, dict[_PoolKey, httpx.AsyncClient]
] = WeakKeyDictionary()

DEFAULT_MAX_CONNECTIONS = 64
DEFAULT_MAX_KEEPALIVE_CONNECTIONS = 16
DEFAULT_KEEPALIVE_EXPIRY_SECONDS = 45.0


class _StatelessCookies(httpx.Cookies):
    """Disable cookie extraction and replay across tenants on shared transports."""

    def extract_cookies(self, response: httpx.Response) -> None:  # noqa: ARG002
        return None

    def set_cookie_header(self, request: httpx.Request) -> None:  # noqa: ARG002
        return None


def _normalize_origin(url: str) -> tuple[str, str]:
    parsed = urlsplit(url.strip())
    scheme = (parsed.scheme or "https").lower()
    netloc = parsed.netloc.lower()
    if not netloc:
        return scheme, "__default__"
    return scheme, netloc


def _build_pooled_client(
    *,
    timeout: float | httpx.Timeout,
    trust_env: bool,
    verify: bool,
    max_connections: int,
    max_keepalive_connections: int,
    keepalive_expiry: float,
    client_factory: Callable[..., httpx.AsyncClient] | None = None,
) -> httpx.AsyncClient:
    factory = client_factory or _ORIGINAL_HTTPX_ASYNC_CLIENT
    client = factory(
        timeout=timeout,
        trust_env=trust_env,
        verify=verify,
        follow_redirects=False,
        limits=httpx.Limits(
            max_connections=max_connections,
            max_keepalive_connections=max_keepalive_connections,
            keepalive_expiry=keepalive_expiry,
        ),
    )
    # Never inherit or replay Set-Cookie state between tenants sharing an origin.
    if hasattr(client, "_cookies"):
        client._cookies = _StatelessCookies()
    return client


def is_httpx_client_patched() -> bool:
    """Return True when tests monkeypatched httpx.AsyncClient globally."""
    return httpx.AsyncClient is not _ORIGINAL_HTTPX_ASYNC_CLIENT


def get_shared_async_client(
    url: str,
    *,
    trust_env: bool = False,
    verify: bool = True,
    timeout: float | httpx.Timeout = 10.0,
    max_connections: int = DEFAULT_MAX_CONNECTIONS,
    max_keepalive_connections: int = DEFAULT_MAX_KEEPALIVE_CONNECTIONS,
    keepalive_expiry: float = DEFAULT_KEEPALIVE_EXPIRY_SECONDS,
    client_factory: Callable[..., httpx.AsyncClient] | None = None,
) -> httpx.AsyncClient:
    """Return an event-loop & origin-isolated AsyncClient with no shared auth/cookies.

    Must be called from within a running asyncio event loop.
    """
    loop = asyncio.get_running_loop()
    scheme, netloc = _normalize_origin(url)
    key: _PoolKey = (scheme, netloc, bool(trust_env), bool(verify))
    bucket = _LOOP_CLIENTS.get(loop)
    if bucket is None:
        bucket = {}
        _LOOP_CLIENTS[loop] = bucket

    existing = bucket.get(key)
    if existing is not None and not getattr(existing, "is_closed", False):
        return existing

    client = _build_pooled_client(
        timeout=timeout,
        trust_env=trust_env,
        verify=verify,
        max_connections=max_connections,
        max_keepalive_connections=max_keepalive_connections,
        keepalive_expiry=keepalive_expiry,
        client_factory=client_factory,
    )
    bucket[key] = client
    return client


def maybe_shared_async_client(
    url: str | None,
    *,
    trust_env: bool = False,
    verify: bool = True,
    timeout: float | httpx.Timeout = 10.0,
    max_connections: int = DEFAULT_MAX_CONNECTIONS,
    max_keepalive_connections: int = DEFAULT_MAX_KEEPALIVE_CONNECTIONS,
    keepalive_expiry: float = DEFAULT_KEEPALIVE_EXPIRY_SECONDS,
) -> httpx.AsyncClient | None:
    """Best-effort lookup that safely returns None outside a running event loop or when mocked."""
    if not url or is_httpx_client_patched():
        return None
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return None
    return get_shared_async_client(
        url,
        trust_env=trust_env,
        verify=verify,
        timeout=timeout,
        max_connections=max_connections,
        max_keepalive_connections=max_keepalive_connections,
        keepalive_expiry=keepalive_expiry,
    )


async def close_shared_async_clients() -> int:
    """Close pooled clients bound to the current running event loop."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return 0
    bucket = _LOOP_CLIENTS.pop(loop, None)
    if not bucket:
        return 0
    closed = 0
    for client in list(bucket.values()):
        try:
            if not getattr(client, "is_closed", False):
                await client.aclose()
                closed += 1
        except Exception:  # pragma: no cover - shutdown cleanup is best-effort
            logger.debug("failed to close shared httpx client", exc_info=True)
    return closed


__all__ = [
    "DEFAULT_KEEPALIVE_EXPIRY_SECONDS",
    "DEFAULT_MAX_CONNECTIONS",
    "DEFAULT_MAX_KEEPALIVE_CONNECTIONS",
    "close_shared_async_clients",
    "get_shared_async_client",
    "is_httpx_client_patched",
    "maybe_shared_async_client",
]

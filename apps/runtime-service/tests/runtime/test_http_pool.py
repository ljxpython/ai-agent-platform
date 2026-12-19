from __future__ import annotations

import asyncio

import httpx
import pytest

from runtime_service.runtime import (
    AgentDefaults,
    RuntimeContext,
    RuntimePolicy,
    RuntimePrincipal,
    build_model,
    close_shared_async_clients,
    get_shared_async_client,
    maybe_shared_async_client,
    modeling,
    resolve_runtime_config,
)


def _resolved(model_id: str):
    return resolve_runtime_config(
        principal=RuntimePrincipal("u", "t", "p", "developer", ()),
        context=RuntimeContext(),
        policy=RuntimePolicy("p1", (model_id,), (), "test-tools-v2"),
        defaults=AgentDefaults(
            model_id=model_id,
            system_prompt="prompt",
            prompt_version="v1",
            temperature=0,
            max_tokens=100,
        ),
    )


def test_maybe_shared_async_client_returns_none_without_running_loop() -> None:
    assert maybe_shared_async_client("https://api.deepseek.com/v1") is None


def test_shared_async_client_pools_by_origin_and_isolates_across_origins() -> None:
    async def scenario() -> None:
        try:
            a1 = get_shared_async_client("https://gateway-a.test/v1/chat")
            a2 = get_shared_async_client("https://GATEWAY-A.test/v1/embeddings")
            b = get_shared_async_client("https://gateway-b.test/v1/chat")
            diff_port = get_shared_async_client("https://gateway-a.test:8443/v1")
            diff_trust = get_shared_async_client(
                "https://gateway-a.test/v1", trust_env=True
            )
            assert a1 is a2
            assert a1 is not b
            assert a1 is not diff_port
            assert a1 is not diff_trust
            assert not a1.is_closed
        finally:
            closed = await close_shared_async_clients()
            assert closed >= 4

    asyncio.run(scenario())


def test_shared_async_client_isolates_event_loops_and_replaces_closed() -> None:
    async def capture_id() -> int:
        c = get_shared_async_client("https://loop-iso.test/v1")
        ident = id(c)
        await close_shared_async_clients()
        return ident

    id_loop_1 = asyncio.run(capture_id())
    id_loop_2 = asyncio.run(capture_id())
    assert id_loop_1 != id_loop_2

    async def closed_replacement() -> None:
        c1 = get_shared_async_client("https://closed-replace.test/v1")
        await c1.aclose()
        c2 = get_shared_async_client("https://closed-replace.test/v1")
        assert c2 is not c1
        assert not c2.is_closed
        await close_shared_async_clients()

    asyncio.run(closed_replacement())


def test_shared_async_client_disables_cross_tenant_cookies() -> None:
    async def scenario() -> None:
        seen_cookies: list[str | None] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen_cookies.append(request.headers.get("cookie"))
            return httpx.Response(
                200,
                headers={"Set-Cookie": "tenant_session=secret-token; Path=/; HttpOnly"},
                json={"ok": True},
            )

        client = get_shared_async_client(
            "https://cookie-check.test/v1",
            client_factory=lambda **kw: httpx.AsyncClient(
                transport=httpx.MockTransport(handler), **kw
            ),
        )
        try:
            r1 = await client.get("https://cookie-check.test/v1/one")
            r2 = await client.get("https://cookie-check.test/v1/two")
            assert r1.status_code == 200 and r2.status_code == 200
            assert seen_cookies == [None, None]
            assert len(client.cookies) == 0
        finally:
            await close_shared_async_clients()

    asyncio.run(scenario())


def test_build_model_shares_http_pool_across_byok_keys_without_leaking_auth() -> None:
    async def scenario() -> None:
        try:
            resolved = _resolved("openai:gpt-4o")
            m1 = build_model(
                resolved,
                connection={
                    "provider": "openai",
                    "protocol": "openai",
                    "model": "gpt-4o",
                    "base_url": "https://byok-shared.test/v1",
                    "api_key": "tenant-a-secret",
                },
            )
            m2 = build_model(
                resolved,
                connection={
                    "provider": "openai",
                    "protocol": "openai",
                    "model": "gpt-4o",
                    "base_url": "https://byok-shared.test/v1",
                    "api_key": "tenant-b-secret",
                },
            )
            m_other = build_model(
                resolved,
                connection={
                    "provider": "deepseek",
                    "protocol": "deepseek",
                    "model": "deepseek-chat",
                    "base_url": "https://other-gateway.test/v1",
                    "api_key": "tenant-c-secret",
                },
            )
            assert m1.root_async_client._client is m2.root_async_client._client
            assert m1.root_async_client._client is not m_other.root_async_client._client
            assert (
                m1.root_async_client.auth_headers["Authorization"]
                == "Bearer tenant-a-secret"
            )
            assert (
                m2.root_async_client.auth_headers["Authorization"]
                == "Bearer tenant-b-secret"
            )
            assert "authorization" not in {
                k.lower() for k in m1.root_async_client._client.headers
            }
        finally:
            await close_shared_async_clients()

    asyncio.run(scenario())


def test_fetch_model_bundle_reuses_shared_client_without_closing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def scenario() -> None:
        payload = {
            "model_id": "model",
            "provider": "deepseek",
            "protocol": "deepseek",
            "model": "chat",
            "base_url": "https://model.test/v1",
            "api_key": "secret-key",
            "context_window_tokens": 12000,
        }

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=payload)

        real_client = get_shared_async_client(
            "http://platform-pooled.test/model-config",
            trust_env=False,
            timeout=10.0,
            client_factory=lambda **kw: httpx.AsyncClient(
                transport=httpx.MockTransport(handler), **kw
            ),
        )
        monkeypatch.setenv(
            "PLATFORM_RUNTIME_MODEL_CONFIG_URL",
            "http://platform-pooled.test/model-config",
        )
        try:
            b1 = await modeling.fetch_model_bundle(
                "opaque-ref-1", model_id="model", project_id="proj-1"
            )
            b2 = await modeling.fetch_model_bundle(
                "opaque-ref-2", model_id="model", project_id="proj-2"
            )
            assert b1.primary is not None and b2.primary is not None
            assert not real_client.is_closed
            assert (
                get_shared_async_client(
                    "http://platform-pooled.test/model-config", trust_env=False
                )
                is real_client
            )
        finally:
            await close_shared_async_clients()

    asyncio.run(scenario())

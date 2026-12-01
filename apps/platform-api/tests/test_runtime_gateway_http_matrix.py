"""Every public gateway route must preserve scope and fail before SSE starts."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import httpx
from fastapi import FastAPI

from platform_api.config import Settings
from platform_api.core.context.models import ActorContext
from platform_api.core.errors import (
    ForbiddenError,
    UpstreamServiceError,
    register_exception_handlers,
)
from platform_api.modules.runtime_gateway.application.ports import BinaryPayload
from platform_api.modules.runtime_gateway.application.service import (
    RuntimeGatewayService,
)
from platform_api.modules.runtime_gateway.presentation.http import (
    get_actor_context,
    get_runtime_gateway_service,
    router,
)
from tests.thread_acl_fixture import thread_acl_factory

# Explicit inventory: a newly exposed route must receive a matrix case.
CASES = [
    ("DELETE", "/threads/{thread_id}/takeover", "end_thread_takeover"),
    ("PUT", "/threads/{thread_id}/shares", "share_thread"),
    ("POST", "/threads/{thread_id}/takeover", "takeover_thread"),
    ("POST", "/threads/{thread_id}/terminals", "thread_terminal"),
    ("GET", "/threads/{thread_id}/terminals", "thread_terminal"),
    ("GET", "/threads/{thread_id}/terminals/{terminal_id}/output", "thread_terminal"),
    ("POST", "/threads/{thread_id}/terminals/{terminal_id}/input", "thread_terminal"),
    ("POST", "/threads/{thread_id}/terminals/{terminal_id}/resize", "thread_terminal"),
    ("DELETE", "/threads/{thread_id}/terminals/{terminal_id}", "thread_terminal"),
    ("GET", "/info", "get_info"),
    ("POST", "/graphs/search", "search_graphs"),
    ("POST", "/graphs/count", "count_graphs"),
    ("POST", "/threads", "create_thread"),
    ("POST", "/threads/search", "search_threads"),
    ("POST", "/threads/count", "count_threads"),
    ("GET", "/threads/{thread_id}", "get_thread"),
    ("POST", "/threads/{thread_id}/reconcile", "reconcile_pending_thread"),
    ("DELETE", "/threads/{thread_id}", "delete_thread"),
    ("PATCH", "/threads/{thread_id}", "update_thread"),
    ("POST", "/threads/{thread_id}/title/summarize", "summarize_thread_title"),
    ("POST", "/threads/{thread_id}/fork", "fork_thread"),
    ("PATCH", "/threads/{thread_id}/access-policy", "update_thread_access_policy"),
    ("GET", "/threads/{thread_id}/state", "get_thread_state"),
    ("POST", "/threads/{thread_id}/state/checkpoint", "get_thread_state"),
    ("POST", "/threads/{thread_id}/state", "update_thread_state"),
    ("POST", "/threads/{thread_id}/history", "get_thread_history"),
    ("POST", "/threads/{thread_id}/runs", "create_thread_run"),
    ("POST", "/threads/{thread_id}/runs/queue", "manage_thread_run_queue"),
    ("POST", "/threads/{thread_id}/runs/stream", "stream_thread_run"),
    ("POST", "/threads/{thread_id}/commands", "send_thread_command"),
    ("POST", "/threads/{thread_id}/stream/events", "stream_thread_events"),
    ("GET", "/threads/{thread_id}/runs/{run_id}", "get_thread_run"),
    ("GET", "/threads/{thread_id}/runs", "list_thread_runs"),
    ("GET", "/threads/{thread_id}/runs/{run_id}/join", "join_thread_run"),
    ("GET", "/threads/{thread_id}/runs/{run_id}/stream", "join_thread_run_stream"),
    ("POST", "/threads/{thread_id}/runs/{run_id}/cancel", "cancel_thread_run"),
    ("GET", "/threads/{thread_id}/messages", "list_thread_messages"),
    ("POST", "/threads/{thread_id}/messages", "enqueue_thread_message"),
    ("PUT", "/threads/{thread_id}/images/uploads/{sha256}", "upload_thread_image"),
    ("GET", "/threads/{thread_id}/images/content", "read_thread_image"),
    ("PUT", "/threads/{thread_id}/files/uploads/{sha256}", "upload_thread_file"),
    ("GET", "/threads/{thread_id}/files/content", "read_thread_file"),
    ("GET", "/threads/{thread_id}/capabilities", "get_thread_capabilities"),
    ("GET", "/threads/{thread_id}/workspace/tree", "thread_workspace"),
    ("GET", "/threads/{thread_id}/workspace/content", "thread_workspace"),
    ("GET", "/threads/{thread_id}/workspace/preview", "thread_workspace"),
    ("GET", "/threads/{thread_id}/workspace/zip", "thread_workspace"),
    ("GET", "/threads/{thread_id}/artifacts", "thread_workspace"),
    ("GET", "/threads/{thread_id}/dear/{resource}", "dear_governance"),
    ("POST", "/threads/{thread_id}/dear/{resource}", "dear_governance"),
]


def terminal_payload(path):
    if path.endswith("/terminals"):
        return {
            "request_id": "00000000-0000-4000-8000-000000000001",
            "acknowledge_execution": True,
            "rows": 24,
            "cols": 80,
        }
    if path.endswith("/input"):
        return {"data_base64": "eA==", "sequence": 0}
    return {"rows": 24, "cols": 80}


def governance_payload(name):
    if name == "share_thread":
        return {"actions": ["read"]}
    return {
        "category": "user_support",
        "reason": "Explicit user requested support",
        "reference": "CASE-1",
        "duration_minutes": 15,
    }


class GatewayHttpMatrixTest(unittest.IsolatedAsyncioTestCase):
    def test_platform_role_is_preserved_in_runtime_delegation(self):
        request = SimpleNamespace(
            app=SimpleNamespace(
                state=SimpleNamespace(settings=Settings(), db_session_factory=None)
            ),
            state=SimpleNamespace(
                platform_context=SimpleNamespace(
                    project=SimpleNamespace(project_id="project-1"),
                    tenant=SimpleNamespace(tenant_id="tenant-1"),
                    request=SimpleNamespace(request_id="request-1", trace_id="trace-1"),
                ),
            ),
            path_params={},
        )
        cases = (
            (("platform_super_admin",), "platform_super_admin"),
            (("platform_operator",), "platform_operator"),
            ((), "project_admin"),
        )
        for platform_roles, expected_role in cases:
            with self.subTest(platform_roles=platform_roles):
                actor = ActorContext(
                    user_id="user-1",
                    platform_roles=platform_roles,
                    project_roles={"project-1": ("project_admin",)},
                )
                with (
                    patch(
                        "platform_api.modules.runtime_gateway.presentation.http.RuntimePolicyOverlayService"
                    ) as policy_factory,
                    patch(
                        "platform_api.modules.runtime_gateway.presentation.http.create_runtime_delegation_token",
                        return_value="token",
                    ) as sign,
                ):
                    policy_factory.return_value.build_delegation_policy.return_value = {
                        "version": "policy-1",
                        "allowed_model_ids": [],
                    }
                    service = get_runtime_gateway_service(request, actor)
                    self.assertEqual(sign.call_args.kwargs["role"], expected_role)
                    service._delegation_headers_factory(
                        project_id="project-1",
                        agent_key="",
                        thread_id=None,
                        context_hash="context-hash",
                        operation="read",
                    )
                    self.assertEqual(sign.call_args.kwargs["role"], expected_role)

    async def test_create_unconfirmed_returns_reconciliation_identity(self):
        app = FastAPI()
        app.include_router(router)
        register_exception_handlers(app)
        thread_id = "11111111-1111-4111-8111-111111111111"
        service = SimpleNamespace(create_thread=AsyncMock())
        app.dependency_overrides[get_actor_context] = lambda: SimpleNamespace(
            user_id="user-1"
        )
        app.dependency_overrides[get_runtime_gateway_service] = lambda: service

        @app.middleware("http")
        async def scope(request, call_next):
            request.state.platform_context = SimpleNamespace(
                project=SimpleNamespace(project_id="project-1")
            )
            return await call_next(request)

        for status in (503, 504):
            error = UpstreamServiceError(
                "Thread provisioning is unconfirmed",
                upstream="runtime",
                status_code=status,
            )
            error.extra.update(
                {
                    "thread_id": thread_id,
                    "reconcile_path": f"/api/langgraph/threads/{thread_id}/reconcile",
                }
            )
            service.create_thread.side_effect = error
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                response = await client.post(
                    "/api/langgraph/threads",
                    headers={"x-project-id": "project-1"},
                    json={},
                )
            self.assertEqual(response.status_code, status)
            self.assertEqual(response.json()["error"]["extra"]["thread_id"], thread_id)
            self.assertEqual(
                response.json()["error"]["extra"]["reconcile_path"],
                f"/api/langgraph/threads/{thread_id}/reconcile",
            )

    async def test_public_route_inventory_and_boundaries(self):
        self.assertEqual(
            {
                (method, route.path.removeprefix("/api/langgraph"))
                for route in router.routes
                for method in route.methods
            },
            {(method, path) for method, path, _ in CASES}
            | {
                ("GET", "/dear/memory"),
                ("POST", "/dear/memory"),
                ("GET", "/dear/skills"),
                ("POST", "/dear/skills/custom"),
                ("PUT", "/dear/skills/custom/{slug}"),
                ("PATCH", "/dear/skills/custom/{slug}"),
                ("DELETE", "/dear/skills/custom/{slug}"),
                ("GET", "/dear/skills/{source}/{slug}"),
                ("GET", "/dear/skills/{source}/{slug}/content"),
                ("GET", "/suggestions/config"),
                ("POST", "/threads/{thread_id}/suggestions"),
                ("GET", "/threads/{thread_id}/runs/{run_id}/diagnostics"),
                ("GET", "/threads/{thread_id}/runs/{run_id}/execution-evidence"),
                ("GET", "/threads/{thread_id}/runs/{run_id}/usage"),
                ("GET", "/threads/{thread_id}/usage"),
                ("GET", "/threads/{thread_id}/traces"),
                ("POST", "/threads/{thread_id}/cancel"),
                ("GET", "/threads/{thread_id}/stop-requests"),
                ("GET", "/threads/{thread_id}/stop-requests/{stop_id}"),
                ("GET", "/threads/{thread_id}/background-tasks"),
                ("GET", "/threads/{thread_id}/background-tasks/{task_id}"),
                ("GET", "/threads/{thread_id}/background-tasks/{task_id}/output"),
                ("POST", "/threads/{thread_id}/background-tasks/{task_id}/cancel"),
                ("POST", "/threads/{thread_id}/activity"),
            },
        )
        app = FastAPI()
        app.include_router(router)
        register_exception_handlers(app)
        actor = SimpleNamespace(user_id="user-1")
        service = SimpleNamespace()
        app.dependency_overrides[get_actor_context] = lambda: actor
        app.dependency_overrides[get_runtime_gateway_service] = lambda: service

        @app.middleware("http")
        async def scope(request, call_next):
            request.state.platform_context = SimpleNamespace(
                project=SimpleNamespace(project_id=request.headers.get("x-project-id")),
                request=SimpleNamespace(request_id="request-1", trace_id="trace-1"),
            )
            return await call_next(request)

        async def events():
            yield b'data: {"visible":"yes","runtime_model_ref":"opaque"}\n\n'

        async def protocol_events():
            yield b'data: {"type":"event","seq":1,"event_id":"fixture-1","method":"values","params":{"thread_id":"thread-1","run_id":"run-1","namespace":[],"data":{"visible":"yes","runtime_model_ref":"opaque"}}}\n\n'

        async def image_bytes():
            yield b"yes-image-bytes"

        async def file_bytes():
            yield b"yes-file-bytes"

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            for method, path, name in CASES:
                for outcome in ("success", "forbidden", "missing_scope"):
                    with self.subTest(route=path, method=method, outcome=outcome):
                        streaming = name in {
                            "stream_thread_run",
                            "stream_thread_events",
                            "join_thread_run_stream",
                        }
                        if name == "read_thread_image":
                            ret_val = BinaryPayload(
                                body=image_bytes(),
                                content_type="image/png",
                            )
                        elif name == "read_thread_file" or path.endswith(
                            (
                                "/workspace/content",
                                "/workspace/preview",
                                "/workspace/zip",
                            )
                        ):
                            ret_val = BinaryPayload(
                                body=file_bytes(),
                                content_type="application/pdf",
                            )
                        elif streaming:
                            ret_val = (
                                protocol_events()
                                if name == "stream_thread_events"
                                else events()
                            )
                        else:
                            ret_val = {
                                "visible": "yes",
                                "nested": {"runtime_model_ref": "opaque"},
                            }
                        callback = AsyncMock(return_value=ret_val)
                        if outcome == "forbidden":
                            callback.side_effect = ForbiddenError(
                                code="scope_denied", message="Denied"
                            )
                        setattr(service, name, callback)
                        headers = {"Idempotency-Key": "request-1"}
                        if outcome != "missing_scope":
                            headers["x-project-id"] = "project-1"
                        if method == "PUT" and ("images" in path or "files" in path):
                            headers["content-type"] = (
                                "application/pdf" if "files" in path else "image/png"
                            )
                            headers["content-length"] = "10"
                        post_payload = (
                            governance_payload(name)
                            if name in {"share_thread", "takeover_thread"}
                            else terminal_payload(path)
                            if name == "thread_terminal"
                            else {"checkpoint_id": "checkpoint-1"}
                            if name == "fork_thread"
                            else {"access_policy": "workspace_write"}
                            if name == "update_thread_access_policy"
                            else {"title": "new-title"}
                            if name == "update_thread"
                            else {"content": "hello"}
                            if path.endswith("/messages")
                            else {"probe": "body"}
                        )
                        url_path = "/api/langgraph" + path.format(
                            thread_id="thread-1",
                            run_id="run-1",
                            sha256="a" * 64,
                            resource="memory",
                            terminal_id="terminal-1",
                        )
                        req_params = (
                            {"path": "/workspace/uploads/test.png"}
                            if name == "read_thread_image"
                            else {"path": "/workspace/uploads/test.pdf"}
                            if name in {"read_thread_file", "thread_workspace"}
                            else None
                        )
                        response = await client.request(
                            method,
                            url_path,
                            params=req_params,
                            json=post_payload
                            if method in {"POST", "PATCH"} or name == "share_thread"
                            else None,
                            content=b"0123456789"
                            if method == "PUT" and name != "share_thread"
                            else None,
                            headers=headers,
                        )
                        expected = {
                            "success": (
                                202
                                if (method == "POST" and path.endswith("/messages"))
                                else 200
                            ),
                            "forbidden": 403,
                            "missing_scope": 400,
                        }[outcome]
                        self.assertEqual(response.status_code, expected, response.text)
                        if outcome == "missing_scope":
                            callback.assert_not_awaited()
                            continue
                        callback.assert_awaited_once()
                        kwargs = callback.call_args.kwargs
                        self.assertIs(kwargs["actor"], actor)
                        self.assertEqual(kwargs["project_id"], "project-1")
                        for key in ("thread_id", "run_id", "sha256"):
                            if "{" + key + "}" in path:
                                expected_val = (
                                    "a" * 64
                                    if key == "sha256"
                                    else key.replace("_id", "-1")
                                )
                                self.assertEqual(kwargs[key], expected_val)
                        if method == "POST":
                            if name == "fork_thread":
                                self.assertEqual(
                                    kwargs["checkpoint_id"], "checkpoint-1"
                                )
                                self.assertIsNone(kwargs["title"])
                            elif name == "get_thread_state":
                                self.assertEqual(kwargs["params"], post_payload)
                            elif name not in {
                                "takeover_thread",
                                "reconcile_pending_thread",
                            }:
                                self.assertEqual(kwargs["payload"], post_payload)
                        if name in {
                            "create_thread_run",
                            "stream_thread_run",
                            "send_thread_command",
                            "enqueue_thread_message",
                        }:
                            self.assertEqual(kwargs["idempotency_key"], "request-1")
                        if outcome == "success":
                            self.assertIn("yes", response.text)
                            self.assertNotIn("opaque", response.text)
                            self.assertNotIn("runtime_model_ref", response.text)
                        else:
                            self.assertEqual(
                                response.json()["error"]["code"], "scope_denied"
                            )
                            self.assertNotIn(
                                "text/event-stream", response.headers["content-type"]
                            )

            # Exercise real authorization for every route, not a mocked rejection.
            upstream = Mock()
            session_factory = Mock()
            service = RuntimeGatewayService(
                session_factory=session_factory, upstream=upstream
            )
            for principal, expected in (
                (ActorContext(), 401),
                (ActorContext(user_id="outsider"), 403),
            ):
                actor = principal
                for method, path, name in CASES:
                    with self.subTest(route=path, principal=principal.user_id):
                        url_path = "/api/langgraph" + path.format(
                            thread_id="thread-1",
                            run_id="run-1",
                            sha256="a" * 64,
                            resource="memory",
                            terminal_id="terminal-1",
                        )
                        req_params = (
                            {"path": "/workspace/uploads/test.png"}
                            if name == "read_thread_image"
                            else {"path": "/workspace/uploads/test.pdf"}
                            if name in {"read_thread_file", "thread_workspace"}
                            else None
                        )
                        headers = {
                            "x-project-id": "project-1",
                            "Idempotency-Key": "request-1",
                        }
                        if method == "PUT" and ("images" in path or "files" in path):
                            headers["content-type"] = (
                                "application/pdf" if "files" in path else "image/png"
                            )
                            headers["content-length"] = "10"
                        response = await client.request(
                            method,
                            url_path,
                            params=req_params,
                            json=(
                                governance_payload(name)
                                if name in {"share_thread", "takeover_thread"}
                                else terminal_payload(path)
                                if name == "thread_terminal"
                                else {"checkpoint_id": "checkpoint-1"}
                                if name == "fork_thread"
                                else {"access_policy": "review"}
                                if name == "update_thread_access_policy"
                                else {"title": "new-title"}
                                if name == "update_thread"
                                else {}
                            )
                            if method in {"POST", "PATCH"} or name == "share_thread"
                            else None,
                            content=b"0123456789"
                            if method == "PUT" and name != "share_thread"
                            else None,
                            headers=headers,
                        )
                        self.assertEqual(response.status_code, expected, response.text)
            self.assertEqual(upstream.mock_calls, [])
            session_factory.assert_not_called()

            # A caller authorized for project-1 still cannot touch another project's thread.
            service._prepare_project_scope = Mock()
            service._delegation_headers_factory = Mock(
                return_value={"authorization": "Bearer scoped"}
            )
            upstream.get_thread = AsyncMock(
                return_value={
                    "thread_id": "thread-1",
                    "metadata": {"project_id": "other-project"},
                }
            )
            upstream.with_forwarded_headers = Mock(return_value=upstream)
            actor = ActorContext(
                user_id="member", project_roles={"project-1": ("project_admin",)}
            )
            service._session_factory = thread_acl_factory(
                self, actor=actor, project_id="project-1"
            )
            for method, path, name in CASES:
                if "{thread_id}" not in path or name in {
                    "takeover_thread",
                    "end_thread_takeover",
                }:
                    continue
                with self.subTest(cross_project=path, method=method):
                    url_path = "/api/langgraph" + path.format(
                        thread_id="thread-1",
                        run_id="run-1",
                        sha256="a" * 64,
                        resource="memory",
                        terminal_id="terminal-1",
                    )
                    req_params = (
                        {"path": "/workspace/uploads/test.png"}
                        if name == "read_thread_image"
                        else {"path": "/workspace/uploads/test.pdf"}
                        if name in {"read_thread_file", "thread_workspace"}
                        else None
                    )
                    headers = {
                        "x-project-id": "project-1",
                        "Idempotency-Key": "request-1",
                    }
                    if method == "PUT" and ("images" in path or "files" in path):
                        headers["content-type"] = (
                            "application/pdf" if "files" in path else "image/png"
                        )
                        headers["content-length"] = "10"
                    response = await client.request(
                        method,
                        url_path,
                        params=req_params,
                        json=(
                            governance_payload(name)
                            if name == "share_thread"
                            else terminal_payload(path)
                            if name == "thread_terminal"
                            else {"checkpoint_id": "checkpoint-1"}
                            if name == "fork_thread"
                            else {"access_policy": "review"}
                            if name == "update_thread_access_policy"
                            else {"title": "new-title"}
                            if name == "update_thread"
                            else {}
                        )
                        if method in {"POST", "PATCH"} or name == "share_thread"
                        else None,
                        content=b"0123456789"
                        if method == "PUT" and name != "share_thread"
                        else None,
                        headers=headers,
                    )
                    self.assertEqual(response.status_code, 403, response.text)
                    self.assertEqual(
                        response.json()["error"]["code"], "thread_project_denied"
                    )
            self.assertTrue(
                all(
                    call[0] in {"get_thread", "with_forwarded_headers"}
                    for call in upstream.mock_calls
                )
            )

            service = SimpleNamespace()
            queries = [
                (
                    "/state?subgraphs=true&checkpoint_id=checkpoint-1",
                    "get_thread_state",
                    {"subgraphs": True, "checkpoint_id": "checkpoint-1"},
                ),
                (
                    "/runs?limit=7&offset=2&status=success&select=run_id&select=status",
                    "list_thread_runs",
                    {
                        "limit": 7,
                        "offset": 2,
                        "status": "success",
                        "select": ["run_id", "status"],
                    },
                ),
                (
                    "/runs/run-1/stream?cancel_on_disconnect=false&stream_mode=values&last_event_id=12",
                    "join_thread_run_stream",
                    {
                        "cancel_on_disconnect": False,
                        "stream_mode": "values",
                        "last_event_id": "12",
                    },
                ),
            ]
            for suffix, name, params in queries:
                with self.subTest(query=suffix):
                    callback = AsyncMock(
                        return_value=events() if name.endswith("stream") else {}
                    )
                    setattr(service, name, callback)
                    response = await client.get(
                        "/api/langgraph/threads/thread-1" + suffix,
                        headers={"x-project-id": "project-1"},
                    )
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertEqual(callback.call_args.kwargs["params"], params)

    async def test_reserved_thread_path_keywords_return_404(self) -> None:
        app = FastAPI()
        app.include_router(router)
        register_exception_handlers(app)
        service = SimpleNamespace(get_thread=AsyncMock())
        app.dependency_overrides[get_actor_context] = lambda: SimpleNamespace(
            user_id="user-1"
        )
        app.dependency_overrides[get_runtime_gateway_service] = lambda: service

        @app.middleware("http")
        async def scope(request, call_next):
            request.state.platform_context = SimpleNamespace(
                project=SimpleNamespace(project_id="project-1")
            )
            return await call_next(request)

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            for keyword in (
                "state",
                "history",
                "runs",
                "search",
                "count",
                "reconcile",
                "copy",
            ):
                with self.subTest(keyword=keyword):
                    response = await client.get(
                        f"/api/langgraph/threads/{keyword}",
                        headers={"x-project-id": "project-1"},
                    )
                    self.assertEqual(response.status_code, 404, response.text)


if __name__ == "__main__":
    unittest.main()

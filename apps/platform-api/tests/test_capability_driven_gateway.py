"""Tests for capability-driven graph registration and gateway gating (no hardcoded graph lists)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from platform_api.core.context.models import ActorContext, ProjectContext
from platform_api.core.db import build_engine, build_session_factory, create_core_tables
from platform_api.core.errors import ConflictError
from platform_api.entrypoints.http.dependencies import (
    get_actor_context,
    get_project_context,
)
from platform_api.modules.agents.presentation.http import (
    get_assistants_service,
)
from platform_api.modules.agents.presentation.http import (
    router as agents_router,
)
from platform_api.modules.runtime_gateway.application.service import (
    RuntimeGatewayService,
)


class CapabilityDrivenGatewayTest(unittest.IsolatedAsyncioTestCase):
    async def test_get_graph_capabilities_http_endpoint_forwards_project_scoped_caps(
        self,
    ) -> None:
        app = FastAPI()
        app.include_router(agents_router)
        project_id = str(uuid4())
        actor = ActorContext(
            user_id=str(uuid4()),
            subject="user-1",
            project_roles={project_id: ("project_admin",)},
        )
        fake_service = SimpleNamespace(
            get_graph_capabilities=AsyncMock(
                return_value={
                    "graph_id": "enterprise_workflow_hybrid",
                    "plan_mode": False,
                    "message_queue": True,
                    "model_resilience": True,
                    "sync_durability": True,
                    "execution_modes": ["flash", "standard", "pro", "ultra"],
                    "default_execution_mode": "flash",
                }
            )
        )
        app.dependency_overrides[get_actor_context] = lambda: actor
        app.dependency_overrides[get_project_context] = lambda: ProjectContext(
            project_id=project_id
        )
        app.dependency_overrides[get_assistants_service] = lambda: fake_service

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            resp = await client.get(
                "/api/graphs/enterprise_workflow_hybrid/capabilities",
                headers={"x-project-id": project_id},
            )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["graph_id"], "enterprise_workflow_hybrid")
        self.assertEqual(body["default_execution_mode"], "flash")
        self.assertTrue(body["message_queue"])
        fake_service.get_graph_capabilities.assert_awaited_once_with(
            actor=actor,
            graph_id="enterprise_workflow_hybrid",
            project_id=project_id,
        )

    async def test_gateway_queue_durability_and_default_mode_follow_capabilities(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            engine = build_engine(f"sqlite:///{Path(tmp) / 'gw.db'}")
            self.addCleanup(engine.dispose)
            create_core_tables(engine)
            factory = build_session_factory(engine)
            project_id = str(uuid4())
            actor = ActorContext(
                user_id=str(uuid4()),
                subject="user-1",
                project_roles={project_id: ("project_admin",)},
            )
            upstream = SimpleNamespace(
                enqueue_thread_message=AsyncMock(return_value={"status": "queued"}),
                create_thread_run=AsyncMock(return_value={"run_id": str(uuid4())}),
                get_thread_run=AsyncMock(return_value={"status": "running"}),
                get_thread_state=AsyncMock(return_value={}),
                touch_thread=AsyncMock(return_value={"status": "ok"}),
                get_graph_capabilities=AsyncMock(
                    return_value={
                        "plan_mode": False,
                        "message_queue": True,
                        "sync_durability": True,
                        "execution_modes": ["flash", "standard", "pro", "ultra"],
                        "default_execution_mode": "flash",
                    }
                ),
            )
            upstream.with_forwarded_headers = lambda _: upstream
            service = RuntimeGatewayService(
                session_factory=factory,
                upstream=upstream,
                delegation_headers_factory=lambda **_: {"authorization": "Bearer x"},
                runtime_model_config_secret="test-secret-at-least-32-bytes-long",
            )
            service._load_thread = AsyncMock(
                return_value={
                    "thread_id": "t-1",
                    "metadata": {"graph_id": "custom_dynamic_graph"},
                }
            )
            service._assert_runtime_target_allowed = Mock()
            service._assert_runtime_options_allowed = Mock()
            service._project_default_model_id = Mock(return_value=None)

            queued = await service.enqueue_thread_message(
                actor=actor,
                project_id=project_id,
                thread_id="t-1",
                payload={
                    "client_message_id": "c-1",
                    "target_run_id": "r-1",
                    "content": "hello",
                },
                idempotency_key="idem-q-1",
            )
            self.assertEqual(queued, {"status": "queued"})

            upstream.get_graph_capabilities.return_value = {"message_queue": False}
            with self.assertRaises(ConflictError) as exc_info:
                await service.enqueue_thread_message(
                    actor=actor,
                    project_id=project_id,
                    thread_id="t-1",
                    payload={
                        "client_message_id": "c-2",
                        "target_run_id": "r-1",
                        "content": "hello",
                    },
                    idempotency_key="idem-q-2",
                )
            self.assertEqual(exc_info.exception.code, "queue_not_supported")

            upstream.get_graph_capabilities.return_value = {
                "plan_mode": False,
                "message_queue": True,
                "sync_durability": True,
                "execution_modes": ["flash", "standard", "pro", "ultra"],
                "default_execution_mode": "flash",
            }
            payload = {
                "assistant_id": "custom_dynamic_graph",
                "context": {},
                "input": {"messages": [{"role": "user", "content": "hi"}]},
            }
            await service.launch_runtime_run(
                actor=actor,
                project_id=project_id,
                thread_id="t-1",
                command={"method": "run.start", "params": payload},
                upstream_payload=payload,
                idempotency_key="idem-run-sync",
            )
            sent_sync = upstream.create_thread_run.call_args.args[1]
            self.assertEqual(sent_sync.get("durability"), "sync")

            upstream.get_graph_capabilities.return_value = {
                "plan_mode": False,
                "sync_durability": False,
            }
            await service.launch_runtime_run(
                actor=actor,
                project_id=project_id,
                thread_id="t-1",
                command={"method": "run.start", "params": payload},
                upstream_payload=payload,
                idempotency_key="idem-run-nosync",
            )
            sent_nosync = upstream.create_thread_run.call_args.args[1]
            self.assertNotIn("durability", sent_nosync)

            service._project_default_model_id = Mock(return_value=str(uuid4()))
            injected = service._inject_project_default_model(
                project_id=project_id,
                payload={"assistant_id": "custom_dynamic_graph", "context": {}},
                default_execution_mode="flash",
            )
            self.assertEqual(injected["context"]["execution_mode"], "flash")

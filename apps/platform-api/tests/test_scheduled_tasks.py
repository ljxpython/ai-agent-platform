import unittest
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from pydantic import ValidationError

from platform_api.core.errors import ForbiddenError
from platform_api.modules.scheduled_tasks.schemas import (
    Schedule,
    TaskCreate,
    TaskUpdate,
)
from platform_api.modules.scheduled_tasks.service import (
    ScheduledTasksService,
    native_schedule,
    sign_task,
    verify_task,
)


class ScheduledTaskContractsTest(unittest.TestCase):
    def test_signature_binds_scope_and_rejects_tampering(self):
        values = {
            "v": 1,
            "tenant_id": "tenant",
            "owner_id": "owner",
            "credential_id": "credential",
        }
        task = sign_task(values, "secret")
        self.assertEqual(verify_task(task, "secret"), values)
        task["values"]["tenant_id"] = "other"
        with self.assertRaises(ForbiddenError):
            verify_task(task, "secret")
        for value in ({}, None, {"values": {}, "signature": 123}):
            with self.assertRaises(ForbiddenError):
                verify_task(value, "secret")

    def test_schedule_validation_and_once_utc_conversion(self):
        rule = Schedule(
            schedule_type="once",
            run_at="2026-11-01T01:30:00-04:00",
            timezone="America/New_York",
        )
        self.assertEqual(native_schedule(rule), "30 5 1 11 * 0 2026")
        self.assertEqual(
            rule.run_at.astimezone(UTC), datetime(2026, 11, 1, 5, 30, tzinfo=UTC)
        )
        for values in (
            {"cron": "0 0 * * *", "timezone": "Bad/Zone"},
            {"cron": "* * * * * *"},
            {"schedule_type": "once", "run_at": "2026-11-01T01:30:00"},
            {"schedule_type": "once", "run_at": "2026-11-01T01:30:00.001+00:00"},
            {"cron": "0 0 * * *", "end_time": "2026-11-01"},
        ):
            with self.subTest(values=values), self.assertRaises(ValidationError):
                Schedule(**values)
        for values in ({}, {"title": None}, {"enabled": True}):
            with self.subTest(values=values), self.assertRaises(ValidationError):
                TaskUpdate(**values)
        self.assertEqual(TaskUpdate(end_time=None).model_fields_set, {"end_time"})
        with self.assertRaises(ValidationError):
            TaskCreate(title=" ", prompt="hello", agent_key="probe", cron="0 0 * * *")


class ScheduledTaskPayloadMetadataTest(unittest.IsolatedAsyncioTestCase):
    async def test_payload_sets_graph_id_in_metadata(self):
        gateway = SimpleNamespace(
            _session_factory=Mock(),
            _prepare_project_scope=Mock(),
            _delegation_headers_factory=Mock(return_value={}),
            _upstream=Mock(
                with_forwarded_headers=Mock(
                    return_value=Mock(
                        cron_list=AsyncMock(return_value=[]),
                        cron_preview=AsyncMock(return_value={"times": []}),
                    )
                )
            ),
            _inject_project_scope=Mock(
                side_effect=lambda *, project_id, payload: payload
            ),
            _inject_project_default_model=Mock(
                side_effect=lambda *, project_id, payload: payload
            ),
            _prepare_run_payload=AsyncMock(
                return_value={"assistant_id": "dearflow_agent"}
            ),
            _assert_runtime_target_allowed=Mock(),
            _validate_run_options=Mock(),
        )
        service = ScheduledTasksService(
            gateway=gateway,
            secret="test-secret",
            tenant_id="__default",
        )
        actor = SimpleNamespace(
            principal_type="user",
            user_id="user-1",
            credential_id="cred-1",
        )
        spec = TaskCreate(
            title="财经新闻整理",
            prompt="整理新闻",
            agent_key="dearflow_agent",
            cron="0 9 * * *",
            thread_mode="fresh",
        )
        with patch(
            "platform_api.modules.scheduled_tasks.service.require_active_project"
        ):
            payload = await service._payload(
                actor=actor, project_id="proj-1", spec=spec
            )
        self.assertEqual(payload["metadata"]["graph_id"], "dearflow_agent")
        self.assertEqual(
            payload["metadata"]["task_spec"]["agent_key"], "dearflow_agent"
        )

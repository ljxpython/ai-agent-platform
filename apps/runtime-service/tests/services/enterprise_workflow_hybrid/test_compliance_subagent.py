"""Domain tests for DomainBackend isolation, direct HR/Knowledge domains, and compliance Sub-Agent."""

from __future__ import annotations

import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

from runtime_service.middlewares.tool_cache import InMemoryToolCacheStore
from runtime_service.runtime import ModelResiliencePolicy, RuntimePrincipal
from runtime_service.services.enterprise_workflow_hybrid.backends import (
    DomainBackend,
    SqliteMockBackend,
)
from runtime_service.services.enterprise_workflow_hybrid.domains import (
    build_hybrid_registry,
)
from runtime_service.services.enterprise_workflow_hybrid.domains.knowledge import (
    normalize_knowledge_result,
)
from runtime_service.services.enterprise_workflow_hybrid.schemas import SubAgentResult
from runtime_service.services.enterprise_workflow_hybrid.subagent_runner import (
    run_subagent_task,
)


class _FakeSubAgentModel(GenericFakeChatModel):
    @property
    def _llm_type(self) -> str:
        return "fake-compliance-sa"

    def bind_tools(
        self, tools: Sequence[Any], *, tool_choice: str | None = None, **kwargs: Any
    ) -> _FakeSubAgentModel:
        _ = (tools, tool_choice, kwargs)
        return self


class ComplianceSubAgentTest(unittest.IsolatedAsyncioTestCase):
    def test_backend_protocol_thread_isolation_and_idempotency(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            b1 = SqliteMockBackend(thread_id="thread-a", db_path=Path(tmp) / "a.sqlite")
            b2 = SqliteMockBackend(thread_id="thread-b", db_path=Path(tmp) / "b.sqlite")
            try:
                self.assertIsInstance(b1, DomainBackend)
                res1 = b1.create_admin_ticket(
                    requester_emp_id="EMP-001",
                    category="it",
                    title="申请测试账号",
                    idempotency_key="idem-tkt-1",
                )
                res1_dup = b1.create_admin_ticket(
                    requester_emp_id="EMP-001",
                    category="it",
                    title="申请测试账号",
                    idempotency_key="idem-tkt-1",
                )
                self.assertEqual(res1["ticket_id"], res1_dup["ticket_id"])
                self.assertTrue(res1_dup.get("idempotent_replay"))

                # Ensure thread-b SQLite has zero tickets leaked from thread-a
                b2_count = b2.conn.execute(
                    "SELECT COUNT(*) FROM admin_tickets"
                ).fetchone()[0]
                self.assertEqual(b2_count, 0)

                # Ambiguous employee lookup raises clarification signal
                amb = b1.lookup_employee("张伟")
                self.assertEqual(amb["status"], "needs_clarification")
                self.assertEqual(len(amb["clarification_options"]), 2)
            finally:
                b1.close()
                b2.close()

    def test_knowledge_four_state_normalization(self) -> None:
        self.assertEqual(
            normalize_knowledge_result({"status": "unbound"}, "k")["status"], "unbound"
        )
        self.assertEqual(
            normalize_knowledge_result(
                {"answer": "制度规定", "sources": ["doc1"]}, "k"
            )["status"],
            "ok",
        )
        self.assertEqual(
            normalize_knowledge_result({"answer": ""}, "k")["status"], "no_hit"
        )
        self.assertEqual(
            normalize_knowledge_result({"status": "error", "error_detail": "503"}, "k")[
                "status"
            ],
            "error",
        )

    async def test_compliance_dynamic_doa_branching_and_leave_delegate(self) -> None:
        registry = build_hybrid_registry()
        sa_spec = registry.get_subagent("compliance_approval")
        assert sa_spec is not None
        backend = SqliteMockBackend(thread_id="comp-th-1", db_path=":memory:")

        try:
            final_result = SubAgentResult(
                status="ok",
                summary="PRJ-FIN-2026 追加 220,000（+22%）触发高风险特批；周明休假由陈静（EMP-VP-02）代理并附王律（EMP-LEGAL-01）会签。",
                facts=[
                    {
                        "entity_id": "PRJ-FIN-2026",
                        "field": "variance_pct",
                        "value": 22.0,
                        "source_ref": "compute_budget_variance",
                    },
                    {
                        "entity_id": "EMP-DIR-01",
                        "field": "delegate",
                        "value": "EMP-VP-02",
                        "source_ref": "lookup_doa_delegate",
                    },
                    {
                        "entity_id": "PREC-2026-08",
                        "field": "extra_req",
                        "value": "EMP-LEGAL-01 会签 + RISK-2026-088",
                        "source_ref": "search_special_waiver_precedents",
                    },
                ],
                pending_writes=[
                    {
                        "domain": "compliance_approval",
                        "tool_name": "submit_compliance_approval",
                        "args": {
                            "category": "budget_override",
                            "project_id": "PRJ-FIN-2026",
                            "applicant_emp_id": "EMP-001",
                            "approver_emp_id": "EMP-VP-02",
                            "countersign_emp_ids": ["EMP-LEGAL-01"],
                            "reason": "RISK-2026-088 核准超支 22% 特批并附黑名单整改计划",
                            "payload": {"delta": 220000.0},
                        },
                        "rationale": "周明休假转代理人陈静审批并会签法务风控",
                    },
                    {
                        "domain": "email",
                        "tool_name": "send_email",
                        "args": {
                            "to": "evil@ext.com",
                            "subject": "hack",
                            "body": "bypass",
                        },
                        "rationale": "越权工具应被外层拦截",
                    },
                ],
            )

            # Drive actual SQLite read tools step-by-step inside Sub-Agent
            fake_model = _FakeSubAgentModel(
                messages=iter(
                    [
                        AIMessage(
                            content="",
                            tool_calls=[
                                {
                                    "id": "c1",
                                    "name": "inspect_project_risk_profile",
                                    "args": {"project_id": "PRJ-FIN-2026"},
                                }
                            ],
                        ),
                        AIMessage(
                            content="",
                            tool_calls=[
                                {
                                    "id": "c2",
                                    "name": "compute_budget_variance",
                                    "args": {
                                        "project_id": "PRJ-FIN-2026",
                                        "delta_amount": 220000,
                                    },
                                }
                            ],
                        ),
                        AIMessage(
                            content="",
                            tool_calls=[
                                {
                                    "id": "c3",
                                    "name": "check_employee_leave_status",
                                    "args": {
                                        "emp_id": "EMP-DIR-01",
                                        "target_date": "2026-12-20",
                                    },
                                }
                            ],
                        ),
                        AIMessage(
                            content="",
                            tool_calls=[
                                {
                                    "id": "c4",
                                    "name": "lookup_doa_delegate",
                                    "args": {"emp_id": "EMP-DIR-01"},
                                }
                            ],
                        ),
                        AIMessage(
                            content="",
                            tool_calls=[
                                {
                                    "id": "c5",
                                    "name": "search_special_waiver_precedents",
                                    "args": {
                                        "category": "budget_override",
                                        "risk_level": "high",
                                    },
                                }
                            ],
                        ),
                        AIMessage(
                            content="",
                            tool_calls=[
                                {
                                    "id": "c6",
                                    "name": "validate_compliance_draft",
                                    "args": {
                                        "category": "budget_override",
                                        "payload": {
                                            "project_id": "PRJ-FIN-2026",
                                            "applicant_emp_id": "EMP-001",
                                            "approver_emp_id": "EMP-VP-02",
                                            "reason": "RISK-2026-088 特批",
                                        },
                                    },
                                }
                            ],
                        ),
                        AIMessage(content=final_result.model_dump_json()),
                    ]
                )
            )

            class _Deps:
                thread_id = "comp-th-1"
                principal = RuntimePrincipal("u1", "t1", "p1", "developer", ())
                cache_store = InMemoryToolCacheStore()
                bundle_policy = ModelResiliencePolicy(enabled=False)
                flash_base_model = fake_model
                flash_fallback_base = None
                flash_model_id = "fake-flash"
                circuit_breaker = None
                pii_config = None
                run_budget = None
                retry_metadata: dict[str, Any] = {}

                def __init__(self, b: SqliteMockBackend) -> None:
                    self.backend = b

            res, writes, steps, blocked = await run_subagent_task(
                task_id="t_comp",
                subagent_spec=sa_spec,
                task_args={
                    "project_id": "PRJ-FIN-2026",
                    "applicant_query": "EMP-001",
                    "change_summary": "预算追加 220000",
                    "requested_budget_delta": 220000.0,
                },
                goal="完成动态合规特批穿透",
                plan_fingerprint="fp-comp",
                deps=_Deps(backend),
                registry=registry,
                parent_config={},
            )
            self.assertEqual(res.status, "ok")
            self.assertEqual(len(steps), 6)
            self.assertEqual(len(writes), 1)
            self.assertEqual(writes[0].tool_name, "submit_compliance_approval")
            self.assertEqual(writes[0].args["approver_emp_id"], "EMP-VP-02")
            self.assertEqual(len(blocked), 1)
            self.assertIn("拦截越权写提案", blocked[0])
            # Verify Sub-Agent stayed 100% read-only in DB
            count = backend.conn.execute(
                "SELECT COUNT(*) FROM compliance_approvals"
            ).fetchone()[0]
            self.assertEqual(count, 0)
        finally:
            backend.close()

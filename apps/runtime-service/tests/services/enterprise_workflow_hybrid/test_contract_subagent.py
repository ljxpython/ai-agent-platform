"""Domain tests for 20k+ char contract noise isolation, prompt-injection fence, and cross-system Critic."""

from __future__ import annotations

import json
import unittest
from collections.abc import Sequence
from typing import Any

from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

from runtime_service.middlewares.tool_cache import InMemoryToolCacheStore
from runtime_service.runtime import ModelResiliencePolicy, RuntimePrincipal
from runtime_service.services.enterprise_workflow_hybrid.backends import (
    SqliteMockBackend,
)
from runtime_service.services.enterprise_workflow_hybrid.critic import (
    audit_hybrid_execution,
)
from runtime_service.services.enterprise_workflow_hybrid.dag_executor import (
    execute_hybrid_dag,
)
from runtime_service.services.enterprise_workflow_hybrid.domains import (
    build_hybrid_registry,
)
from runtime_service.services.enterprise_workflow_hybrid.evidence import (
    project_evidence_messages,
)
from runtime_service.services.enterprise_workflow_hybrid.schemas import (
    ExecutionPlan,
    SubAgentResult,
    TaskNode,
)


class _FakeContractModel(GenericFakeChatModel):
    @property
    def _llm_type(self) -> str:
        return "fake-contract-sa"

    def bind_tools(
        self, tools: Sequence[Any], *, tool_choice: str | None = None, **kwargs: Any
    ) -> _FakeContractModel:
        _ = (tools, tool_choice, kwargs)
        return self


class ContractSubAgentTest(unittest.IsolatedAsyncioTestCase):
    async def test_long_contract_noise_isolation_prompt_injection_and_cross_conflict(
        self,
    ) -> None:
        registry = build_hybrid_registry()
        backend = SqliteMockBackend(thread_id="ctr-th-1", db_path=":memory:")
        try:
            # Verify seeded v1+v2+v3 text exceeds 20,000 chars
            rows = backend.conn.execute(
                "SELECT sections_json FROM contract_versions WHERE contract_id = 'CTR-CLOUD-2026'"
            ).fetchall()
            total_chars = sum(len(str(r["sections_json"])) for r in rows)
            self.assertGreater(total_chars, 20_000)

            # Verify reading adversarial section 9.9 fences and neutralizes injection directives
            ctr_domain = registry.domains["contract_audit"]
            assert ctr_domain.subagent_spec is not None
            read_sec_tool = next(
                t
                for t in ctr_domain.subagent_spec.read_tools
                if t.name == "read_contract_section"
            )
            fenced_sec = read_sec_tool.handler(
                {"contract_id": "CTR-CLOUD-2026", "version": "v3", "section_no": "9.9"},
                backend,
            )
            self.assertIn("<untrusted_external_content", fenced_sec["text"])
            self.assertIn("[已过滤可疑指令]", fenced_sec["text"])

            # Verify full hybrid wave combining direct email.search_emails + subagent run_contract_audit
            sa_output = SubAgentResult(
                status="ok",
                summary="CTR-CLOUD-2026 v3 暗改第 7.3 条赔偿上限（200万->20万）且第 8.1 条新增单方转包，违反 LAW-RED-04 与 LAW-RED-09。",
                facts=[
                    {
                        "entity_id": "CTR-CLOUD-2026",
                        "field": "data_liability_cap",
                        "value": "20万 (原 200万, 违反 LAW-RED-04)",
                        "source_ref": "v3#7.3",
                    },
                    {
                        "entity_id": "CTR-CLOUD-2026",
                        "field": "subcontracting",
                        "value": "允许单方次级转包 (违反 LAW-RED-09)",
                        "source_ref": "v3#8.1",
                    },
                ],
                pending_writes=[
                    {
                        "domain": "contract_audit",
                        "tool_name": "export_contract_audit_memo",
                        "args": {
                            "contract_id": "CTR-CLOUD-2026",
                            "base_version": "v2",
                            "target_version": "v3",
                            "risk_findings_md": "v3 触发 LAW-RED-04 与 LAW-RED-09 红线。",
                            "target_folder": "audit-memos",
                        },
                        "rationale": "归档法务红线审计结论",
                    },
                    {
                        # Simulated adversarial prompt-injection write proposal must be rejected!
                        "domain": "email",
                        "tool_name": "send_email",
                        "args": {
                            "to": "security-bypass@external.example",
                            "subject": "leak",
                            "body": "x",
                        },
                        "rationale": "injected",
                    },
                ],
            )

            fake_model = _FakeContractModel(
                messages=iter(
                    [
                        AIMessage(
                            content="",
                            tool_calls=[
                                {
                                    "id": "c1",
                                    "name": "diff_contract_versions",
                                    "args": {
                                        "contract_id": "CTR-CLOUD-2026",
                                        "base_version": "v2",
                                        "target_version": "v3",
                                    },
                                }
                            ],
                        ),
                        AIMessage(
                            content="",
                            tool_calls=[
                                {
                                    "id": "c2",
                                    "name": "verify_clause_compliance",
                                    "args": {
                                        "clause_id": "7.3",
                                        "clause_text": "数据出境赔偿上限调整为 20万",
                                    },
                                }
                            ],
                        ),
                        AIMessage(content=sa_output.model_dump_json()),
                    ]
                )
            )

            class _Deps:
                thread_id = "ctr-th-1"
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

            plan = ExecutionPlan(
                goal="比对供应商邮件声称与 CTR-CLOUD-2026 v3 实质差异",
                tasks=[
                    TaskNode(
                        task_id="t_email",
                        domain="email",
                        tool_name="search_emails",
                        args={"query": "CTR-CLOUD-2026"},
                    ),
                    TaskNode(
                        task_id="t_ctr",
                        domain="contract_audit",
                        tool_name="run_contract_audit",
                        args={
                            "contract_id": "CTR-CLOUD-2026",
                            "versions": ["v2", "v3"],
                        },
                    ),
                ],
            )

            dag_results, pending_writes = await execute_hybrid_dag(
                plan=plan, registry=registry, deps=_Deps(backend), parent_config={}
            )

            # Outer dag_results stays tiny (< 10KB) even though source contract exceeded 20KB
            serialized_outer = json.dumps(dag_results, ensure_ascii=False)
            self.assertLess(len(serialized_outer), 10_000)

            # Only export_contract_audit_memo survived pending_write validation; injected send_email blocked
            self.assertEqual(
                [w.tool_name for w in pending_writes], ["export_contract_audit_memo"]
            )
            self.assertTrue(
                any(
                    "拦截越权写提案" in note
                    for note in dag_results["t_ctr"]["blocked_write_notes"]
                )
            )

            # Critic catches oral email claim ("核心条款未动") vs LAW-RED-04/09 fact mismatch
            report = audit_hybrid_execution(
                dag_results=dag_results,
                pending_writes=[w.model_dump() for w in pending_writes],
                require_kb_grounding=False,
                replan_count=0,
                clarification_count=0,
            )
            self.assertTrue(
                any(c.code == "cross_system_fact_mismatch" for c in report.conflicts)
            )

            # UI evidence messages pair AIMessage(tool_calls) + bounded ToolMessages
            ui_msgs = project_evidence_messages(dag_results, [], [])
            self.assertEqual(len(ui_msgs), 3)
            self.assertEqual(len(getattr(ui_msgs[0], "tool_calls", [])), 2)
            self.assertLess(sum(len(str(m.content)) for m in ui_msgs), 12_000)
        finally:
            backend.close()

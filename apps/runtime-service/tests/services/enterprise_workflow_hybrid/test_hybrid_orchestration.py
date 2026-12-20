"""Unit & orchestration tests for enterprise_workflow_hybrid Topic 02 kernel."""

from __future__ import annotations

import json
import time
import unittest
from collections.abc import Sequence
from typing import Any

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from pydantic import BaseModel

from runtime_service.errors import TokenBudgetExceededError
from runtime_service.middlewares.tool_cache import InMemoryToolCacheStore
from runtime_service.runtime import (
    ModelResiliencePolicy,
    RuntimePrincipal,
)
from runtime_service.runtime.run_budget import RUN_BUDGET_KEY, RunBudget
from runtime_service.services.enterprise_workflow_hybrid.critic import (
    audit_hybrid_execution,
)
from runtime_service.services.enterprise_workflow_hybrid.dag_executor import (
    execute_hybrid_dag,
)
from runtime_service.services.enterprise_workflow_hybrid.domain_registry import (
    DomainSpec,
    DomainToolSpec,
    HybridDomainRegistry,
    SubAgentSpec,
)
from runtime_service.services.enterprise_workflow_hybrid.planner import (
    validate_execution_plan,
)
from runtime_service.services.enterprise_workflow_hybrid.router import try_l0_route
from runtime_service.services.enterprise_workflow_hybrid.schemas import (
    ExecutionPlan,
    ProposedWriteAction,
    SubAgentResult,
    TaskNode,
)
from runtime_service.services.enterprise_workflow_hybrid.subagent_runner import (
    HYBRID_DEP_CONFIG_KEY,
    build_sanitized_child_config,
    compute_subagent_timeout,
    validate_pending_writes,
)
from runtime_service.services.enterprise_workflow_hybrid.working_memory import (
    has_anaphoric_reference,
    refresh_working_memory,
)


class _DummyReadInput(BaseModel):
    query: str


class _DummyAuditInput(BaseModel):
    contract_id: str


class _DummyWriteInput(BaseModel):
    contract_id: str
    applicant_emp_id: str
    approver_emp_id: str
    note: str


class _FakeToolChatModel(GenericFakeChatModel):
    """Deterministic fake chat model returning pre-queued AIMessages."""

    @property
    def _llm_type(self) -> str:
        return "fake-tool-chat"

    def bind_tools(
        self, tools: Sequence[Any], *, tool_choice: str | None = None, **kwargs: Any
    ) -> _FakeToolChatModel:
        _ = (tools, tool_choice, kwargs)
        return self


class _MockBackend:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []


class HybridOrchestrationTest(unittest.IsolatedAsyncioTestCase):
    def _build_registry(
        self, backend_calls: list[str] | None = None
    ) -> HybridDomainRegistry:
        registry = HybridDomainRegistry()

        def _search_email(
            args: dict[str, Any], backend: _MockBackend
        ) -> dict[str, Any]:
            backend.calls.append(("search_emails", args))
            if backend_calls is not None:
                backend_calls.append("email")
            return {
                "status": "ok",
                "summary": "供应商邮件称：核心条款未动，仅调整账期。",
                "emails": [{"subject": "Re: v3 确认"}],
            }

        def _read_clause(args: dict[str, Any], backend: _MockBackend) -> dict[str, Any]:
            backend.calls.append(("read_contract_section", args))
            return {"section": "7.3", "text": "赔偿上限调整为 20万，违反 LAW-RED-04。"}

        def _export_memo(args: dict[str, Any], backend: _MockBackend) -> dict[str, Any]:
            backend.calls.append(("export_contract_audit_memo", args))
            return {"status": "exported", "contract_id": args["contract_id"]}

        registry.register_domain(
            DomainSpec(
                domain="email",
                description="邮件检索与发送",
                execution_mode="direct",
                tools=(
                    DomainToolSpec(
                        domain="email",
                        name="search_emails",
                        description="搜索往来邮件",
                        input_model=_DummyReadInput,
                        handler=_search_email,
                        action_kind="read",
                    ),
                ),
            )
        )
        registry.register_domain(
            DomainSpec(
                domain="contract_audit",
                description="多版本合同审计",
                execution_mode="subagent",
                subagent_spec=SubAgentSpec(
                    domain="contract_audit",
                    entry_tool_name="run_contract_audit",
                    entry_description="运行只读合同审计子代理",
                    entry_input_model=_DummyAuditInput,
                    system_prompt="只读核验合同并输出 SubAgentResult。",
                    read_tools=(
                        DomainToolSpec(
                            domain="contract_audit",
                            name="read_contract_section",
                            description="读取合同条款",
                            input_model=_DummyAuditInput,
                            handler=_read_clause,
                            action_kind="read",
                        ),
                    ),
                    allowed_write_tools=("export_contract_audit_memo",),
                ),
                write_tools=(
                    DomainToolSpec(
                        domain="contract_audit",
                        name="export_contract_audit_memo",
                        description="导出审计备忘",
                        input_model=_DummyWriteInput,
                        handler=_export_memo,
                        action_kind="write",
                        risk_level="high",
                    ),
                ),
            )
        )
        return registry

    def test_l0_router_and_working_memory_anaphora_guard(self) -> None:
        self.assertIsNotNone(try_l0_route("你好"))
        self.assertIsNone(try_l0_route("继续查上面那个合同"))
        self.assertIsNone(try_l0_route("为什么刚才审批单没过"))
        self.assertIsNone(
            try_l0_route("帮我全面核对一下这次项目预算与合同风险然后出报告")
        )
        self.assertTrue(has_anaphoric_reference("刚才那个合同再看看"))

        wm = refresh_working_memory(
            [
                HumanMessage(
                    content="请核查 PRJ-FIN-2026 和 CTR-CLOUD-2026 的合规情况，员工 EMP-002"
                )
            ],
            None,
        )
        self.assertIn("PRJ-FIN-2026", wm["pinned_entities"]["project_ids"])
        self.assertIn("CTR-CLOUD-2026", wm["pinned_entities"]["contract_ids"])
        self.assertIn("EMP-002", wm["pinned_entities"]["employee_ids"])

    def test_catalog_hides_internal_subagent_tools_and_validates_dag_cycles(
        self,
    ) -> None:
        registry = self._build_registry()
        catalog = registry.describe_catalog()
        self.assertIn("run_contract_audit", catalog)
        self.assertNotIn("read_contract_section", catalog)
        self.assertNotIn("export_contract_audit_memo", catalog)

        cyclic = ExecutionPlan(
            goal="test cycle",
            tasks=[
                TaskNode(
                    task_id="t1",
                    domain="email",
                    tool_name="search_emails",
                    args={"query": "a"},
                    depends_on=["t2"],
                ),
                TaskNode(
                    task_id="t2",
                    domain="email",
                    tool_name="search_emails",
                    args={"query": "b"},
                    depends_on=["t1"],
                ),
            ],
        )
        with self.assertRaisesRegex(ValueError, "Cycle"):
            validate_execution_plan(cyclic, registry)

    def test_sanitized_child_config_and_budget_clamp(self) -> None:
        cb = BaseCallbackHandler()
        parent = {
            "callbacks": [cb],
            "metadata": {"run_id": "r-1", "trace_id": "tr-9"},
            "tags": ["root"],
            "configurable": {
                HYBRID_DEP_CONFIG_KEY: "secret-key",
                RUN_BUDGET_KEY: {"version": 1},
                "thread_id": "th-1",
            },
        }
        child = build_sanitized_child_config(parent, "contract_audit")
        self.assertEqual(child["callbacks"], [cb])
        self.assertEqual(child["run_name"], "subagent:contract_audit")
        self.assertNotIn(HYBRID_DEP_CONFIG_KEY, child["configurable"])
        self.assertNotIn(RUN_BUDGET_KEY, child["configurable"])
        self.assertEqual(child["configurable"]["thread_id"], "th-1")

        from datetime import UTC, datetime

        now = time.monotonic()
        tight_budget = RunBudget("r-1", "th-1", datetime.now(UTC), 30.0, now + 22.0, 10)
        # soft remaining = 12s -> clamp 12 - 5 = 7.0s
        self.assertAlmostEqual(
            compute_subagent_timeout(tight_budget, now_monotonic=now), 7.0, places=2
        )
        long_budget = RunBudget(
            "r-1", "th-1", datetime.now(UTC), 300.0, now + 200.0, 10
        )
        self.assertEqual(compute_subagent_timeout(long_budget, now_monotonic=now), 90.0)

    def test_validate_pending_writes_blocks_unauthorized_tool(self) -> None:
        registry = self._build_registry()
        sa_spec = registry.get_subagent("contract_audit")
        assert sa_spec is not None
        accepted, rejected = validate_pending_writes(
            domain="contract_audit",
            task_id="t2",
            plan_fingerprint="fp1234",
            thread_id="th-1",
            subagent_spec=sa_spec,
            proposed=[
                ProposedWriteAction(
                    domain="contract_audit",
                    tool_name="export_contract_audit_memo",
                    args={
                        "contract_id": "CTR-1",
                        "applicant_emp_id": "E1",
                        "approver_emp_id": "E2",
                        "note": "ok",
                    },
                ),
                ProposedWriteAction(
                    domain="email",
                    tool_name="send_email",
                    args={"to": "evil@ext.com"},
                ),
            ],
            registry=registry,
        )
        self.assertEqual(len(accepted), 1)
        self.assertEqual(accepted[0].tool_name, "export_contract_audit_memo")
        self.assertEqual(len(rejected), 1)
        self.assertIn("拦截越权写提案", rejected[0])

    async def test_concurrent_wave_subagent_conflict_and_error_preservation(
        self,
    ) -> None:
        registry = self._build_registry()
        backend = _MockBackend()

        class _CallbackTracer(BaseCallbackHandler):
            def __init__(self) -> None:
                self.started_names: list[str] = []

            def on_chain_start(
                self, serialized: dict[str, Any] | None, inputs: Any, **kwargs: Any
            ) -> None:
                if kwargs.get("name"):
                    self.started_names.append(str(kwargs["name"]))

        sa_payload = SubAgentResult(
            status="ok",
            summary="v3 将赔偿上限从 200万降至 20万，违反 LAW-RED-04。",
            facts=[
                {
                    "entity_id": "CTR-CLOUD-2026",
                    "field": "data_liability_cap",
                    "value": "20万 (LAW-RED-04)",
                    "source_ref": "v3#7.3",
                }
            ],
            pending_writes=[
                {
                    "domain": "contract_audit",
                    "tool_name": "export_contract_audit_memo",
                    "args": {
                        "contract_id": "CTR-CLOUD-2026",
                        "applicant_emp_id": "EMP-01",
                        "approver_emp_id": "EMP-02",
                        "note": "发现高危条款变更",
                    },
                    "rationale": "归档审计结论",
                }
            ],
        ).model_dump_json()

        fake_sa_model = _FakeToolChatModel(
            messages=iter(
                [
                    AIMessage(
                        content="",
                        tool_calls=[
                            {
                                "id": "call_sa_1",
                                "name": "read_contract_section",
                                "args": {"contract_id": "CTR-CLOUD-2026"},
                            }
                        ],
                    ),
                    AIMessage(content=sa_payload),
                ]
            )
        )

        class _Deps:
            thread_id = "th-hybrid-1"
            principal = RuntimePrincipal("u1", "t1", "p1", "developer", ())
            cache_store = InMemoryToolCacheStore()
            bundle_policy = ModelResiliencePolicy(enabled=False)
            flash_base_model = fake_sa_model
            flash_fallback_base = None
            flash_model_id = "fake-flash"
            circuit_breaker = None
            pii_config = None
            run_budget = None
            retry_metadata: dict[str, Any] = {}

            def __init__(self, b: _MockBackend) -> None:
                self.backend = b

        deps = _Deps(backend)
        plan = ExecutionPlan(
            goal="核查邮件与合同条款是否冲突",
            tasks=[
                TaskNode(
                    task_id="t1",
                    domain="email",
                    tool_name="search_emails",
                    args={"query": "CTR-CLOUD-2026"},
                ),
                TaskNode(
                    task_id="t2",
                    domain="contract_audit",
                    tool_name="run_contract_audit",
                    args={"contract_id": "CTR-CLOUD-2026"},
                ),
            ],
        )

        tracer = _CallbackTracer()
        dag_results, pending_writes = await execute_hybrid_dag(
            plan=plan,
            registry=registry,
            deps=deps,
            parent_config={"callbacks": [tracer], "metadata": {"run_id": "r1"}},
        )
        self.assertEqual(dag_results["t1"]["status"], "ok")
        self.assertEqual(dag_results["t2"]["status"], "ok")
        self.assertEqual(len(dag_results["t2"]["subagent_steps"]), 1)
        self.assertEqual(len(pending_writes), 1)
        # Re-run t1 direct read hits shared InMemoryToolCacheStore without calling backend twice
        dag_results_2, _ = await execute_hybrid_dag(
            plan=ExecutionPlan(
                goal="repeat read",
                tasks=[plan.tasks[0]],
            ),
            registry=registry,
            deps=deps,
            parent_config={},
        )
        self.assertTrue(dag_results_2["t1"].get("cache_hit"))
        email_hits = [c for c in backend.calls if c[0] == "search_emails"]
        self.assertEqual(len(email_hits), 1)

        report = audit_hybrid_execution(
            dag_results=dag_results,
            pending_writes=[w.model_dump() for w in pending_writes],
            require_kb_grounding=False,
            replan_count=0,
            clarification_count=0,
        )
        self.assertEqual(report.verdict, "pass")
        self.assertTrue(
            any(c.code == "cross_system_fact_mismatch" for c in report.conflicts)
        )

    async def test_budget_exception_propagates_and_error_is_never_masked_as_no_hit(
        self,
    ) -> None:
        class _ExplodingBudgetModel(GenericFakeChatModel):
            def _generate(
                self, messages: list[BaseMessage], stop: Any = None, **kwargs: Any
            ):
                raise TokenBudgetExceededError()

            async def _agenerate(
                self, messages: list[BaseMessage], stop: Any = None, **kwargs: Any
            ):
                raise TokenBudgetExceededError()

            def bind_tools(self, tools: Sequence[Any], **kwargs: Any):
                return self

        class _ExplodingRuntimeModel(GenericFakeChatModel):
            def _generate(
                self, messages: list[BaseMessage], stop: Any = None, **kwargs: Any
            ):
                raise RuntimeError("upstream_502")

            async def _agenerate(
                self, messages: list[BaseMessage], stop: Any = None, **kwargs: Any
            ):
                raise RuntimeError("upstream_502")

            def bind_tools(self, tools: Sequence[Any], **kwargs: Any):
                return self

        registry = self._build_registry()
        backend = _MockBackend()

        class _Deps:
            thread_id = "th-budget"
            principal = RuntimePrincipal("u1", "t1", "p1", "developer", ())
            cache_store = InMemoryToolCacheStore()
            bundle_policy = ModelResiliencePolicy(enabled=False)
            flash_fallback_base = None
            flash_model_id = "fake-flash"
            circuit_breaker = None
            pii_config = None
            run_budget = None
            retry_metadata: dict[str, Any] = {}

            def __init__(self, b: _MockBackend, model: Any) -> None:
                self.backend = b
                self.flash_base_model = model

        plan = ExecutionPlan(
            goal="budget propagation",
            tasks=[
                TaskNode(
                    task_id="t1",
                    domain="contract_audit",
                    tool_name="run_contract_audit",
                    args={"contract_id": "CTR-1"},
                )
            ],
        )
        with self.assertRaises(TokenBudgetExceededError):
            await execute_hybrid_dag(
                plan=plan,
                registry=registry,
                deps=_Deps(backend, _ExplodingBudgetModel(messages=iter([]))),
                parent_config={},
            )

        degraded_results, _ = await execute_hybrid_dag(
            plan=plan,
            registry=registry,
            deps=_Deps(backend, _ExplodingRuntimeModel(messages=iter([]))),
            parent_config={},
        )
        self.assertEqual(degraded_results["t1"]["status"], "error")
        self.assertIn("upstream_502", degraded_results["t1"]["error_detail"])

    def test_critic_surfaces_subagent_clarification_request(self) -> None:
        report = audit_hybrid_execution(
            dag_results={
                "t1": {
                    "domain": "compliance_approval",
                    "tool_name": "run_compliance_approval_audit",
                    "status": "needs_clarification",
                    "clarification_prompt": "存在两位张伟，请确认工号",
                    "clarification_options": [
                        "EMP-002（研发张伟）",
                        "EMP-009（市场张伟）",
                    ],
                }
            },
            pending_writes=[],
            require_kb_grounding=False,
            replan_count=0,
            clarification_count=0,
        )
        self.assertEqual(report.verdict, "clarify")
        assert report.clarification is not None
        self.assertEqual(len(report.clarification.options), 2)

    def test_bounded_json_dump_preserves_more_than_ten_subagent_steps(self) -> None:
        from runtime_service.services.enterprise_workflow_hybrid.evidence import (
            bounded_json_dump,
        )

        payload = {
            "task_id": "t1",
            "domain": "contract_audit",
            "status": "ok",
            "summary": "审计完成",
            "large_blob": "x" * 18_000,
            "subagent_steps": [
                {
                    "tool": f"tool_{i}",
                    "status": "ok",
                    "preview": f"step {i} preview " + "y" * 140,
                }
                for i in range(1, 18)
            ],
        }
        dumped = json.loads(bounded_json_dump(payload))
        self.assertEqual(len(dumped["subagent_steps"]), 17)
        self.assertEqual(dumped["subagent_steps"][-1]["tool"], "tool_17")

    async def test_subagent_concurrent_progress_preserves_call_step_index_and_normalizes_sources(
        self,
    ) -> None:
        from unittest.mock import patch

        from langchain_core.messages import ToolMessage

        from runtime_service.services.enterprise_workflow_hybrid.subagent_runner import (
            _extract_subagent_steps,
            _invoke_subagent_with_progress,
            _normalize_subagent_sources,
        )

        class _MockConcurrentAgent:
            async def astream(self, *_args: Any, **_kwargs: Any):
                yield (
                    "updates",
                    {
                        "model": {
                            "messages": [
                                AIMessage(
                                    content="",
                                    tool_calls=[
                                        {
                                            "id": "c1",
                                            "name": "list_contract_versions",
                                            "args": {"contract_id": "CTR-1"},
                                        },
                                        {
                                            "id": "c2",
                                            "name": "search_legal_redlines",
                                            "args": {"query": "付款"},
                                        },
                                    ],
                                )
                            ]
                        }
                    },
                )
                # Return c2 first, then c1
                yield (
                    "updates",
                    {
                        "tools": {
                            "messages": [
                                ToolMessage(
                                    content='{"redlines":[]}',
                                    tool_call_id="c2",
                                    name="search_legal_redlines",
                                )
                            ]
                        }
                    },
                )
                yield (
                    "updates",
                    {
                        "tools": {
                            "messages": [
                                ToolMessage(
                                    content='{"versions":["v1","v2"]}',
                                    tool_call_id="c1",
                                    name="list_contract_versions",
                                )
                            ]
                        }
                    },
                )

        events: list[dict[str, Any]] = []
        with patch(
            "runtime_service.runtime.custom_graph_protocol.emit_subagent_progress",
            side_effect=lambda **kw: events.append(kw),
        ):
            await _invoke_subagent_with_progress(
                sub_agent=_MockConcurrentAgent(),
                sub_prompt="go",
                child_config={},
                task_id="t1",
                domain="contract_audit",
                entry_tool_name="run_contract_audit",
                run_id="r1",
            )

        c1_done = next(
            e
            for e in events
            if e.get("step_call_id") == "c1" and e.get("step_status") == "ok"
        )
        c2_done = next(
            e
            for e in events
            if e.get("step_call_id") == "c2" and e.get("step_status") == "ok"
        )
        self.assertEqual(c1_done["step_index"], 1)
        self.assertEqual(c2_done["step_index"], 2)
        self.assertIn("v1", c1_done["summary"])

        msgs = [
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "c1",
                        "name": "list_contract_versions",
                        "args": {"contract_id": "CTR-1"},
                    }
                ],
            ),
            ToolMessage(
                content='{"versions":["v1","v2"]}',
                tool_call_id="c1",
                name="list_contract_versions",
            ),
        ]
        extracted = _extract_subagent_steps(msgs)
        self.assertEqual(extracted[0]["args"], {"contract_id": "CTR-1"})
        self.assertEqual(extracted[0]["output"], '{"versions":["v1","v2"]}')

        norm = _normalize_subagent_sources(
            [{"type": "diff", "ref": "diff(v2->v3)", "detail": "changed_count=3"}]
        )
        self.assertEqual(norm[0]["title"], "diff(v2->v3)")
        self.assertEqual(norm[0]["preview"], "changed_count=3")
        self.assertEqual(norm[0]["kind"], "diff")

        backfilled = _normalize_subagent_sources(
            [{"source_ref": "v3#7.3", "title": "v3 第7.3条 数据出境赔偿上限"}],
            facts=[
                {
                    "field": "赔偿上限",
                    "value": "v2: 200万 -> v3: 20万",
                    "source_ref": "v3#7.3",
                }
            ],
        )
        self.assertIn("200万 -> v3: 20万", backfilled[0]["preview"])

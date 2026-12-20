"""Wiring, parent-callback telemetry propagation, and Stage 2 vs Stage 3 deterministic checks."""

from __future__ import annotations

import unittest
from collections.abc import Sequence
from typing import Any

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import MemorySaver

from runtime_service.middlewares.tool_cache import InMemoryToolCacheStore
from runtime_service.runtime import (
    ModelResiliencePolicy,
    ResilientModelCaller,
    RuntimeContext,
    RuntimePrincipal,
)
from runtime_service.services.enterprise_workflow_hybrid.backends import (
    SqliteMockBackend,
)
from runtime_service.services.enterprise_workflow_hybrid.dag_executor import (
    execute_hybrid_dag,
)
from runtime_service.services.enterprise_workflow_hybrid.domains import (
    build_hybrid_registry,
)
from runtime_service.services.enterprise_workflow_hybrid.router import try_l0_route
from runtime_service.services.enterprise_workflow_hybrid.schemas import (
    EnterpriseHybridState,
    ExecutionPlan,
    L1Classification,
    SubAgentResult,
)
from runtime_service.services.enterprise_workflow_hybrid.workflow import (
    HYBRID_DEPS_STORE,
    HybridRunDeps,
    _route_after_critic,
    _route_after_l0,
    _route_after_l1,
)


class _RecordingHandler(BaseCallbackHandler):
    def __init__(self) -> None:
        self.llm_starts = 0
        self.tool_starts: list[str] = []

    def on_llm_start(
        self, serialized: dict[str, Any], prompts: list[str], **kwargs: Any
    ) -> None:
        _ = (serialized, prompts, kwargs)
        self.llm_starts += 1

    def on_tool_start(
        self, serialized: dict[str, Any], input_str: str, **kwargs: Any
    ) -> None:
        _ = (input_str, kwargs)
        self.tool_starts.append(str(serialized.get("name") or "tool"))


class _FakeModel(GenericFakeChatModel):
    @property
    def _llm_type(self) -> str:
        return "fake-eval"

    def bind_tools(
        self, tools: Sequence[Any], *, tool_choice: str | None = None, **kwargs: Any
    ) -> _FakeModel:
        _ = (tools, tool_choice, kwargs)
        return self


class WiringAndBenchmarkTest(unittest.IsolatedAsyncioTestCase):
    async def test_parent_callbacks_propagate_into_subagent_spans(self) -> None:
        registry = build_hybrid_registry()
        backend = SqliteMockBackend(thread_id="cb-prop-1", db_path=":memory:")
        try:
            sa_res = SubAgentResult(
                status="ok",
                summary="风险探测完成",
                facts=[
                    {
                        "entity_id": "PRJ-FIN-2026",
                        "field": "risk_level",
                        "value": "high",
                        "source_ref": "inspect_project_risk_profile",
                    }
                ],
            )
            fake_sa = _FakeModel(
                messages=iter(
                    [
                        AIMessage(
                            content="",
                            tool_calls=[
                                {
                                    "id": "call_1",
                                    "name": "inspect_project_risk_profile",
                                    "args": {"project_id": "PRJ-FIN-2026"},
                                }
                            ],
                        ),
                        AIMessage(content=sa_res.model_dump_json()),
                    ]
                )
            )
            caller = ResilientModelCaller(
                primary_model=fake_sa,
                policy=ModelResiliencePolicy(enabled=False),
                primary_model_id="fake-flash",
            )
            deps = HybridRunDeps(
                thread_id="cb-prop-1",
                principal=RuntimePrincipal("u1", "t1", "p1", "developer", ()),
                registry=registry,
                backend=backend,
                flash_caller=caller,
                pro_caller=caller,
                flash_base_model=fake_sa,
                flash_fallback_base=None,
                flash_model_id="fake-flash",
                bundle_policy=ModelResiliencePolicy(enabled=False),
            )
            handler = _RecordingHandler()
            plan = ExecutionPlan(
                goal="检测回调链路透传",
                tasks=[
                    {
                        "task_id": "t1",
                        "domain": "compliance_approval",
                        "tool_name": "run_compliance_approval_audit",
                        "args": {
                            "project_id": "PRJ-FIN-2026",
                            "applicant_query": "EMP-001",
                            "change_summary": "budget check",
                            "requested_budget_delta": 220000.0,
                        },
                    }
                ],
            )
            dag_results, _ = await execute_hybrid_dag(
                plan=plan,
                registry=registry,
                deps=deps,
                parent_config={
                    "callbacks": [handler],
                    "metadata": {"run_id": "run-cb-1"},
                },
            )
            self.assertEqual(dag_results["t1"]["status"], "ok")
            # Sub-Agent's internal LLM calls & internal tool calls fired parent callback!
            self.assertGreaterEqual(handler.llm_starts, 2)
            self.assertIn("inspect_project_risk_profile", handler.tool_starts)
        finally:
            backend.close()

    async def test_kb_blocked_and_l0_baseline_scripts(self) -> None:
        # Script 1: L0 greeting short-circuits cleanly without Sub-Agent calls
        self.assertIsNotNone(try_l0_route("你好"))

        # Script 5b: KB grounding required + unbound knowledge backend triggers kb_blocked
        registry = build_hybrid_registry()
        backend = SqliteMockBackend(thread_id="kb-blk-1", db_path=":memory:")
        try:
            l1_json = L1Classification(
                tier="L2", intent_domains=["knowledge"], require_kb_grounding=True
            ).model_dump_json()
            l2_json = ExecutionPlan(
                goal="核对未绑定知识库制度",
                tasks=[
                    {
                        "task_id": "t_kb",
                        "domain": "knowledge",
                        "tool_name": "mcp_query_project_knowledge",
                        "args": {"query": "特批红线", "mode": "hybrid"},
                    }
                ],
            ).model_dump_json()
            fake_model = _FakeModel(
                messages=iter(
                    [
                        AIMessage(content=l1_json),
                        AIMessage(content=l2_json),
                        AIMessage(
                            content="由于未绑定项目知识库，已拒绝基于无依据制度生成结论。"
                        ),
                    ]
                )
            )
            caller = ResilientModelCaller(
                primary_model=fake_model,
                policy=ModelResiliencePolicy(enabled=False),
                primary_model_id="fake-flash",
            )
            deps = HybridRunDeps(
                thread_id="kb-blk-1",
                principal=RuntimePrincipal("u1", "t1", "p1", "developer", ()),
                registry=registry,
                backend=backend,
                flash_caller=caller,
                pro_caller=caller,
                flash_base_model=fake_model,
                flash_fallback_base=None,
                flash_model_id="fake-flash",
                bundle_policy=ModelResiliencePolicy(enabled=False),
                cache_store=InMemoryToolCacheStore(),
            )
            from langgraph.graph import END, START, StateGraph

            from runtime_service.services.enterprise_workflow_hybrid.nodes import (
                make_nodes,
            )

            g = StateGraph(EnterpriseHybridState, context_schema=RuntimeContext)
            for name, fn in make_nodes(HYBRID_DEPS_STORE.resolve).items():
                g.add_node(name, fn)
            g.add_edge(START, "prepare")
            g.add_edge("prepare", "l0_route")
            g.add_conditional_edges(
                "l0_route",
                _route_after_l0,
                {"synthesize": "synthesize", "l1_classify": "l1_classify"},
            )
            g.add_conditional_edges(
                "l1_classify",
                _route_after_l1,
                {"synthesize": "synthesize", "l2_plan": "l2_plan"},
            )
            g.add_edge("l2_plan", "dag_execute")
            g.add_edge("dag_execute", "critic_audit")
            g.add_conditional_edges(
                "critic_audit",
                _route_after_critic,
                {
                    "clarify": "clarify",
                    "l2_plan": "l2_plan",
                    "hitl_gate": "hitl_gate",
                    "synthesize": "synthesize",
                },
            )
            g.add_edge("clarify", "l2_plan")
            g.add_edge("hitl_gate", "synthesize")
            g.add_edge("synthesize", END)
            compiled = HYBRID_DEPS_STORE.bind(
                g.compile(checkpointer=MemorySaver()), deps
            )

            out = await compiled.ainvoke(
                {"messages": [HumanMessage(content="按照企业制度库解释预算特批要求")]},
                config={"configurable": {"thread_id": "kb-blk-1"}},
            )
            self.assertEqual(out["status"], "kb_blocked")
            self.assertEqual(out["critic_report"]["verdict"], "kb_blocked")
        finally:
            backend.close()

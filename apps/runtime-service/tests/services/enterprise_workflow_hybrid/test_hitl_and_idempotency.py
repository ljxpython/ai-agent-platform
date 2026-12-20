"""End-to-end HITL batch, schema re-validation, probe-only, and idempotency tests."""

from __future__ import annotations

import unittest
from collections.abc import Sequence
from typing import Any

from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command
from pydantic import BaseModel

from runtime_service.errors import RuntimeAuthError
from runtime_service.middlewares.tool_cache import InMemoryToolCacheStore
from runtime_service.runtime import (
    ModelResiliencePolicy,
    ResilientModelCaller,
    RuntimePrincipal,
)
from runtime_service.services.enterprise_workflow_hybrid.agent import get_agent
from runtime_service.services.enterprise_workflow_hybrid.domain_registry import (
    DomainSpec,
    DomainToolSpec,
    HybridDomainRegistry,
    SubAgentSpec,
)
from runtime_service.services.enterprise_workflow_hybrid.schemas import (
    ExecutionPlan,
    L1Classification,
    SubAgentResult,
)
from runtime_service.services.enterprise_workflow_hybrid.workflow import (
    HYBRID_DEPS_STORE,
    HybridRunDeps,
)


class _DummyReadIn(BaseModel):
    query: str


class _AuditIn(BaseModel):
    contract_id: str


class _EmailSendIn(BaseModel):
    to: str
    subject: str
    body: str


class _MemoExportIn(BaseModel):
    contract_id: str
    applicant_emp_id: str
    approver_emp_id: str
    note: str


class _FakeModel(GenericFakeChatModel):
    @property
    def _llm_type(self) -> str:
        return "fake-hybrid"

    def bind_tools(
        self, tools: Sequence[Any], *, tool_choice: str | None = None, **kwargs: Any
    ) -> _FakeModel:
        _ = (tools, tool_choice, kwargs)
        return self


class _MockBackend:
    def __init__(self) -> None:
        self.executed_keys: set[str] = set()
        self.writes: list[tuple[str, dict[str, Any]]] = []


class HitlAndIdempotencyTest(unittest.IsolatedAsyncioTestCase):
    async def test_probe_only_fails_closed(self) -> None:
        probe = await get_agent({"configurable": {"thread_id": "probe-1"}})
        with self.assertRaises(RuntimeAuthError) as ctx:
            await probe.ainvoke({"messages": [HumanMessage(content="hi")]})
        self.assertEqual(ctx.exception.code, "runtime.graph.probe_only")

    async def test_single_batch_hitl_approve_edit_reject_and_idempotent_replay(
        self,
    ) -> None:
        backend = _MockBackend()
        registry = HybridDomainRegistry()

        def _send_email(args: dict[str, Any], b: _MockBackend) -> dict[str, Any]:
            b.writes.append(("send_email", dict(args)))
            return {"status": "sent", "to": args["to"]}

        def _export_memo(args: dict[str, Any], b: _MockBackend) -> dict[str, Any]:
            b.writes.append(("export_contract_audit_memo", dict(args)))
            return {"status": "exported", "approver": args["approver_emp_id"]}

        def _read_clause(args: dict[str, Any], b: _MockBackend) -> dict[str, Any]:
            return {"clause": "7.3", "contract_id": args["contract_id"]}

        registry.register_domain(
            DomainSpec(
                domain="email",
                description="邮件域",
                execution_mode="direct",
                tools=(
                    DomainToolSpec(
                        domain="email",
                        name="send_email",
                        description="发送邮件",
                        input_model=_EmailSendIn,
                        handler=_send_email,
                        action_kind="write",
                        risk_level="high",
                    ),
                ),
            )
        )
        registry.register_domain(
            DomainSpec(
                domain="contract_audit",
                description="合同审计",
                execution_mode="subagent",
                subagent_spec=SubAgentSpec(
                    domain="contract_audit",
                    entry_tool_name="run_contract_audit",
                    entry_description="合同只读审计",
                    entry_input_model=_AuditIn,
                    system_prompt="输出 SubAgentResult。",
                    read_tools=(
                        DomainToolSpec(
                            domain="contract_audit",
                            name="read_contract_section",
                            description="读条款",
                            input_model=_AuditIn,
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
                        input_model=_MemoExportIn,
                        handler=_export_memo,
                        action_kind="write",
                        risk_level="high",
                    ),
                ),
            )
        )

        l1_json = L1Classification(
            tier="L2", intent_domains=["contract_audit", "email"]
        ).model_dump_json()
        l2_json = ExecutionPlan(
            goal="审计合同并发邮件、导出备忘",
            tasks=[
                {
                    "task_id": "t1",
                    "domain": "contract_audit",
                    "tool_name": "run_contract_audit",
                    "args": {"contract_id": "CTR-CLOUD-2026"},
                },
                {
                    "task_id": "t2",
                    "domain": "email",
                    "tool_name": "send_email",
                    "args": {
                        "to": "legal@corp.com",
                        "subject": "合同风险",
                        "body": "请核查",
                    },
                    "depends_on": ["t1"],
                },
                {
                    "task_id": "t3",
                    "domain": "email",
                    "tool_name": "send_email",
                    "args": {
                        "to": "vendor@ext.com",
                        "subject": "撤销邮件",
                        "body": "待定",
                    },
                    "depends_on": ["t1"],
                },
            ],
        ).model_dump_json()

        sa_json = SubAgentResult(
            status="ok",
            summary="审计完成，建议导出备忘。",
            pending_writes=[
                {
                    "domain": "contract_audit",
                    "tool_name": "export_contract_audit_memo",
                    "args": {
                        "contract_id": "CTR-CLOUD-2026",
                        "applicant_emp_id": "EMP-01",
                        "approver_emp_id": "EMP-VP-02",
                        "note": "初始备忘",
                    },
                    "rationale": "归档",
                }
            ],
        ).model_dump_json()

        flash_model = _FakeModel(
            messages=iter(
                [
                    AIMessage(content=l1_json),
                    AIMessage(content=l2_json),
                    AIMessage(content=sa_json),
                    AIMessage(content="审计与审批动作已完成执行。"),
                ]
            )
        )
        caller = ResilientModelCaller(
            primary_model=flash_model,
            policy=ModelResiliencePolicy(enabled=False),
            primary_model_id="fake-flash",
        )
        deps = HybridRunDeps(
            thread_id="th-hitl-1",
            principal=RuntimePrincipal("u1", "t1", "p1", "developer", ()),
            registry=registry,
            backend=backend,
            flash_caller=caller,
            pro_caller=caller,
            flash_base_model=flash_model,
            flash_fallback_base=None,
            flash_model_id="fake-flash",
            bundle_policy=ModelResiliencePolicy(enabled=False),
            cache_store=InMemoryToolCacheStore(),
        )

        # Compile fresh graph copy with MemorySaver checkpointer and bind deps
        from langgraph.graph import END, START, StateGraph

        from runtime_service.runtime import RuntimeContext
        from runtime_service.services.enterprise_workflow_hybrid.nodes import make_nodes
        from runtime_service.services.enterprise_workflow_hybrid.schemas import (
            EnterpriseHybridState,
        )
        from runtime_service.services.enterprise_workflow_hybrid.workflow import (
            _route_after_critic,
            _route_after_l0,
            _route_after_l1,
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
        compiled = HYBRID_DEPS_STORE.bind(g.compile(checkpointer=MemorySaver()), deps)

        run_cfg = {"configurable": {"thread_id": "th-hitl-1"}}
        first = await compiled.ainvoke(
            {
                "messages": [
                    HumanMessage(content="请审计 CTR-CLOUD-2026 并同步通知与导出备忘")
                ]
            },
            config=run_cfg,
        )
        self.assertIn("__interrupt__", first)
        payload = first["__interrupt__"][0].value
        self.assertEqual(payload["kind"], "hitl_approval")
        self.assertEqual(len(payload["pending_writes"]), 3)

        # Resume using official platform-web {decisions: [{type, edited_action}]} schema!
        resumed = await compiled.ainvoke(
            Command(
                resume={
                    "decisions": [
                        {
                            "type": "edit",
                            "edited_action": {
                                "name": "export_contract_audit_memo",
                                "args": {"note": "人工修订后高危备忘"},
                            },
                        },
                        {"type": "approve"},
                        {"type": "reject", "message": "暂不外发供应商"},
                    ]
                }
            ),
            config=run_cfg,
        )
        outcomes = resumed["hitl_outcomes"]
        self.assertEqual(
            [o["status"] for o in outcomes], ["executed", "executed", "rejected"]
        )
        self.assertEqual(len(backend.writes), 2)
        self.assertEqual(backend.writes[0][1]["note"], "人工修订后高危备忘")

        # Verify conflict-of-interest guard when user tries to edit approver == applicant
        from runtime_service.services.enterprise_workflow_hybrid.hitl_parser import (
            apply_hitl_decisions,
            parse_hitl_decisions,
        )

        self_approval = await apply_hitl_decisions(
            pending_writes=[payload["pending_writes"][0]],
            decisions=parse_hitl_decisions(
                {
                    "decisions": [
                        {
                            "index": 0,
                            "decision": "edit",
                            "edited_args": {"approver_emp_id": "EMP-01"},
                        }
                    ]
                },
                1,
            ),
            registry=registry,
            backend=backend,
            executed_keys=[],
            tenant_id="t1",
            project_id="p1",
        )
        self.assertEqual(self_approval[0][0].status, "validation_error")

        # Verify idempotency skip if re-executed with same key
        replayed = await apply_hitl_decisions(
            pending_writes=[payload["pending_writes"][0]],
            decisions=parse_hitl_decisions("approve", 1),
            registry=registry,
            backend=backend,
            executed_keys=resumed["executed_idempotency_keys"],
            tenant_id="t1",
            project_id="p1",
        )
        self.assertEqual(replayed[0][0].status, "skipped_idempotent")

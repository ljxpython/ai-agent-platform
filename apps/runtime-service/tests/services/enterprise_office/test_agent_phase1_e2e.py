"""Deterministic Phase 1 end-to-end orchestration tests with real SQLite mock store."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from runtime_service.middlewares.tool_cache import InMemoryToolCacheStore
from runtime_service.services.enterprise_office.domains import (
    build_office_domain_registry,
)
from runtime_service.services.enterprise_office.mock_store import MockOfficeStore
from runtime_service.services.enterprise_office.router import (
    SemanticRouter,
    build_l0_routes,
)
from runtime_service.services.enterprise_office.schemas import (
    ExecutionPlan,
    L1Decision,
    TaskNode,
)
from runtime_service.services.enterprise_office.workflow import build_office_graph


class _ScriptedModel:
    def __init__(self, responses: list[str]) -> None:
        self._responses = list(responses)
        self.calls = 0

    async def ainvoke(self, _messages, **_kwargs):
        self.calls += 1
        content = self._responses.pop(0) if self._responses else "ok"
        return AIMessage(content=content)


class _FakeMcpTool:
    def __init__(self, name: str, fn) -> None:
        self.name = name
        self.description = name
        self._fn = fn
        self.calls: list[dict[str, Any]] = []

    async def ainvoke(self, args: dict[str, Any]):
        self.calls.append(dict(args))
        return await self._fn(args)


def _kb_stub(mode_responses: dict[str, Any] | None = None):
    async def _fn(args: dict[str, Any]):
        if mode_responses is not None and "override" in mode_responses:
            return mode_responses["override"]
        return {
            "status": "ok",
            "sources": [
                {
                    "source_id": "src-02",
                    "document_id": "kd_" + "1" * 32,
                    "chunk_id": "chk-02",
                    "title": "[1] 02_研发项目分级与变更管理规范.md",
                    "kind": "knowledge",
                    "preview": "S级项目核心任务阻塞>=3天必须发起项目变更审批(project_change)，并知会项目Owner。",
                    "truncated": False,
                    "locator": {
                        "unit": "page",
                        "start": 2,
                        "end": 2,
                        "block_type": "text",
                    },
                }
            ],
        }

    return _FakeMcpTool("mcp_query_project_knowledge", _fn)


def test_phase1_e2e_l0_fast_path_uses_naive_kb_and_read_cache(tmp_path: Path) -> None:
    kb = _kb_stub()
    reg = build_office_domain_registry(mcp_tools=[kb])
    cache = InMemoryToolCacheStore()
    synth_model = _ScriptedModel(
        [
            "依据《[1] 02_研发项目分级与变更管理规范.md》，S级项目阻塞>=3天需发起变更审批。",
            "二次查询命中缓存：依据《[1] 02_研发项目分级与变更管理规范.md》，需发起变更审批。",
        ]
    )
    graph = build_office_graph(
        registry=reg,
        semantic_router=SemanticRouter(build_l0_routes(reg)),
        flash_model=_ScriptedModel([]),
        pro_model=synth_model,
        cache_store=cache,
        tool_context={"thread_id": "e2e-l0", "mock_db_dir": str(tmp_path)},
    )

    out1 = asyncio.run(
        graph.ainvoke(
            {"messages": [HumanMessage(content="查一下公司制度")]},
            config={"configurable": {"thread_id": "e2e-l0"}},
        )
    )
    assert out1["route_trace"]["tier"] == "L0"
    assert len(kb.calls) == 1
    assert kb.calls[0]["mode"] == "naive"
    assert "02_研发项目分级与变更管理规范.md" in out1["messages"][-1].content

    out2 = asyncio.run(
        graph.ainvoke(
            {"messages": [HumanMessage(content="查一下公司制度")]},
            config={"configurable": {"thread_id": "e2e-l0"}},
        )
    )
    # Second identical L0 read hits InMemoryToolCacheStore without calling MCP again
    assert len(kb.calls) == 1
    assert out2["dag_results"]["t1"]["_cache_hit"] is True


def test_phase1_e2e_q4_multi_domain_conflict_hitl_and_restart_idempotency(
    tmp_path: Path,
) -> None:
    kb = _kb_stub()
    reg = build_office_domain_registry(mcp_tools=[kb])

    l1_json = L1Decision(
        is_multi_intent=True,
        needs_deep_reasoning=True,
        require_kb_grounding=True,
        semantic_query="跨会议、项目、制度、HR与审批多域协同",
    ).model_dump_json()

    plan_json = ExecutionPlan(
        tasks=[
            TaskNode(
                task_id="t1",
                domain="meeting",
                tool_name="search_meetings",
                action_kind="read",
                args={"project_id": "PRJ-Q4-PAY"},
                rationale="读取上周复盘纪要",
            ),
            TaskNode(
                task_id="t2",
                domain="project",
                tool_name="query_project_tasks",
                action_kind="read",
                args={"project_id": "PRJ-Q4-PAY"},
                rationale="核对项目任务台账",
            ),
            TaskNode(
                task_id="t3",
                domain="knowledge",
                tool_name="mcp_query_project_knowledge",
                action_kind="read",
                args={"query": "S级项目阻塞>=3天变更审批规则"},
                rationale="检索制度依据",
            ),
            TaskNode(
                task_id="t4",
                domain="hr_admin",
                tool_name="lookup_employee",
                action_kind="read",
                args={"query": "张伟"},
                rationale="核实项目Owner信息与邮箱",
            ),
            TaskNode(
                task_id="t5",
                domain="approval",
                tool_name="submit_approval",
                action_kind="write",
                depends_on=["t2", "t3", "t4"],
                args={
                    "category": "project_change",
                    "project_id": "PRJ-Q4-PAY",
                    "applicant_emp_id": "EMP-1001",
                    "approver_emp_id": "{{t4.employee.emp_id}}",
                    "reason": "TASK-PAY-03 银行证书阻塞 3 天",
                    "payload": {"delay_days": 3},
                },
                rationale="发起项目变更审批单",
            ),
            TaskNode(
                task_id="t6",
                domain="email",
                tool_name="send_email",
                action_kind="write",
                depends_on=["t4"],
                args={
                    "to_emails": ["{{t4.employee.email}}"],
                    "subject": "PRJ-Q4-PAY 进度风险与变更提醒",
                    "body": "项目存在会议纪要与台账不一致风险，请审核变更单。",
                },
                rationale="发邮件知会项目Owner",
            ),
        ],
        require_kb_grounding=True,
        summary_goal="核对PRJ-Q4-PAY进展冲突并发起变更与邮件通知",
    ).model_dump_json()

    flash_model = _ScriptedModel([l1_json])
    pro_model = _ScriptedModel(
        [
            plan_json,
            (
                "⚠️ 已检测到会议口径（可全量）与项目台账（TASK-PAY-03 blocked 3天）存在冲突。"
                "变更审批已提交落库，邮件通知已按您的决定取消。"
            ),
        ]
    )

    graph = build_office_graph(
        registry=reg,
        semantic_router=SemanticRouter(build_l0_routes(reg)),
        flash_model=flash_model,
        pro_model=pro_model,
        tool_context={"thread_id": "e2e-q4", "mock_db_dir": str(tmp_path)},
    )
    compiled = graph.builder.compile(
        checkpointer=InMemorySaver(), name="enterprise_office_assistant"
    )
    cfg = {"configurable": {"thread_id": "e2e-q4"}}

    paused = asyncio.run(
        compiled.ainvoke(
            {
                "messages": [
                    HumanMessage(
                        content="整理PRJ-Q4-PAY上周会议纪要并核对项目台账，按公司制度为阻塞任务向张伟发起变更审批，同时邮件通知他"
                    )
                ]
            },
            config=cfg,
        )
    )
    assert kb.calls[0]["mode"] == "mix"
    assert paused["critic_report"]["status"] == "conflict_detected"
    assert "__interrupt__" in paused
    intr = paused["__interrupt__"][0].value
    assert intr["kind"] == "office_write_approval"
    assert len(intr["action_requests"]) == 2
    assert intr["action_requests"][0]["args"]["approver_emp_id"] == "EMP-1002"
    assert intr["action_requests"][1]["args"]["to_emails"] == [
        "zhangwei@acmecorp.example"
    ]

    # Approve submit_approval (t5), reject send_email (t6)
    resumed = asyncio.run(
        compiled.ainvoke(
            Command(resume={"decisions": [{"type": "approve"}, {"type": "reject"}]}),
            config=cfg,
        )
    )
    assert resumed["hitl_outcomes"][0]["status"] == "ok"
    apr_id = resumed["hitl_outcomes"][0]["result"]["approval_id"]
    assert resumed["hitl_outcomes"][1]["status"] == "cancelled"

    # Verify SQLite persistence: 1 new approval added (seed 2 + 1 = 3), 0 sent emails added
    store = MockOfficeStore(thread_id="e2e-q4", base_dir=tmp_path)
    with store.session() as conn:
        apr_rows = conn.execute("SELECT * FROM approval_requests").fetchall()
        sent_rows = conn.execute(
            "SELECT * FROM emails WHERE folder = 'sent'"
        ).fetchall()
        assert len(apr_rows) == 3
        assert len(sent_rows) == 0

    # Simulate process restart / new store: re-invoking same idempotency_key does not duplicate row
    idem_key = resumed["pending_writes"][0]["idempotency_key"]
    spec = reg.get_tool("submit_approval")
    replayed = asyncio.run(
        spec.handler(
            resumed["pending_writes"][0]["args"],
            {
                "thread_id": "e2e-q4",
                "mock_db_dir": str(tmp_path),
                "idempotency_key": idem_key,
            },
        )
    )
    assert replayed["_idempotent_replay"] is True
    assert replayed["approval_id"] == apr_id
    with store.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM approval_requests").fetchone()[0] == 3


def test_phase1_e2e_ambiguous_name_triggers_clarification_and_resumes(
    tmp_path: Path,
) -> None:
    reg = build_office_domain_registry(mcp_tools=[_kb_stub()])
    l1_json = L1Decision(
        is_multi_intent=True,
        needs_deep_reasoning=True,
        require_kb_grounding=False,
        semantic_query="查找姓王主管并发起通知",
    ).model_dump_json()

    plan_1 = ExecutionPlan(
        tasks=[
            TaskNode(
                task_id="t1",
                domain="hr_admin",
                tool_name="lookup_employee",
                action_kind="read",
                args={"query": "王总"},
                rationale="先检索王总精确信息",
            )
        ],
        require_kb_grounding=False,
        summary_goal="确认王总真实工号与邮箱",
    ).model_dump_json()

    plan_2 = ExecutionPlan(
        tasks=[
            TaskNode(
                task_id="t1",
                domain="hr_admin",
                tool_name="lookup_employee",
                action_kind="read",
                args={"query": "王强"},
                rationale="按澄清结果精确查询王强",
            ),
            TaskNode(
                task_id="t2",
                domain="email",
                tool_name="send_email",
                action_kind="write",
                depends_on=["t1"],
                args={
                    "to_emails": ["{{t1.employee.email}}"],
                    "subject": "架构会议同步",
                    "body": "请查收会议日程。",
                },
                rationale="发送通知邮件给王强",
            ),
        ],
        require_kb_grounding=False,
        summary_goal="发送邮件给王强",
    ).model_dump_json()

    flash_model = _ScriptedModel([l1_json])
    pro_model = _ScriptedModel(
        [
            plan_1,
            plan_2,
            "已根据您的确认将邮件发送至 wangqiang@acmecorp.example。",
        ]
    )

    graph = build_office_graph(
        registry=reg,
        semantic_router=SemanticRouter(build_l0_routes(reg)),
        flash_model=flash_model,
        pro_model=pro_model,
        tool_context={"thread_id": "e2e-ambig", "mock_db_dir": str(tmp_path)},
    )
    compiled = graph.builder.compile(
        checkpointer=InMemorySaver(), name="enterprise_office_assistant"
    )
    cfg = {"configurable": {"thread_id": "e2e-ambig"}}

    paused_clarify = asyncio.run(
        compiled.ainvoke(
            {
                "messages": [
                    HumanMessage(content="麻烦帮我给王总发一封架构会议同步邮件")
                ]
            },
            config=cfg,
        )
    )
    intr1 = paused_clarify["__interrupt__"][0].value
    assert intr1["kind"] == "office_clarification"
    assert any("王强" in opt for opt in intr1["options"])
    assert any("王敏" in opt for opt in intr1["options"])

    paused_hitl = asyncio.run(
        compiled.ainvoke(
            Command(
                resume={
                    "decisions": [
                        {
                            "type": "edit",
                            "edited_action": {
                                "name": "office_clarification",
                                "args": {"answer": "王强（技术总监）"},
                            },
                        }
                    ]
                }
            ),
            config=cfg,
        )
    )
    intr2 = paused_hitl["__interrupt__"][0].value
    assert intr2["kind"] == "office_write_approval"
    assert intr2["action_requests"][0]["args"]["to_emails"] == [
        "wangqiang@acmecorp.example"
    ]

    final = asyncio.run(
        compiled.ainvoke(
            Command(resume={"decisions": [{"type": "approve"}]}), config=cfg
        )
    )
    assert final["hitl_outcomes"][0]["status"] == "ok"


def test_phase1_e2e_kb_no_hit_hard_blocks_synthesis_and_writes(tmp_path: Path) -> None:
    empty_kb = _kb_stub({"override": {"status": "no_hit", "sources": []}})
    reg = build_office_domain_registry(mcp_tools=[empty_kb])

    l1_json = L1Decision(
        is_multi_intent=False,
        needs_deep_reasoning=False,
        target_domain="knowledge",
        tool_name="mcp_query_project_knowledge",
        args={"query": "南极洲派驻每日补贴多少钱", "mode": "naive"},
        semantic_query="查询未录入的海外补贴细则",
        require_kb_grounding=True,
    ).model_dump_json()

    # Pro model must NOT be invoked for synthesis when Critic hard-blocks on empty KB!
    flash_model = _ScriptedModel([l1_json])
    pro_model = _ScriptedModel([])

    graph = build_office_graph(
        registry=reg,
        semantic_router=SemanticRouter(build_l0_routes(reg)),
        flash_model=flash_model,
        pro_model=pro_model,
        tool_context={"thread_id": "e2e-kb-block", "mock_db_dir": str(tmp_path)},
    )
    out = asyncio.run(
        graph.ainvoke(
            {
                "messages": [
                    HumanMessage(
                        content="按照公司最新的海外派驻员工津贴与补助细则，派驻南极洲考察站出差每天补贴标准是多少？"
                    )
                ]
            },
            config={"configurable": {"thread_id": "e2e-kb-block"}},
        )
    )
    assert out["critic_report"]["status"] == "kb_blocked"
    assert pro_model.calls == 0
    assert "未检索到" in out["messages"][-1].content

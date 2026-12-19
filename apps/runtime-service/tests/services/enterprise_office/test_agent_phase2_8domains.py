"""Phase 2 8-domain end-to-end collaboration tests proving zero orchestration-core changes."""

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


class _FakeMcpTool:
    def __init__(self, name: str, fn) -> None:
        self.name = name
        self.description = name
        self._fn = fn

    async def ainvoke(self, args: dict[str, Any]):
        return await self._fn(args)


class _ScriptedModel:
    def __init__(self, responses: list[str]) -> None:
        self._responses = list(responses)
        self.calls = 0

    async def ainvoke(self, _messages, **_kwargs):
        self.calls += 1
        content = self._responses.pop(0) if self._responses else "ok"
        return AIMessage(content=content)


def test_l0_routes_all_phase2_domains_without_router_changes(tmp_path: Path) -> None:
    async def _kb(args: dict[str, Any]):
        return {
            "status": "ok",
            "sources": [
                {
                    "source_id": "s1",
                    "document_id": "kd_" + "a" * 32,
                    "chunk_id": "c1",
                    "title": "[1] 02_研发项目分级与变更管理规范.md",
                    "kind": "knowledge",
                    "preview": "规范要求项目台账真实准确。",
                    "truncated": False,
                }
            ],
        }

    reg = build_office_domain_registry(
        mcp_tools=[_FakeMcpTool("mcp_query_project_knowledge", _kb)]
    )
    router = SemanticRouter(build_l0_routes(reg))

    # Newly added document & data domains must work on L0 directly without editing router.py!
    doc_match = asyncio.run(router.match("查一下项目周报文档"))
    assert doc_match.label == "document"

    data_match = asyncio.run(router.match("查一下项目预算和工时数据"))
    assert data_match.label == "data"

    graph = build_office_graph(
        registry=reg,
        semantic_router=router,
        flash_model=_ScriptedModel([]),
        pro_model=_ScriptedModel(
            ["已查出 W50 周报与预算工时数据。", "已查出预算消耗率 81.67%。"]
        ),
        cache_store=InMemoryToolCacheStore(),
        tool_context={"thread_id": "phase2-l0", "mock_db_dir": str(tmp_path)},
    )
    doc_out = asyncio.run(
        graph.ainvoke(
            {"messages": [HumanMessage(content="查一下项目周报文档")]},
            config={"configurable": {"thread_id": "phase2-l0"}},
        )
    )
    assert doc_out["route_trace"]["tier"] == "L0"
    assert doc_out["dag_results"]["t1"]["domain"] == "document"

    data_out = asyncio.run(
        graph.ainvoke(
            {"messages": [HumanMessage(content="查一下项目预算和工时数据")]},
            config={"configurable": {"thread_id": "phase2-l0"}},
        )
    )
    assert data_out["route_trace"]["tier"] == "L0"
    assert data_out["dag_results"]["t1"]["domain"] == "data"
    assert data_out["dag_results"]["t1"]["summary"]["overall_burn_rate_pct"] > 0


def test_phase2_8_domain_full_workflow_diff_metrics_critic_hitl_edit_and_verify(
    tmp_path: Path,
) -> None:
    async def _kb(args: dict[str, Any]):
        return {
            "status": "ok",
            "sources": [
                {
                    "source_id": "s-sec",
                    "document_id": "kd_" + "b" * 32,
                    "chunk_id": "c-sec",
                    "title": "[1] 05_信息安全、会议纪要与对外沟通红线.md",
                    "kind": "knowledge",
                    "preview": "存在会议口头结论与台账冲突时，正式纪要/周报需如实披露差异后再推送。",
                    "truncated": False,
                }
            ],
        }

    reg = build_office_domain_registry(
        mcp_tools=[_FakeMcpTool("mcp_query_project_knowledge", _kb)]
    )
    l1_json = L1Decision(
        is_multi_intent=True,
        needs_deep_reasoning=True,
        require_kb_grounding=True,
        semantic_query="跨8域汇总Q4周报差异、指标数据、台账冲突并审批导出和发信",
    ).model_dump_json()

    plan_json = ExecutionPlan(
        tasks=[
            TaskNode(
                task_id="t1",
                domain="meeting",
                tool_name="search_meetings",
                action_kind="read",
                args={"project_id": "PRJ-Q4-PAY"},
                rationale="查上周会议纪要",
            ),
            TaskNode(
                task_id="t2",
                domain="project",
                tool_name="query_project_tasks",
                action_kind="read",
                args={"project_id": "PRJ-Q4-PAY"},
                rationale="核对任务台账",
            ),
            TaskNode(
                task_id="t3",
                domain="data",
                tool_name="query_business_metrics",
                action_kind="read",
                args={"project_id": "PRJ-Q4-PAY"},
                rationale="查询预算消耗率与工时偏差",
            ),
            TaskNode(
                task_id="t4",
                domain="document",
                tool_name="diff_office_docs",
                action_kind="read",
                args={"doc_id_a": "DOC-PAY-W49", "doc_id_b": "DOC-PAY-W50"},
                rationale="对比上周计划与本周草稿差异",
            ),
            TaskNode(
                task_id="t5",
                domain="knowledge",
                tool_name="mcp_query_project_knowledge",
                action_kind="read",
                args={"query": "会议纪要冲突与项目周报对外同步规范"},
                rationale="检索信息安全与周报规范",
            ),
            TaskNode(
                task_id="t6",
                domain="hr_admin",
                tool_name="lookup_employee",
                action_kind="read",
                args={"query": "张伟"},
                rationale="确认项目Owner工号与邮箱",
            ),
            TaskNode(
                task_id="t7",
                domain="approval",
                tool_name="query_approvals",
                action_kind="read",
                args={"applicant_emp_id": "EMP-1001"},
                rationale="查看已有在途审批单",
            ),
            TaskNode(
                task_id="t8",
                domain="document",
                tool_name="export_office_doc",
                action_kind="write",
                depends_on=["t3", "t4", "t5"],
                args={
                    "project_id": "PRJ-Q4-PAY",
                    "title": "Q4 支付网关重构项目正式周报（W50）",
                    "content_md": "初版周报正文",
                    "author_emp_id": "EMP-1007",
                },
                rationale="导出本周正式项目周报",
            ),
            TaskNode(
                task_id="t9",
                domain="email",
                tool_name="send_email",
                action_kind="write",
                depends_on=["t6", "t8"],
                args={
                    "to_emails": ["{{t6.employee.email}}"],
                    "subject": "W50 正式项目周报与红灯阻塞提醒",
                    "body": "正式周报已归档，请查收并关注 TASK-PAY-03 风险。",
                },
                rationale="发邮件通知项目Owner",
            ),
        ],
        require_kb_grounding=True,
        summary_goal="跨8域取证、比对W49/W50差异并审批导出正式周报与通知",
    ).model_dump_json()

    graph = build_office_graph(
        registry=reg,
        semantic_router=SemanticRouter(build_l0_routes(reg)),
        flash_model=_ScriptedModel([l1_json]),
        pro_model=_ScriptedModel(
            [
                plan_json,
                "⚠️ 冲突提示已展示；已按修改后的正文导出 W50 正式周报 v3，并已向张伟发送通知邮件。",
            ]
        ),
        tool_context={"thread_id": "phase2-8dom", "mock_db_dir": str(tmp_path)},
    )
    compiled = graph.builder.compile(
        checkpointer=InMemorySaver(), name="enterprise_office_assistant"
    )
    cfg = {"configurable": {"thread_id": "phase2-8dom"}}

    paused = asyncio.run(
        compiled.ainvoke(
            {
                "messages": [
                    HumanMessage(
                        content="读取Q4会议纪要、台账、预算工时数据，对比W49与W50周报差异并按制度审批导出正式周报和发邮件通知张伟"
                    )
                ]
            },
            config=cfg,
        )
    )
    assert paused["route_trace"]["dag_waves"][0] == [
        "t1",
        "t2",
        "t3",
        "t4",
        "t5",
        "t6",
        "t7",
    ]
    assert paused["critic_report"]["status"] == "conflict_detected"
    assert paused["dag_results"]["t3"]["metrics"][0]["budget_burn_rate_pct"] == 81.67
    assert paused["dag_results"]["t4"]["changed"] is True

    intr = paused["__interrupt__"][0].value
    assert len(intr["action_requests"]) == 2

    edited_doc_args = {
        **intr["action_requests"][0]["args"],
        "content_md": "# 正式周报 W50（已核对风险）\n- 已标注会议口径与 TASK-PAY-03 blocked 差异。",
    }
    resumed = asyncio.run(
        compiled.ainvoke(
            Command(
                resume={
                    "decisions": [
                        {
                            "type": "edit",
                            "edited_action": {
                                "name": "export_office_doc",
                                "args": edited_doc_args,
                            },
                        },
                        {"type": "approve"},
                    ]
                }
            ),
            config=cfg,
        )
    )
    assert resumed["hitl_outcomes"][0]["status"] == "ok"
    assert resumed["hitl_outcomes"][0]["result"]["version"] == 3
    assert resumed["hitl_outcomes"][1]["status"] == "ok"

    # Second read verifies the edited formal doc v3 really landed in SQLite
    v3_read = asyncio.run(
        reg.get_tool("read_office_doc").handler(
            {"project_id": "PRJ-Q4-PAY", "version": 3},
            {"thread_id": "phase2-8dom", "mock_db_dir": str(tmp_path)},
        )
    )
    assert v3_read["status"] == "ok"
    assert "已核对风险" in v3_read["doc"]["content_md"]

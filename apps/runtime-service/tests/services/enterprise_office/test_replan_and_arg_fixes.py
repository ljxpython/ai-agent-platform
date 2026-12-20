"""Regression tests for meeting attendees, doc project_id inheritance, and bounded replan."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import InMemorySaver

from runtime_service.services.enterprise_office.critic import audit_dag_results
from runtime_service.services.enterprise_office.dag_executor import (
    DagExecutionOutput,
    execute_dag,
)
from runtime_service.services.enterprise_office.domains import (
    build_office_domain_registry,
)
from runtime_service.services.enterprise_office.domains.meeting import (
    save_meeting_minutes_handler,
    search_meetings_handler,
)
from runtime_service.services.enterprise_office.schemas import ExecutionPlan, TaskNode
from runtime_service.services.enterprise_office.workflow import build_office_graph


class _FakeModel:
    def __init__(self, responses: list[str]) -> None:
        self._responses = list(responses)
        self.calls: list[Any] = []

    async def ainvoke(self, messages: Any, **_kwargs: Any) -> AIMessage:
        self.calls.append(messages)
        text = self._responses.pop(0) if self._responses else "done"
        return AIMessage(content=text)


def test_save_meeting_minutes_persists_attendees_and_action_items(tmp_path) -> None:
    async def _run() -> None:
        ctx = {"thread_id": "t-meeting-attendees", "data_dir": str(tmp_path)}
        out = await save_meeting_minutes_handler(
            {
                "project_id": "PRJ-Q4-PAY",
                "title": "Q4 复盘同步会",
                "summary": "确认证书卡点并同步排期。",
                "attendees": ["李明", "王强"],
                "action_items": ["跟进银行侧证书"],
            },
            ctx,
        )
        assert out["status"] == "ok"
        assert out["attendees"] == ["李明", "王强"]
        assert out["action_items"] == ["跟进银行侧证书"]

        found = await search_meetings_handler(
            {"project_id": "PRJ-Q4-PAY", "keyword": "Q4 复盘同步会"}, ctx
        )
        assert found["status"] == "ok"
        matched = [m for m in found["meetings"] if m["meeting_id"] == out["meeting_id"]]
        assert matched
        assert matched[0]["attendees"] == ["李明", "王强"]
        assert matched[0]["action_items"] == ["跟进银行侧证书"]

    asyncio.run(_run())


def test_export_office_doc_inherits_unique_project_id_from_predecessor(
    tmp_path,
) -> None:
    async def _run() -> None:
        registry = build_office_domain_registry()
        plan = ExecutionPlan(
            tasks=[
                TaskNode(
                    task_id="t1",
                    domain="document",
                    tool_name="read_office_doc",
                    action_kind="read",
                    args={"project_id": "PRJ-Q4-PAY"},
                ),
                TaskNode(
                    task_id="t2",
                    domain="document",
                    tool_name="export_office_doc",
                    action_kind="write",
                    args={
                        "title": "Q4 支付网关周报",
                        "content_md": "# 周报正文",
                        "author_emp_id": "EMP-1001",
                    },
                    depends_on=["t1"],
                ),
            ],
            require_kb_grounding=False,
            summary_goal="导出周报",
        )
        output = await execute_dag(
            plan,
            registry,
            context={"thread_id": "t-doc-inherit", "data_dir": str(tmp_path)},
        )
        assert len(output.pending_writes) == 1
        assert output.pending_writes[0].args["project_id"] == "PRJ-Q4-PAY"

    asyncio.run(_run())


def test_submit_approval_infers_project_id_and_project_change_payload(tmp_path) -> None:
    async def _run() -> None:
        registry = build_office_domain_registry()
        plan = ExecutionPlan(
            tasks=[
                TaskNode(
                    task_id="t1",
                    domain="project",
                    tool_name="query_project_tasks",
                    action_kind="read",
                    args={"project_id": "PRJ-Q4-PAY"},
                ),
                TaskNode(
                    task_id="t2",
                    domain="approval",
                    tool_name="submit_approval",
                    action_kind="write",
                    args={
                        "category": "project_change",
                        "applicant_emp_id": "EMP-1003",
                        "approver_emp_id": "EMP-1002",
                        "reason": "关键任务阻塞 3 天",
                    },
                    depends_on=["t1"],
                ),
            ],
            require_kb_grounding=False,
            summary_goal="发起项目变更审批",
        )
        output = await execute_dag(
            plan,
            registry,
            context={"thread_id": "t-approval-infer", "data_dir": str(tmp_path)},
        )
        assert len(output.pending_writes) == 1
        args = output.pending_writes[0].args
        assert args["project_id"] == "PRJ-Q4-PAY"
        assert args["payload"]["project_id"] == "PRJ-Q4-PAY"
        assert "TASK-PAY-03" in args["payload"]["blocked_tasks"]
        assert args["payload"]["delay_days"] >= 3
        assert args["payload"]["approver_emp_id"] == "EMP-1002"

    asyncio.run(_run())


def test_critic_triggers_needs_replan_only_when_allowed() -> None:
    async def _run() -> None:
        registry = build_office_domain_registry()
        plan = ExecutionPlan(
            tasks=[
                TaskNode(
                    task_id="t1",
                    domain="project",
                    tool_name="query_project_tasks",
                    action_kind="read",
                    args={"project_id": "PRJ-Q4-PAY"},
                )
            ],
            require_kb_grounding=False,
            summary_goal="核查项目任务",
        )
        dag_output = DagExecutionOutput(
            results={
                "t1": {
                    "status": "ok",
                    "domain": "project",
                    "tool": "query_project_tasks",
                    "tasks": [
                        {
                            "task_id": "TASK-PAY-03",
                            "status": "blocked",
                            "delay_days": 3,
                        }
                    ],
                }
            },
            pending_writes=[],
            waves=[["t1"]],
        )
        report_replan = await audit_dag_results(
            plan, dag_output, registry, allow_replan=True
        )
        assert report_replan.status == "needs_replan"
        assert report_replan.missing_evidence

        report_capped = await audit_dag_results(
            plan, dag_output, registry, allow_replan=False
        )
        assert report_capped.status == "ok"

    asyncio.run(_run())


def test_workflow_executes_bounded_single_replan_and_merges_results(tmp_path) -> None:
    class _FakeKbTool:
        name = "mcp_query_project_knowledge"

        async def ainvoke(self, _args: dict[str, Any]) -> dict[str, Any]:
            return {
                "status": "ok",
                "sources": [
                    {
                        "source_id": "s1",
                        "document_id": "d1",
                        "title": "02_研发项目分级与变更管理规范.md",
                        "preview": "关键任务阻塞>=3天必须发起项目变更审批。",
                    }
                ],
            }

    async def _run() -> None:
        registry = build_office_domain_registry(mcp_tools=[_FakeKbTool()])
        l1_model = _FakeModel(
            [
                json.dumps(
                    {
                        "is_multi_intent": True,
                        "needs_deep_reasoning": True,
                        "target_domain": None,
                        "tool_name": None,
                    },
                    ensure_ascii=False,
                )
            ]
        )
        control_model = _FakeModel(
            [
                json.dumps(
                    {
                        "tasks": [
                            {
                                "task_id": "t1",
                                "domain": "project",
                                "tool_name": "query_project_tasks",
                                "action_kind": "read",
                                "args": {"project_id": "PRJ-Q4-PAY"},
                            }
                        ],
                        "require_kb_grounding": False,
                        "summary_goal": "检查项目延误",
                    },
                    ensure_ascii=False,
                ),
                json.dumps(
                    {
                        "tasks": [
                            {
                                "task_id": "r1",
                                "domain": "knowledge",
                                "tool_name": "mcp_query_project_knowledge",
                                "action_kind": "read",
                                "args": {"query": "研发项目阻塞变更审批规则"},
                            }
                        ],
                        "require_kb_grounding": True,
                        "summary_goal": "补查审批制度",
                    },
                    ensure_ascii=False,
                ),
            ]
        )
        pro_model = _FakeModel(["已核查任务阻塞并补查项目变更审批制度。"])

        graph = build_office_graph(
            registry=registry,
            flash_model=l1_model,
            control_model=control_model,
            pro_model=pro_model,
            tool_context={"thread_id": "t-bounded-replan", "data_dir": str(tmp_path)},
        ).with_config({"checkpointer": InMemorySaver()})

        result = await graph.ainvoke(
            {
                "messages": [
                    HumanMessage(
                        content="核查 Q4 支付项目有没有延期，按规定要不要提变更审批？"
                    )
                ]
            },
            config={"configurable": {"thread_id": "t-bounded-replan"}},
        )
        trace = result["route_trace"]
        assert trace["replan_count"] == 1
        assert "t1" in result["dag_results"]
        assert "r1" in result["dag_results"]
        assert len(control_model.calls) == 2

    asyncio.run(_run())

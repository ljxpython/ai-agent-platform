"""Tests for StateGraph native HITL interrupt/resume, edit/reject, clarification, and idempotency."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from runtime_service.services.enterprise_office.domain_registry import (
    DomainRegistry,
    DomainSpec,
    DomainToolSpec,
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


def test_hitl_approve_edit_reject_and_kb_block_end_to_end() -> None:
    write_log: list[tuple[str, dict[str, Any], str]] = []
    ambiguous_once = {"done": False}

    async def lookup_emp(
        args: Mapping[str, Any], _ctx: Mapping[str, Any]
    ) -> dict[str, Any]:
        q = str(args.get("query") or "")
        if "王" in q and not ambiguous_once["done"] and "王强" not in q:
            ambiguous_once["done"] = True
            return {
                "status": "ambiguous",
                "query": q,
                "candidates": [
                    {
                        "emp_id": "EMP-01",
                        "name": "王强",
                        "email": "wangqiang@corp.local",
                    },
                    {"emp_id": "EMP-02", "name": "王敏", "email": "wangmin@corp.local"},
                ],
            }
        return {
            "status": "ok",
            "emp_id": "EMP-01",
            "name": "王强",
            "email": "wangqiang@corp.local",
        }

    async def kb_search(
        args: Mapping[str, Any], _ctx: Mapping[str, Any]
    ) -> dict[str, Any]:
        if "火星" in str(args.get("query") or ""):
            return {"status": "no_hit", "sources": []}
        return {
            "status": "ok",
            "sources": [{"title": "[1] 规范.md", "preview": "超期须变更审批"}],
        }

    async def send_mail(
        args: Mapping[str, Any], ctx: Mapping[str, Any]
    ) -> dict[str, Any]:
        write_log.append(
            ("send_email", dict(args), str(ctx.get("idempotency_key") or ""))
        )
        return {"status": "ok", "message_id": "MSG-100"}

    registry = DomainRegistry.from_domains(
        [
            DomainSpec(
                domain="hr_admin",
                description="HR",
                tools=(
                    DomainToolSpec(
                        "lookup_employee", "hr_admin", "read", "查人", lookup_emp
                    ),
                ),
            ),
            DomainSpec(
                domain="knowledge",
                description="KB",
                tools=(
                    DomainToolSpec(
                        "mcp_query_project_knowledge",
                        "knowledge",
                        "read",
                        "查制度",
                        kb_search,
                    ),
                ),
            ),
            DomainSpec(
                domain="email",
                description="邮件",
                tools=(
                    DomainToolSpec(
                        "send_email",
                        "email",
                        "write",
                        "发邮件",
                        send_mail,
                        required_args=("to_emails", "subject", "body"),
                    ),
                ),
            ),
        ]
    )

    # Scenario A: Ambiguous lookup -> clarify interrupt -> re-plan -> write HITL edit -> approve!
    l1_escalate = json.dumps({"is_multi_intent": True, "needs_deep_reasoning": True})
    l2_ambig_plan = json.dumps(
        {
            "tasks": [
                {
                    "task_id": "t1",
                    "domain": "hr_admin",
                    "tool_name": "lookup_employee",
                    "action_kind": "read",
                    "args": {"query": "王总"},
                },
                {
                    "task_id": "t2",
                    "domain": "knowledge",
                    "tool_name": "mcp_query_project_knowledge",
                    "action_kind": "read",
                    "args": {"query": "项目变更通知规则"},
                },
                {
                    "task_id": "t3",
                    "domain": "email",
                    "tool_name": "send_email",
                    "action_kind": "write",
                    "args": {
                        "to_emails": ["{{t1.email}}"],
                        "subject": "项目提醒",
                        "body": "初稿内容",
                    },
                    "depends_on": ["t1", "t2"],
                },
            ],
            "require_kb_grounding": True,
            "summary_goal": "通知王总",
        }
    )
    l2_clarified_plan = json.dumps(
        {
            "tasks": [
                {
                    "task_id": "t1",
                    "domain": "hr_admin",
                    "tool_name": "lookup_employee",
                    "action_kind": "read",
                    "args": {"query": "王强"},
                },
                {
                    "task_id": "t2",
                    "domain": "knowledge",
                    "tool_name": "mcp_query_project_knowledge",
                    "action_kind": "read",
                    "args": {"query": "项目变更通知规则"},
                },
                {
                    "task_id": "t3",
                    "domain": "email",
                    "tool_name": "send_email",
                    "action_kind": "write",
                    "args": {
                        "to_emails": ["{{t1.email}}"],
                        "subject": "项目提醒",
                        "body": "初稿内容",
                    },
                    "depends_on": ["t1", "t2"],
                },
            ],
            "require_kb_grounding": True,
            "summary_goal": "通知王强",
        }
    )
    flash = _ScriptedModel([l1_escalate])
    pro = _ScriptedModel(
        [
            l2_ambig_plan,
            l2_clarified_plan,
            "已根据您的修改向 wangqiang@corp.local 发送邮件。",
        ]
    )

    graph = build_office_graph(
        registry=registry,
        flash_model=flash,
        pro_model=pro,
        tool_context={"thread_id": "th-hitl-1", "project_id": "p1"},
        access_policy="review",
    )
    graph.checkpointer = InMemorySaver()
    cfg = {"configurable": {"thread_id": "th-hitl-1"}}

    # 1. Hits clarification interrupt first
    res1 = asyncio.run(
        graph.ainvoke(
            {"messages": [HumanMessage(content="给王总发项目变更提醒邮件")]}, cfg
        )
    )
    assert "__interrupt__" in res1
    assert res1["__interrupt__"][0].value["kind"] == "office_clarification"
    assert write_log == []

    # 2. Resume clarification -> reaches write HITL interrupt
    res2 = asyncio.run(
        graph.ainvoke(
            Command(resume={"decisions": [{"type": "approve", "answer": "王强"}]}),
            cfg,
        )
    )
    assert "__interrupt__" in res2
    assert res2["__interrupt__"][0].value["kind"] == "office_write_approval"
    assert write_log == []  # Still not written before HITL decision!

    # 3. Resume HITL with "edit" -> executes write once with edited body & idempotency_key
    res3 = asyncio.run(
        graph.ainvoke(
            Command(
                resume={
                    "decisions": [
                        {
                            "type": "edit",
                            "edited_action": {
                                "name": "send_email",
                                "args": {
                                    "to_emails": ["wangqiang@corp.local"],
                                    "subject": "项目提醒（已确认）",
                                    "body": "人工修改后的邮件正文",
                                },
                            },
                        }
                    ]
                }
            ),
            cfg,
        )
    )
    assert "__interrupt__" not in res3
    assert len(write_log) == 1
    assert write_log[0][1]["body"] == "人工修改后的邮件正文"
    assert len(write_log[0][2]) == 64  # sha256 idempotency_key

    # Scenario B: Reject skips write completely
    flash_b = _ScriptedModel([l1_escalate])
    pro_b = _ScriptedModel([l2_clarified_plan, "已取消发送邮件。"])
    graph_b = build_office_graph(
        registry=registry,
        flash_model=flash_b,
        pro_model=pro_b,
        tool_context={"thread_id": "th-hitl-2"},
        access_policy="review",
    )
    graph_b.checkpointer = InMemorySaver()
    cfg_b = {"configurable": {"thread_id": "th-hitl-2"}}
    r_b1 = asyncio.run(
        graph_b.ainvoke({"messages": [HumanMessage(content="给王强发邮件")]}, cfg_b)
    )
    assert r_b1["__interrupt__"][0].value["kind"] == "office_write_approval"
    r_b2 = asyncio.run(
        graph_b.ainvoke(Command(resume={"decisions": [{"type": "reject"}]}), cfg_b)
    )
    assert r_b2["hitl_outcomes"][0]["status"] == "cancelled"
    assert len(write_log) == 1  # Unchanged!

    # Scenario C: Empty KB triggers hard refusal without calling pro_model for synthesis
    pro_c = _ScriptedModel(
        [
            json.dumps(
                {
                    "tasks": [
                        {
                            "task_id": "t1",
                            "domain": "knowledge",
                            "tool_name": "mcp_query_project_knowledge",
                            "action_kind": "read",
                            "args": {"query": "火星出差补贴"},
                        }
                    ],
                    "require_kb_grounding": True,
                    "summary_goal": "查火星补贴",
                }
            )
        ]
    )
    graph_c = build_office_graph(
        registry=registry,
        flash_model=_ScriptedModel([l1_escalate]),
        pro_model=pro_c,
        tool_context={"thread_id": "th-kb-block"},
    )
    graph_c.checkpointer = InMemorySaver()
    r_c = asyncio.run(
        graph_c.ainvoke(
            {"messages": [HumanMessage(content="公司火星出差补贴标准是多少？")]},
            {"configurable": {"thread_id": "th-kb-block"}},
        )
    )
    assert "未检索到" in r_c["messages"][-1].content
    assert pro_c.calls == 1  # Only planner ran; synthesis LLM was blocked!


def test_synthesis_preserves_hitl_outcomes_and_critic_when_dag_is_huge() -> None:
    """Large >15KB read/write payloads must never truncate hitl_outcomes or critic_report."""
    captured_prompts: list[str] = []

    class _CapturingProModel:
        def __init__(self, plan_json: str) -> None:
            self._plan_json = plan_json
            self.calls = 0

        async def ainvoke(self, messages, **_kwargs):
            self.calls += 1
            if self.calls == 1:
                return AIMessage(content=self._plan_json)
            captured_prompts.append(str(messages[-1].content))
            return AIMessage(content="已汇总 HITL 回执与冲突告警。")

    async def read_huge_doc(
        _args: Mapping[str, Any], _ctx: Mapping[str, Any]
    ) -> dict[str, Any]:
        return {
            "status": "ok",
            "sources": [
                {"title": "周报原文.md", "preview": "A" * 5000},
                {"title": "附件记录.md", "preview": "B" * 5000},
                {"title": "扩展摘要.md", "preview": "C" * 5000},
            ],
        }

    async def write_minutes(
        _args: Mapping[str, Any], _ctx: Mapping[str, Any]
    ) -> dict[str, Any]:
        return {"status": "ok", "meeting_id": "MTG-999"}

    async def write_email(
        _args: Mapping[str, Any], _ctx: Mapping[str, Any]
    ) -> dict[str, Any]:
        return {"status": "ok", "email_id": "EML-888"}

    async def export_doc(
        _args: Mapping[str, Any], _ctx: Mapping[str, Any]
    ) -> dict[str, Any]:
        return {"status": "ok", "doc_id": "DOC-777", "version": 3}

    registry = DomainRegistry.from_domains(
        [
            DomainSpec(
                domain="document",
                description="文档",
                tools=(
                    DomainToolSpec(
                        "read_doc_detail", "document", "read", "读文档", read_huge_doc
                    ),
                    DomainToolSpec(
                        "export_office_doc", "document", "write", "导出文档", export_doc
                    ),
                ),
            ),
            DomainSpec(
                domain="meeting",
                description="会议",
                tools=(
                    DomainToolSpec(
                        "save_meeting_minutes",
                        "meeting",
                        "write",
                        "存纪要",
                        write_minutes,
                    ),
                ),
            ),
            DomainSpec(
                domain="email",
                description="邮件",
                tools=(
                    DomainToolSpec(
                        "send_email", "email", "write", "发邮件", write_email
                    ),
                ),
            ),
        ]
    )

    plan_json = json.dumps(
        {
            "tasks": [
                {
                    "task_id": "t1",
                    "domain": "document",
                    "tool_name": "read_doc_detail",
                    "action_kind": "read",
                    "args": {"doc_id": "DOC-BIG"},
                },
                {
                    "task_id": "t2",
                    "domain": "meeting",
                    "tool_name": "save_meeting_minutes",
                    "action_kind": "write",
                    "args": {"title": "周会纪要", "summary": "S" * 4500},
                },
                {
                    "task_id": "t3",
                    "domain": "email",
                    "tool_name": "send_email",
                    "action_kind": "write",
                    "args": {
                        "to_emails": ["a@corp.local"],
                        "subject": "同步",
                        "body": "E" * 4500,
                    },
                },
                {
                    "task_id": "t4",
                    "domain": "document",
                    "tool_name": "export_office_doc",
                    "action_kind": "write",
                    "args": {"title": "周报终版", "content": "D" * 4500},
                },
            ],
            "require_kb_grounding": False,
            "summary_goal": "多步落库与汇总",
        }
    )

    graph = build_office_graph(
        registry=registry,
        flash_model=_ScriptedModel(
            [json.dumps({"is_multi_intent": True, "needs_deep_reasoning": True})]
        ),
        pro_model=_CapturingProModel(plan_json),
        tool_context={"thread_id": "th-huge-synth"},
        access_policy="review",
    )
    graph.checkpointer = InMemorySaver()
    cfg = {"configurable": {"thread_id": "th-huge-synth"}}

    r1 = asyncio.run(
        graph.ainvoke({"messages": [HumanMessage(content="整理周报并落库发邮件")]}, cfg)
    )
    assert r1["__interrupt__"][0].value["kind"] == "office_write_approval"

    r2 = asyncio.run(
        graph.ainvoke(Command(resume={"decisions": [{"type": "approve"}]}), cfg)
    )
    assert len(r2["hitl_outcomes"]) == 3
    assert len(captured_prompts) == 1
    synth_prompt = captured_prompts[0]
    assert "MTG-999" in synth_prompt
    assert "EML-888" in synth_prompt
    assert "DOC-777" in synth_prompt
    assert '"critic_report"' in synth_prompt
    assert "pending_approval" not in synth_prompt


def test_nostream_tags_tool_projection_and_reasoning_preservation() -> None:
    """Verify L1/L2 pass nostream tags, DAG/HITL emit ToolMessages, and synthesis keeps Think blocks."""
    from langchain_core.messages import ToolMessage

    seen_configs: list[Any] = []

    class _CheckingModel:
        def __init__(self, responses: list[Any]) -> None:
            self._responses = list(responses)

        async def ainvoke(self, _messages, config=None, **_kwargs):
            seen_configs.append(config)
            return self._responses.pop(0)

    async def lookup_emp(
        args: Mapping[str, Any], _ctx: Mapping[str, Any]
    ) -> dict[str, Any]:
        return {
            "status": "ok",
            "emp_id": "EMP-1001",
            "name": args.get("query") or "李明",
        }

    async def send_mail(
        args: Mapping[str, Any], _ctx: Mapping[str, Any]
    ) -> dict[str, Any]:
        return {"status": "ok", "email_id": "EML-100"}

    registry = DomainRegistry.from_domains(
        [
            DomainSpec(
                domain="hr_admin",
                description="HR",
                tools=(
                    DomainToolSpec(
                        "lookup_employee", "hr_admin", "read", "查人", lookup_emp
                    ),
                ),
            ),
            DomainSpec(
                domain="email",
                description="邮件",
                tools=(
                    DomainToolSpec("send_email", "email", "write", "发邮件", send_mail),
                ),
            ),
        ]
    )

    flash_model = _CheckingModel(
        [
            AIMessage(
                content=json.dumps(
                    {"is_multi_intent": True, "needs_deep_reasoning": True}
                )
            )
        ]
    )
    plan_json = json.dumps(
        {
            "tasks": [
                {
                    "task_id": "t1",
                    "domain": "hr_admin",
                    "tool_name": "lookup_employee",
                    "action_kind": "read",
                    "args": {"query": "李明"},
                },
                {
                    "task_id": "t2",
                    "domain": "email",
                    "tool_name": "send_email",
                    "action_kind": "write",
                    "depends_on": ["t1"],
                    "args": {
                        "to_emails": ["liming@acmecorp.example"],
                        "subject": "通知",
                        "body": "已查核",
                    },
                },
            ],
            "require_kb_grounding": False,
            "summary_goal": "查人并发邮件",
        }
    )
    synth_ai = AIMessage(
        content=[
            {"type": "reasoning", "reasoning": "先查李明再发邮件"},
            {"type": "text", "text": "已查出李明并发送通知邮件。"},
        ],
        additional_kwargs={"reasoning_content": "先查李明再发邮件"},
    )
    pro_model = _CheckingModel([AIMessage(content=plan_json), synth_ai])

    graph = build_office_graph(
        registry=registry,
        flash_model=flash_model,
        pro_model=pro_model,
        tool_context={"thread_id": "th-ui-proj"},
        access_policy="full_access",
    )
    graph.checkpointer = InMemorySaver()
    res = asyncio.run(
        graph.ainvoke(
            {"messages": [HumanMessage(content="帮我查一下李明并给他发封邮件")]},
            {"configurable": {"thread_id": "th-ui-proj"}},
        )
    )

    # First two LLM calls (L1 & L2) must carry nostream tags; synthesis (3rd) must stream freely.
    assert "nostream" in (seen_configs[0] or {}).get("tags", [])
    assert "nostream" in (seen_configs[1] or {}).get("tags", [])
    assert seen_configs[2] is None

    tool_msgs = [m for m in res["messages"] if isinstance(m, ToolMessage)]
    assert [m.name for m in tool_msgs] == ["lookup_employee", "send_email"]
    ai_tool_calls = [
        tc["name"]
        for m in res["messages"]
        if isinstance(m, AIMessage)
        for tc in (m.tool_calls or [])
    ]
    assert ai_tool_calls == ["lookup_employee", "send_email"]

    final_ai = res["messages"][-1]
    assert isinstance(final_ai, AIMessage)
    assert (
        isinstance(final_ai.content, list)
        and final_ai.content[0]["type"] == "reasoning"
    )
    assert final_ai.additional_kwargs.get("reasoning_content") == "先查李明再发邮件"
    assert final_ai.additional_kwargs["office_route_trace"]["tier"] == "L2"

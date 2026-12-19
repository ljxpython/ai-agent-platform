"""Tests for topological concurrent DAG executor and 3-layer Critic audit."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Mapping
from typing import Any

from runtime_service.middlewares.tool_cache import InMemoryToolCacheStore
from runtime_service.services.enterprise_office.critic import audit_dag_results
from runtime_service.services.enterprise_office.dag_executor import (
    DagExecutionOutput,
    execute_dag,
)
from runtime_service.services.enterprise_office.domain_registry import (
    DomainRegistry,
    DomainSpec,
    DomainToolSpec,
)
from runtime_service.services.enterprise_office.schemas import ExecutionPlan, TaskNode


def test_dag_executes_independent_reads_concurrently_caches_and_stages_writes() -> None:
    calls: dict[str, int] = {"meeting": 0, "project": 0, "kb": 0, "write": 0}
    captured_kb_args: list[dict[str, Any]] = []

    async def slow_meeting(
        _args: Mapping[str, Any], _ctx: Mapping[str, Any]
    ) -> dict[str, Any]:
        calls["meeting"] += 1
        await asyncio.sleep(0.08)
        return {"status": "ok", "summary": "口头说支付网关已联调完"}

    async def slow_project(
        _args: Mapping[str, Any], _ctx: Mapping[str, Any]
    ) -> dict[str, Any]:
        calls["project"] += 1
        await asyncio.sleep(0.08)
        return {
            "status": "ok",
            "tasks": [{"task_id": "TASK-PAY-03", "status": "blocked", "delay_days": 3}],
            "owner_email": "owner@company.local",
        }

    async def kb_query(
        args: Mapping[str, Any], _ctx: Mapping[str, Any]
    ) -> dict[str, Any]:
        calls["kb"] += 1
        captured_kb_args.append(dict(args))
        return {
            "status": "ok",
            "sources": [{"title": "[1] 项目规范.md", "preview": "超期>=3天须变更审批"}],
        }

    async def write_email(
        _args: Mapping[str, Any], _ctx: Mapping[str, Any]
    ) -> dict[str, Any]:
        calls["write"] += 1
        return {"status": "sent"}

    registry = DomainRegistry.from_domains(
        [
            DomainSpec(
                domain="meeting",
                description="会议",
                tools=(
                    DomainToolSpec(
                        "search_meetings", "meeting", "read", "查纪要", slow_meeting
                    ),
                ),
            ),
            DomainSpec(
                domain="project",
                description="项目",
                tools=(
                    DomainToolSpec(
                        "query_project_tasks", "project", "read", "查任务", slow_project
                    ),
                ),
            ),
            DomainSpec(
                domain="knowledge",
                description="知识",
                tools=(
                    DomainToolSpec(
                        "mcp_query_project_knowledge",
                        "knowledge",
                        "read",
                        "查制度",
                        kb_query,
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
                        write_email,
                        required_args=("to_emails", "subject", "body"),
                    ),
                ),
            ),
        ]
    )

    plan = ExecutionPlan(
        tasks=[
            TaskNode(
                task_id="t1",
                domain="meeting",
                tool_name="search_meetings",
                action_kind="read",
            ),
            TaskNode(
                task_id="t2",
                domain="project",
                tool_name="query_project_tasks",
                action_kind="read",
            ),
            TaskNode(
                task_id="t3",
                domain="knowledge",
                tool_name="mcp_query_project_knowledge",
                action_kind="read",
                args={"history_messages": [{"role": "user", "content": "pollute"}]},
                semantic_query="关键任务超期审批规范",
            ),
            TaskNode(
                task_id="t4",
                domain="email",
                tool_name="send_email",
                action_kind="write",
                args={
                    "to_emails": ["{{t2.owner_email}}"],
                    "subject": "项目滞后提醒",
                    "body": "请核查 {{t2.tasks.0.task_id}}",
                },
                depends_on=["t1", "t2", "t3"],
            ),
        ],
        require_kb_grounding=True,
    )

    cache = InMemoryToolCacheStore()
    ctx = {
        "tenant_id": "__default",
        "project_id": "p1",
        "thread_id": "th-1",
        "run_id": "r-1",
    }

    t0 = time.monotonic()
    out1 = asyncio.run(execute_dag(plan, registry, context=ctx, cache_store=cache))
    elapsed = time.monotonic() - t0

    # Concurrent reads take ~0.08s rather than >= 0.16s
    assert elapsed < 0.15
    assert out1.waves[0] == ["t1", "t2", "t3"]
    assert out1.waves[1] == ["t4"]
    assert calls["write"] == 0  # Write is staged, never executed during DAG phase
    assert len(out1.pending_writes) == 1
    assert out1.pending_writes[0].args["to_emails"] == ["owner@company.local"]
    assert "TASK-PAY-03" in out1.pending_writes[0].args["body"]
    assert "history_messages" not in captured_kb_args[0]
    assert captured_kb_args[0]["mode"] == "mix"

    # Re-running with same cache store hits read cache (zero extra tool executions)
    out2 = asyncio.run(execute_dag(plan, registry, context=ctx, cache_store=cache))
    assert calls["meeting"] == 1 and calls["project"] == 1 and calls["kb"] == 1
    assert out2.results["t1"]["_cache_hit"] is True


def test_critic_blocks_empty_kb_triggers_disambiguation_and_flags_conflict() -> None:
    async def noop(_a, _c):
        return {"status": "ok"}

    registry = DomainRegistry.from_domains(
        [
            DomainSpec(
                domain="knowledge",
                description="知识",
                tools=(
                    DomainToolSpec(
                        "mcp_query_project_knowledge",
                        "knowledge",
                        "read",
                        "查制度",
                        noop,
                    ),
                ),
            ),
            DomainSpec(
                domain="hr_admin",
                description="HR",
                tools=(
                    DomainToolSpec(
                        "lookup_employee", "hr_admin", "read", "查员工", noop
                    ),
                ),
            ),
            DomainSpec(
                domain="meeting",
                description="会议",
                tools=(
                    DomainToolSpec(
                        "search_meetings", "meeting", "read", "查会议", noop
                    ),
                ),
            ),
            DomainSpec(
                domain="project",
                description="项目",
                tools=(
                    DomainToolSpec(
                        "query_project_tasks", "project", "read", "查任务", noop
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
                        noop,
                        required_args=("to_emails", "subject", "body"),
                    ),
                ),
            ),
        ]
    )

    # 1. Empty KB -> kb_blocked
    kb_plan = ExecutionPlan(
        tasks=[
            TaskNode(
                task_id="t1",
                domain="knowledge",
                tool_name="mcp_query_project_knowledge",
                action_kind="read",
            )
        ],
        require_kb_grounding=True,
    )
    report_empty = asyncio.run(
        audit_dag_results(
            kb_plan,
            DagExecutionOutput(
                results={
                    "t1": {"domain": "knowledge", "status": "no_hit", "sources": []}
                },
                pending_writes=[],
                waves=[["t1"]],
            ),
            registry,
        )
    )
    assert report_empty.status == "kb_blocked" and report_empty.kb_grounded is False

    # 2. Ambiguous employee -> needs_clarification (Low-Confidence A)
    hr_plan = ExecutionPlan(
        tasks=[
            TaskNode(
                task_id="t1",
                domain="hr_admin",
                tool_name="lookup_employee",
                action_kind="read",
            )
        ],
        require_kb_grounding=False,
    )
    report_ambig = asyncio.run(
        audit_dag_results(
            hr_plan,
            DagExecutionOutput(
                results={
                    "t1": {
                        "domain": "hr_admin",
                        "status": "ambiguous",
                        "query": "王总",
                        "candidates": [
                            {
                                "emp_id": "EMP-01",
                                "name": "王强",
                                "role_title": "技术总监",
                            },
                            {
                                "emp_id": "EMP-02",
                                "name": "王敏",
                                "role_title": "财务经理",
                            },
                        ],
                    }
                },
                pending_writes=[],
                waves=[["t1"]],
            ),
            registry,
        )
    )
    assert report_ambig.status == "needs_clarification"
    assert report_ambig.clarification is not None
    assert report_ambig.clarification.options == [
        "王强（技术总监）",
        "王敏（财务经理）",
    ]

    # 3. Cross-domain contradiction (meeting vs project) -> conflict_detected
    conflict_plan = ExecutionPlan(
        tasks=[
            TaskNode(
                task_id="t1",
                domain="meeting",
                tool_name="search_meetings",
                action_kind="read",
            ),
            TaskNode(
                task_id="t2",
                domain="project",
                tool_name="query_project_tasks",
                action_kind="read",
            ),
        ],
        require_kb_grounding=False,
    )
    report_conflict = asyncio.run(
        audit_dag_results(
            conflict_plan,
            DagExecutionOutput(
                results={
                    "t1": {
                        "domain": "meeting",
                        "status": "ok",
                        "summary": "支付网关已联调完",
                    },
                    "t2": {
                        "domain": "project",
                        "status": "ok",
                        "tasks": [
                            {
                                "task_id": "TASK-PAY-03",
                                "status": "blocked",
                                "delay_days": 3,
                            }
                        ],
                    },
                },
                pending_writes=[],
                waves=[["t1", "t2"]],
            ),
            registry,
        )
    )
    assert report_conflict.status == "conflict_detected"
    assert len(report_conflict.conflicts) == 1
    assert "TASK-PAY-03" in report_conflict.conflicts[0].description


def test_dag_executor_kb_code_stripped_retry_and_whole_task_placeholder() -> None:
    calls: list[str] = []

    async def kb_fn(args, _ctx):
        q = str(args.get("query") or "")
        calls.append(q)
        if "PRJ-Q4-PAY" in q:
            return {"status": "no_hit", "sources": []}
        if "超期变更审批" in q:
            return {
                "status": "ok",
                "sources": [
                    {"title": "[1] 02_规范.md", "preview": "阻塞>=3天需变更审批"}
                ],
            }
        return {"status": "no_hit", "sources": []}

    async def mail_fn(args, _ctx):
        return {"status": "ok"}

    registry = DomainRegistry.from_domains(
        [
            DomainSpec(
                domain="knowledge",
                description="KB",
                tools=(
                    DomainToolSpec(
                        "mcp_query_project_knowledge",
                        "knowledge",
                        "read",
                        "查制度",
                        kb_fn,
                        required_args=("query",),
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
                        mail_fn,
                        required_args=("to_emails", "subject", "body"),
                    ),
                ),
            ),
        ]
    )

    plan = ExecutionPlan(
        tasks=[
            TaskNode(
                task_id="t1",
                domain="knowledge",
                tool_name="mcp_query_project_knowledge",
                action_kind="read",
                args={"query": "PRJ-Q4-PAY 任务超期是否提变更审批"},
                keywords=["PRJ-Q4-PAY", "超期变更审批"],
            ),
            TaskNode(
                task_id="t2",
                domain="email",
                tool_name="send_email",
                action_kind="write",
                depends_on=["t1"],
                args={
                    "to_emails": ["zhangwei@acmecorp.example"],
                    "subject": "提醒",
                    "body": "制度依据：{{t1}}",
                },
            ),
        ],
        require_kb_grounding=True,
    )
    out = asyncio.run(execute_dag(plan, registry))
    assert len(calls) == 2
    assert calls[1] == "超期变更审批"
    assert out.results["t1"]["status"] == "ok"
    assert "{{t1}}" not in out.pending_writes[0].args["body"]
    assert "阻塞>=3天需变更审批" in out.pending_writes[0].args["body"]
    assert '{"status"' not in out.pending_writes[0].args["body"]
    assert "《[1] 02_规范.md》" in out.pending_writes[0].args["body"]


def test_placeholder_summarization_avoids_raw_json_for_multi_domain_writes() -> None:
    """Upstream {{t1}} / {{t2.tasks}} placeholders should expand into clean prose, never raw JSON."""
    from runtime_service.services.enterprise_office.dag_executor import (
        resolve_arg_placeholders,
    )

    upstream = {
        "t1": {
            "status": "ok",
            "domain": "project",
            "project": {
                "project_id": "PRJ-Q4-PAY",
                "name": "Q4 支付网关重构",
                "status": "delayed",
            },
            "tasks": [
                {"task_id": "TASK-PAY-03", "status": "blocked", "delay_days": 3},
            ],
        },
        "t2": {
            "status": "ok",
            "sources": [
                {
                    "title": "02_研发项目分级与变更管理规范.md",
                    "preview": "延误>=3天须提变更审批",
                }
            ],
        },
    }
    resolved = resolve_arg_placeholders(
        {
            "summary": "项目进度：{{t1}}\n任务列表：{{t1.tasks}}\n制度要求：{{t2}}",
        },
        upstream,
    )
    summary_text = resolved["summary"]
    for forbidden in ('{"', "{'", '"status":', '"sources":'):
        assert forbidden not in summary_text
    assert "PRJ-Q4-PAY" in summary_text
    assert "TASK-PAY-03" in summary_text
    assert "《02_研发项目分级与变更管理规范.md》" in summary_text


def test_critic_skips_llm_when_other_domains_return_empty_hits() -> None:
    from runtime_service.services.enterprise_office.domains import (
        build_office_domain_registry,
    )

    registry = build_office_domain_registry()
    plan = ExecutionPlan(
        tasks=[
            TaskNode(
                task_id="t1",
                domain="meeting",
                tool_name="search_meetings",
                action_kind="read",
            ),
            TaskNode(
                task_id="t2",
                domain="email",
                tool_name="search_emails",
                action_kind="read",
            ),
            TaskNode(
                task_id="t3",
                domain="document",
                tool_name="read_office_doc",
                action_kind="read",
            ),
        ],
        require_kb_grounding=False,
    )

    class _NeverCalledModel:
        def __init__(self) -> None:
            self.calls = 0

        async def ainvoke(self, *_a, **_kw):
            self.calls += 1
            raise AssertionError(
                "Critic LLM should not run when <2 domains return rows"
            )

    never_called = _NeverCalledModel()
    report = asyncio.run(
        audit_dag_results(
            plan,
            DagExecutionOutput(
                results={
                    "t1": {
                        "domain": "meeting",
                        "status": "ok",
                        "count": 0,
                        "meetings": [],
                    },
                    "t2": {"domain": "email", "status": "ok", "count": 0, "emails": []},
                    "t3": {
                        "domain": "document",
                        "status": "ok",
                        "count": 1,
                        "documents": [{"doc_id": "DOC-1", "title": "周报"}],
                    },
                },
                pending_writes=[],
                waves=[["t1", "t2", "t3"]],
            ),
            registry,
            control_model=never_called,
        )
    )
    assert report.status == "ok"
    assert never_called.calls == 0

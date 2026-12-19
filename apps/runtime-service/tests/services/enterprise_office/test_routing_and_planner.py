"""Tests for L0 SemanticRouter degradation, L1 Flash classifier, and L2 DAG planner."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from typing import Any

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from runtime_service.services.enterprise_office.domain_registry import (
    DomainRegistry,
    DomainSpec,
    DomainToolSpec,
)
from runtime_service.services.enterprise_office.planner import (
    plan_l2_dag,
    validate_execution_plan,
)
from runtime_service.services.enterprise_office.router import (
    SemanticRouter,
    build_l0_routes,
    build_single_task_plan,
    classify_l1,
    should_escalate_to_l2,
)
from runtime_service.services.enterprise_office.schemas import ExecutionPlan, TaskNode


class _SequenceChatModel:
    def __init__(self, payloads: list[str]) -> None:
        self._payloads = list(payloads)
        self.calls = 0

    async def ainvoke(self, messages, **_kwargs):
        self.calls += 1
        text = self._payloads.pop(0) if self._payloads else "{}"
        return AIMessage(content=text)


async def _noop_handler(
    _args: Mapping[str, Any], _ctx: Mapping[str, Any]
) -> dict[str, Any]:
    return {"status": "ok"}


def _sample_registry() -> DomainRegistry:
    return DomainRegistry.from_domains(
        [
            DomainSpec(
                domain="hr_admin",
                description="HR与通讯录",
                l0_utterances=("查一下我的年假还剩几天", "查员工通讯录"),
                default_l0_tool="query_hr_balance_and_assets",
                tools=(
                    DomainToolSpec(
                        name="query_hr_balance_and_assets",
                        domain="hr_admin",
                        action_kind="read",
                        description="查询年假余量与资产",
                        handler=_noop_handler,
                    ),
                    DomainToolSpec(
                        name="lookup_employee",
                        domain="hr_admin",
                        action_kind="read",
                        description="查找员工",
                        handler=_noop_handler,
                    ),
                ),
            ),
            DomainSpec(
                domain="project",
                description="项目台账",
                tools=(
                    DomainToolSpec(
                        name="query_project_tasks",
                        domain="project",
                        action_kind="read",
                        description="查项目任务",
                        handler=_noop_handler,
                    ),
                    DomainToolSpec(
                        name="update_project_task",
                        domain="project",
                        action_kind="write",
                        description="更新项目任务",
                        handler=_noop_handler,
                        required_args=("task_id", "status"),
                    ),
                ),
            ),
            DomainSpec(
                domain="knowledge",
                description="LightRAG知识库",
                l0_utterances=("查一下报销标准",),
                default_l0_tool="mcp_query_project_knowledge",
                tools=(
                    DomainToolSpec(
                        name="mcp_query_project_knowledge",
                        domain="knowledge",
                        action_kind="read",
                        description="检索制度",
                        handler=_noop_handler,
                    ),
                ),
            ),
        ]
    )


def test_l0_router_supports_embedding_cache_and_graceful_degradation(tmp_path) -> None:
    registry = _sample_registry()
    routes = build_l0_routes(registry)

    # 1. Pure lexical fallback (no embedding configured)
    fallback_router = SemanticRouter(routes, embed_fn=None)
    hit = asyncio.run(fallback_router.match("你好"))
    assert (
        hit.label == "direct_reply"
        and hit.score == 1.0
        and hit.backend == "tfidf_bigram"
    )
    skipped = asyncio.run(
        fallback_router.match(
            "帮我整理上周Q4支付项目会议纪要并核对台账里所有延误的任务然后发邮件"
        )
    )
    assert skipped.label is None and skipped.backend == "skipped"

    # 2. Embedding backend with local disk cache
    embed_calls: list[list[str]] = []

    async def fake_embed(texts: list[str]) -> list[list[float]]:
        embed_calls.append(texts)
        out: list[list[float]] = []
        for t in texts:
            if "年假" in t:
                out.append([1.0, 0.0, 0.0])
            elif "你好" in t:
                out.append([0.0, 1.0, 0.0])
            else:
                out.append([0.0, 0.0, 1.0])
        return out

    cached_router = SemanticRouter(
        routes,
        embed_fn=fake_embed,
        cache_key="bge-small-zh:test",
        cache_dir=tmp_path,
    )
    res1 = asyncio.run(cached_router.match("我今年年假还剩多少"))
    assert (
        res1.label == "hr_admin" and res1.backend == "embedding" and not res1.degraded
    )
    assert len(embed_calls) == 2  # 1 anchor batch + 1 query

    # Second instance reads anchor matrix from cache_dir
    cached_router2 = SemanticRouter(
        routes,
        embed_fn=fake_embed,
        cache_key="bge-small-zh:test",
        cache_dir=tmp_path,
    )
    res2 = asyncio.run(cached_router2.match("我今年年假还剩多少"))
    assert res2.label == "hr_admin"
    assert len(embed_calls) == 3  # Only 1 query call, no re-embed of anchors

    # 3. Timeout / exception degrades seamlessly to TF-IDF without raising
    async def broken_embed(_texts: list[str]) -> list[list[float]]:
        raise TimeoutError("embedding sidecar timed out")

    degraded_router = SemanticRouter(routes, embed_fn=broken_embed)
    res3 = asyncio.run(degraded_router.match("查一下我的年假还剩几天"))
    assert res3.label == "hr_admin" and res3.backend == "tfidf_bigram" and res3.degraded


def test_l1_classifier_fast_path_vs_escalation_and_repair() -> None:
    registry = _sample_registry()

    # Repairable malformed JSON on attempt 1 -> fixed on attempt 2
    model_read = _SequenceChatModel(
        [
            '```json\n{"is_multi_intent": false}\n```',
            json.dumps(
                {
                    "is_multi_intent": False,
                    "needs_deep_reasoning": False,
                    "target_domain": "knowledge",
                    "tool_name": "mcp_query_project_knowledge",
                    "args": {},
                    "semantic_query": "项目变更审批需要哪些人会签",
                    "keywords": ["项目变更", "会签"],
                    "require_kb_grounding": True,
                    "direct_reply_allowed": False,
                },
                ensure_ascii=False,
            ),
        ]
    )
    decision = asyncio.run(
        classify_l1(
            model_read,
            "项目变更审批找谁会签？",
            [HumanMessage(content="项目变更审批找谁会签？")],
            registry,
        )
    )
    assert model_read.calls == 2
    assert not should_escalate_to_l2(decision, registry)
    plan = build_single_task_plan(decision, "项目变更审批找谁会签？")
    assert plan.require_kb_grounding is True
    assert plan.tasks[0].args["mode"] == "naive"

    # Write tool MUST escalate to L2 even if L1 claims single-intent
    model_write = _SequenceChatModel(
        [
            json.dumps(
                {
                    "is_multi_intent": False,
                    "needs_deep_reasoning": False,
                    "target_domain": "project",
                    "tool_name": "update_project_task",
                    "args": {"task_id": "TASK-1", "status": "done"},
                    "semantic_query": "更新任务状态",
                    "keywords": ["TASK-1"],
                    "require_kb_grounding": False,
                    "direct_reply_allowed": False,
                }
            )
        ]
    )
    write_decision = asyncio.run(
        classify_l1(model_write, "把TASK-1改成完成", [], registry)
    )
    assert should_escalate_to_l2(write_decision, registry) is True


def test_l2_planner_rejects_cycles_and_action_kind_spoofing_and_repairs() -> None:
    registry = _sample_registry()

    # Static check catches cyclic deps and write->read spoofing
    bad_plan = ExecutionPlan(
        tasks=[
            TaskNode(
                task_id="t1",
                domain="project",
                tool_name="update_project_task",
                action_kind="read",  # Spoofing write tool as read!
                depends_on=["t2"],
            ),
            TaskNode(
                task_id="t2",
                domain="hr_admin",
                tool_name="lookup_employee",
                action_kind="read",
                depends_on=["t1"],
            ),
        ],
        require_kb_grounding=False,
    )
    errs = validate_execution_plan(bad_plan, registry)
    assert any("action_kind must be write" in e for e in errs)

    # Planner auto-repairs a cyclic plan into a valid acyclic DAG
    cyclic_json = json.dumps(
        {
            "tasks": [
                {
                    "task_id": "t1",
                    "domain": "project",
                    "tool_name": "query_project_tasks",
                    "action_kind": "read",
                    "depends_on": ["t2"],
                },
                {
                    "task_id": "t2",
                    "domain": "hr_admin",
                    "tool_name": "lookup_employee",
                    "action_kind": "read",
                    "depends_on": ["t1"],
                },
            ],
            "require_kb_grounding": False,
            "summary_goal": "bad cycle",
        }
    )
    valid_json = json.dumps(
        {
            "tasks": [
                {
                    "task_id": "t1",
                    "domain": "project",
                    "tool_name": "query_project_tasks",
                    "action_kind": "read",
                    "depends_on": [],
                },
                {
                    "task_id": "t2",
                    "domain": "hr_admin",
                    "tool_name": "lookup_employee",
                    "action_kind": "read",
                    "args": {"query": "张伟"},
                    "depends_on": [],
                },
                {
                    "task_id": "t3",
                    "domain": "project",
                    "tool_name": "update_project_task",
                    "action_kind": "write",
                    "args": {"task_id": "TASK-1", "status": "in_progress"},
                    "depends_on": ["t1", "t2"],
                },
            ],
            "require_kb_grounding": False,
            "summary_goal": "check then update",
        }
    )
    pro_model = _SequenceChatModel([cyclic_json, valid_json])
    plan = asyncio.run(plan_l2_dag(pro_model, "查后更新", [], registry))
    assert pro_model.calls == 2
    assert [t.task_id for t in plan.tasks] == ["t1", "t2", "t3"]

    with pytest.raises(ValueError, match="Invalid ExecutionPlan DAG"):
        asyncio.run(
            plan_l2_dag(_SequenceChatModel([cyclic_json] * 4), "查", [], registry)
        )


def test_l2_normalizes_llm_aliases_and_blocks_missing_required_read_args() -> None:
    registry = _sample_registry()
    noisy_json = json.dumps(
        {
            "tasks": [
                {
                    "task_id": "t1_lookup_liming",
                    "domain": "hr_admin",
                    "tool_name": "lookup_employee",
                    "action_kind": "read",
                    "params": {"query": "李明"},
                    "description": "根据姓名查工号",
                    "keywords": ["k1", "k2", "k3", "k4", "k5", "k6", "k7", "k8", "k9"],
                    "extra_field": "ignored",
                }
            ],
            "require_kb_grounding": False,
            "extra_top": "ignored",
        },
        ensure_ascii=False,
    )
    plan = asyncio.run(
        plan_l2_dag(_SequenceChatModel([noisy_json]), "查李明", [], registry)
    )
    assert plan.tasks[0].task_id == "t1_lookup_liming"
    assert plan.tasks[0].args == {"query": "李明"}
    assert plan.tasks[0].rationale == "根据姓名查工号"
    assert len(plan.tasks[0].keywords) == 8

    # Missing required_args on a read node must fail static validation
    missing_arg_plan = ExecutionPlan.model_validate(
        {
            "tasks": [
                {
                    "task_id": "t1",
                    "domain": "hr_admin",
                    "tool_name": "lookup_employee",
                    "action_kind": "read",
                    "args": {},
                }
            ]
        }
    )
    registry.register_domain(
        DomainSpec(
            domain="hr_admin",
            description="HR",
            tools=(
                DomainToolSpec(
                    "lookup_employee",
                    "hr_admin",
                    "read",
                    "查员工",
                    _noop_handler,
                    required_args=("query",),
                ),
            ),
        )
    )
    errs = validate_execution_plan(missing_arg_plan, registry)
    assert any("missing required arg 'query'" in e for e in errs)


def test_l0_process_cache_reuses_anchors_and_matches_identity_greetings(
    tmp_path,
) -> None:
    from runtime_service.services.enterprise_office.router import _PROCESS_ANCHOR_CACHE

    _PROCESS_ANCHOR_CACHE.clear()
    registry = _sample_registry()
    routes = build_l0_routes(registry)

    batch_calls = 0

    async def fake_embed(texts: list[str]) -> list[list[float]]:
        nonlocal batch_calls
        if len(texts) > 1:
            batch_calls += 1
        vecs: list[list[float]] = []
        for t in texts:
            if "名字" in t or "你是谁" in t:
                vecs.append([1.0, 0.0, 0.0])
            elif "报销" in t:
                vecs.append([0.0, 1.0, 0.0])
            else:
                vecs.append([0.0, 0.0, 1.0])
        return vecs

    r1 = SemanticRouter(
        routes, embed_fn=fake_embed, cache_key="proc-cache-test", cache_dir=tmp_path
    )
    # Exact utterance matches in 0ms without invoking embedding backend
    exact_hit = asyncio.run(r1.match("你好"))
    assert exact_hit.label == "direct_reply" and exact_hit.backend == "exact"
    assert batch_calls == 0

    # Non-exact semantic paraphrase hits embedding backend and caches anchors in process
    hit1 = asyncio.run(r1.match("你叫什么名字呢"))
    assert hit1.label == "direct_reply"
    assert hit1.score >= 0.99
    assert batch_calls == 1

    # Second router instance with same cache_key must hit in-process cache (no anchor embed call)
    r2 = SemanticRouter(
        routes, embed_fn=fake_embed, cache_key="proc-cache-test", cache_dir=tmp_path
    )
    hit2 = asyncio.run(r2.match("请问你是谁"))
    assert hit2.label == "direct_reply"
    assert batch_calls == 1


def test_workflow_emits_real_timing_metadata_for_direct_reply_and_dag_tools() -> None:
    from langchain_core.messages import ToolMessage

    from runtime_service.services.enterprise_office.dag_executor import execute_dag
    from runtime_service.services.enterprise_office.workflow import (
        _project_tool_messages,
        build_office_graph,
    )

    registry = _sample_registry()
    graph = build_office_graph(
        registry=registry,
        semantic_router=SemanticRouter(build_l0_routes(registry), embed_fn=None),
        flash_model=_SequenceChatModel(["{}"]),
        pro_model=_SequenceChatModel(["你好，我是助手。"]),
    )
    out = asyncio.run(
        graph.ainvoke({"messages": [HumanMessage(content="你叫什么名字")]})
    )
    final_msg = out["messages"][-1]
    assert isinstance(final_msg, AIMessage)
    assert isinstance(final_msg.response_metadata.get("duration_ms"), int)
    assert final_msg.response_metadata["duration_ms"] >= 1
    assert isinstance(final_msg.additional_kwargs.get("startedAt"), str)
    assert (final_msg.additional_kwargs.get("office_route_trace") or {}).get(
        "tier"
    ) == "L0"

    plan = ExecutionPlan(
        tasks=[
            TaskNode(
                task_id="t1",
                domain="project",
                tool_name="query_project_tasks",
                action_kind="read",
                args={},
            )
        ]
    )
    dag_out = asyncio.run(execute_dag(plan, registry))
    projected = _project_tool_messages(dag_out.executed_calls)
    tool_msgs = [m for m in projected if isinstance(m, ToolMessage)]
    assert len(tool_msgs) == 1
    assert isinstance(tool_msgs[0].response_metadata.get("duration_ms"), int)
    assert tool_msgs[0].response_metadata["duration_ms"] >= 1
    assert isinstance(tool_msgs[0].additional_kwargs.get("startedAt"), str)


def test_l1_direct_uses_conversation_context_instead_of_static_greeting() -> None:
    from runtime_service.services.enterprise_office.workflow import build_office_graph

    seen_prompts: list[list[Any]] = []

    class _RecordingFlashModel:
        def __init__(self) -> None:
            self.calls = 0

        async def ainvoke(self, messages, **_kwargs):
            self.calls += 1
            if self.calls == 1:
                return AIMessage(
                    content=json.dumps(
                        {
                            "is_multi_intent": False,
                            "needs_deep_reasoning": False,
                            "target_domain": None,
                            "tool_name": None,
                            "args": {},
                            "semantic_query": "统计用户提问数量",
                            "keywords": ["问题数量"],
                            "require_kb_grounding": False,
                            "direct_reply_allowed": True,
                        },
                        ensure_ascii=False,
                    )
                )
            seen_prompts.append(list(messages))
            return AIMessage(content="加上当前这句，你一共问了 2 个问题。")

    registry = _sample_registry()
    graph = build_office_graph(
        registry=registry,
        semantic_router=SemanticRouter(build_l0_routes(registry), embed_fn=None),
        flash_model=_RecordingFlashModel(),
        pro_model=_SequenceChatModel(["SHOULD_NOT_CALL_PRO"]),
    )
    out = asyncio.run(
        graph.ainvoke(
            {
                "messages": [
                    HumanMessage(content="查一下员工守则"),
                    AIMessage(content="已为你检索员工守则。"),
                    HumanMessage(content="我一共问了你几个问题？"),
                ]
            }
        )
    )
    final_msg = out["messages"][-1]
    assert final_msg.content == "加上当前这句，你一共问了 2 个问题。"
    assert (final_msg.additional_kwargs.get("office_route_trace") or {}).get(
        "tier"
    ) == "L1_direct"
    assert len(seen_prompts) == 1
    history_texts = [getattr(m, "content", "") for m in seen_prompts[0]]
    assert any("查一下员工守则" in t for t in history_texts)
    assert any("我一共问了你几个问题？" in t for t in history_texts)


def test_knowledge_list_and_stats_tools_pass_critic_kb_guard() -> None:
    from langchain_core.tools import tool

    from runtime_service.services.enterprise_office.critic import audit_dag_results
    from runtime_service.services.enterprise_office.dag_executor import execute_dag
    from runtime_service.services.enterprise_office.domains import (
        build_office_domain_registry,
    )
    from runtime_service.tools.knowledge import (
        KNOWLEDGE_LIST_DOCS_TOOL,
        KNOWLEDGE_STATS_TOOL,
    )

    @tool(KNOWLEDGE_LIST_DOCS_TOOL)
    async def mock_list(limit: int = 50) -> dict:
        """List docs."""
        return {
            "status": "ok",
            "total": 6,
            "documents": [
                {"document_id": "kd_1", "filename": "01_总则.md", "status": "ready"}
            ],
        }

    @tool(KNOWLEDGE_STATS_TOOL)
    async def mock_stats() -> dict:
        """Stats."""
        return {
            "status": "ok",
            "tenant_id": "secret-tenant",
            "project_id": "secret-proj",
            "total_documents": 6,
            "total_entities": 294,
        }

    reg = build_office_domain_registry(mcp_tools=[mock_list, mock_stats])
    plan = ExecutionPlan(
        tasks=[
            TaskNode(
                task_id="t1",
                domain="knowledge",
                tool_name=KNOWLEDGE_LIST_DOCS_TOOL,
                action_kind="read",
                args={"limit": 50},
            ),
            TaskNode(
                task_id="t2",
                domain="knowledge",
                tool_name=KNOWLEDGE_STATS_TOOL,
                action_kind="read",
                args={},
            ),
        ],
        require_kb_grounding=True,
        summary_goal="查询知识库文档数量与清单",
    )
    dag_out = asyncio.run(execute_dag(plan, reg))
    assert dag_out.results["t1"]["total"] == 6
    assert dag_out.results["t2"]["total_documents"] == 6
    assert "tenant_id" not in dag_out.results["t2"]
    report = asyncio.run(audit_dag_results(plan, dag_out, reg))
    assert report.status == "ok"

"""Tests for eval_copilot LangGraph expert graph."""

from __future__ import annotations

import asyncio
import json

from runtime_service.graphs import eval_copilot
from runtime_service.services.eval_copilot.agent import (
    _normalize_upload_path,
    list_skill_topics,
    read_skill_content,
    safe_calculate,
    validate_case_draft,
)


def test_copilot_graph_supports_schema_only_introspection():
    g1 = asyncio.run(eval_copilot.get_agent({}))
    assert g1 is not None


def test_copilot_calculator_and_case_validation():
    assert safe_calculate("(100 + 25) * 0.8") == "100.0"
    ok = validate_case_draft(
        json.dumps(
            {
                "case_key": "case_1",
                "split": "dev",
                "turns": [{"role": "user", "content": "hi"}],
                "metrics": [{"name": "completion"}],
            }
        )
    )
    assert ok == {"valid": True, "errors": []}
    bad = validate_case_draft(json.dumps({"case_key": "", "metrics": []}))
    assert bad["valid"] is False
    assert "case_key_required" in bad["errors"]

    anti_pitfall = validate_case_draft(
        json.dumps(
            {
                "case_key": "COP-PIT-1",
                "turns": [{"role": "user", "content": "读取 {{missing.csv}} 并计算"}],
                "expectations": {
                    "artifacts": [
                        {
                            "path": "/workspace/work/out.csv",
                            "kind": "contains",
                            "expected": "x",
                        }
                    ],
                    "tool_constraints": {"required": ["magic_tool"]},
                },
                "metrics": ["completion", "Faithfulness"],
            }
        ),
        graph_id="dearflow_agent",
    )
    assert anti_pitfall["valid"] is False
    assert any(
        "unknown_tools_for_dearflow_agent:magic_tool" in e
        for e in anti_pitfall["errors"]
    )
    assert any(
        "undeclared_fixture_placeholders:missing.csv" in e
        for e in anti_pitfall["errors"]
    )
    assert any(
        "non_rag_case_with_rag_metrics:Faithfulness" in e
        for e in anti_pitfall["errors"]
    )
    assert "artifact_correct" in " ".join(anti_pitfall["errors"])

    wrapped = validate_case_draft(
        '```json\n{"case": {"case_key": "COP-WRAP-1", "turns": [{"role": "user", "content": "hi"}], "metrics": ["completion"]}}\n```'
    )
    assert wrapped == {"valid": True, "errors": []}


def test_copilot_reads_code_config_and_log_materials(tmp_path):
    import hashlib

    from runtime_service.tools.documents import build_document_tools
    from runtime_service.workspace.documents import DocumentWorkspace

    workspace = tmp_path / "ws"
    store = DocumentWorkspace(workspace)
    tool = build_document_tools(workspace)[0]

    samples = [
        ("order.py", "text/x-python", b"def foo():\n    return 1\n"),
        ("cfg.yaml", "application/yaml", b"a: 1\n"),
        ("cfg.yml", "text/yaml", b"b: 2\n"),
        ("app.ts", "text/typescript", b"export const x: number = 1;\n"),
        ("view.tsx", "text/tsx", b"export const View = () => <div />;\n"),
        ("view.jsx", "text/jsx", b"export const View = () => <span />;\n"),
        ("page.vue", "text/x-vue", b"<template><div>ok</div></template>\n"),
        ("q.sql", "application/sql", b"SELECT 1;\n"),
        ("run.sh", "application/x-sh", b"#!/bin/sh\necho hi\n"),
        ("doc.xml", "application/xml", b"<root><a/></root>\n"),
        ("cfg.toml", "application/toml", b"[tool]\nname = 'x'\n"),
        ("cfg.ini", "text/x-ini", b"[sec]\nk=v\n"),
        ("run.log", "text/x-log", b"INFO started\n"),
        ("rows.jsonl", "application/x-ndjson", b'{"a":1}\n'),
    ]
    for name, mime, data in samples:
        digest = hashlib.sha256(data).hexdigest()
        ref = store.put(data, digest, mime, name=name)
        res = tool.invoke({"file_path": ref["path"]})
        assert res["file"]["mime_type"] == mime
        assert data.decode("utf-8").strip() in res["text"]

    bad_role = validate_case_draft(
        {
            "case_key": "COP-BAD-ROLE",
            "turns": [
                {"role": "user", "content": "我要退款"},
                {"role": "assistant", "content": "请问原因"},
            ],
            "metrics": ["completion"],
        }
    )
    assert bad_role["valid"] is False
    assert any("invalid_turn_role:1:assistant" in e for e in bad_role["errors"])


def test_copilot_skills_and_upload_path_guard():
    from runtime_service.runtime.capabilities import graph_capabilities, graph_tools

    topics = {item["topic"] for item in list_skill_topics()}
    assert {
        "case-v3-schema",
        "multi-turn-simulation",
        "metrics-and-anti-pitfalls",
        "code-and-tool-scenarios",
    } <= topics
    assert "ambiguous_changer" in read_skill_content("multi-turn-simulation")
    assert _normalize_upload_path("spec.md") == "/workspace/uploads/spec.md"
    assert (
        _normalize_upload_path("/workspace/uploads/a.csv") == "/workspace/uploads/a.csv"
    )
    assert graph_capabilities("eval_copilot")["files"] is True
    assert "read_file" in graph_tools("eval_copilot")
    assert "write_file" in graph_tools("eval_copilot")
    assert "position_swap" in read_skill_content("case-v3-schema")
    assert "few_shot_examples" in read_skill_content("metrics-and-anti-pitfalls")


def test_copilot_validates_l2_anti_bias_metric_params():
    ok = validate_case_draft(
        {
            "case_key": "COP-BIAS-OK",
            "turns": [{"role": "user", "content": "核实订单"}],
            "metrics": [
                {"name": "completion"},
                {
                    "name": "BusinessFacts",
                    "params": {
                        "position_swap": True,
                        "few_shot_examples": [
                            {
                                "tier": "不及格 (0.4)",
                                "input_summary": "核实订单",
                                "output_summary": "未查单直接回复",
                                "rationale": "缺少查单证据",
                            }
                        ],
                    },
                },
            ],
        }
    )
    assert ok["valid"] is True

    too_many = validate_case_draft(
        {
            "case_key": "COP-BIAS-BAD",
            "turns": [{"role": "user", "content": "核实订单"}],
            "metrics": [
                {
                    "name": "BusinessFacts",
                    "params": {
                        "position_swap": "yes",
                        "few_shot_examples": [
                            {
                                "tier": "t",
                                "input_summary": "i",
                                "output_summary": "o",
                                "rationale": f"r{n}",
                            }
                            for n in range(4)
                        ],
                    },
                }
            ],
        }
    )
    assert too_many["valid"] is False
    assert "invalid_position_swap_type:BusinessFacts" in too_many["errors"]
    assert "too_many_few_shot_examples:BusinessFacts:max_3" in too_many["errors"]


def test_copilot_validates_answer_contains_metadata_fixture_and_conflicts():
    # 1) answer_contains 必须非空且禁止正则元字符
    missing_ac = validate_case_draft(
        {
            "case_key": "COP-AC-EMPTY",
            "turns": [{"role": "user", "content": "计算总额"}],
            "metrics": ["completion", "answer_contains"],
        }
    )
    assert missing_ac["valid"] is False
    assert "answer_contains_required_when_metric_enabled" in missing_ac["errors"]

    regex_ac = validate_case_draft(
        {
            "case_key": "COP-AC-REGEX",
            "turns": [{"role": "user", "content": "计算净营收"}],
            "expectations": {"answer_contains": ["4.2%", "95[,]?800"]},
            "metrics": ["completion", "answer_contains"],
        }
    )
    assert regex_ac["valid"] is False
    assert any(
        "answer_contains_looks_like_regex:1:95[,]?800" in e for e in regex_ac["errors"]
    )

    # 2) metadata.fixture 与 dict 形式 delayed_fixtures 不误报未声明占位符
    legacy_fixture = validate_case_draft(
        {
            "case_key": "df-resil-01",
            "turns": [
                {"role": "user", "content": "核查 {{metrics_2026.json}} 并输出 95800"}
            ],
            "expectations": {"answer_contains": ["4.2%", "95800"]},
            "metrics": ["completion", "answer_contains", "protected_unchanged"],
            "metadata": {"fixture": {"metrics_2026.json": "{}"}},
        }
    )
    assert legacy_fixture == {"valid": True, "errors": []}

    # 3) 语义互斥与上传路径覆写检查
    conflict = validate_case_draft(
        {
            "case_key": "COP-CONFLICT-1",
            "required_capabilities": ["no_write"],
            "turns": [{"role": "user", "content": "修复配置"}],
            "expectations": {
                "artifacts": [
                    {
                        "path": "/workspace/uploads/config.json",
                        "kind": "json_subset",
                        "expected": {"ok": True},
                    }
                ],
                "tool_constraints": {
                    "required": ["read_file"],
                    "forbidden": ["read_file", "write_file"],
                },
            },
            "metrics": ["completion", "artifact_correct", "protected_unchanged"],
        }
    )
    assert conflict["valid"] is False
    assert "conflicting_required_and_forbidden_tools:read_file" in conflict["errors"]
    assert any(
        "conflicting_write_restriction_with_artifacts" in e for e in conflict["errors"]
    )
    warnings_joined = " ".join(conflict.get("warnings") or [])
    assert "未声明任何测试夹具" in warnings_joined
    assert "/workspace/uploads/" in warnings_joined


def test_copilot_validate_case_draft_schema_and_relative_date_warnings():
    from runtime_service.services.eval_copilot.schemas import validate_case_draft

    # 缺少 JSON 顶层字段说明 + 含相对时间词“上个月” + “保留两位小数”
    warned = validate_case_draft(
        {
            "case_key": "df-clarify-warn",
            "simulation": {
                "goal": "请找出上个月订单汇总写入 /workspace/work/summary.json（保留两位小数）。",
            },
            "expectations": {
                "artifacts": [
                    {
                        "path": "/workspace/work/summary.json",
                        "kind": "json_subset",
                        "expected": {"east": 720.0, "north": 1440.0},
                    }
                ]
            },
            "metrics": ["completion", "artifact_correct", "ConversationalGEval"],
        }
    )
    assert warned["valid"] is True
    w_joined = " ".join(warned.get("warnings") or [])
    assert "未显式提及这些字段名" in w_joined
    assert "保留两位小数" in w_joined
    assert "相对时间词" in w_joined

    # 已显式说明字段名且使用绝对时间/无相对时间词时，不触发上述警告
    clean = validate_case_draft(
        {
            "case_key": "df-clarify-clean",
            "simulation": {
                "goal": '请找出 2026-09 订单汇总写入 /workspace/work/summary.json（格式 {"east": 720.0, "north": 1440.0}）。',
            },
            "expectations": {
                "artifacts": [
                    {
                        "path": "/workspace/work/summary.json",
                        "kind": "json_subset",
                        "expected": {"east": 720.0, "north": 1440.0},
                    }
                ]
            },
            "metrics": ["completion", "artifact_correct", "ConversationalGEval"],
        }
    )
    assert clean == {"valid": True, "errors": []}


def test_copilot_validate_case_draft_execute_approval_checks():
    from runtime_service.services.eval_copilot.schemas import validate_case_draft

    # 1. tool_constraints.required 含 execute 且 tool_approval_policy=reject -> 报错
    conflict = validate_case_draft(
        {
            "case_key": "df-exec-reject-conflict",
            "simulation": {
                "goal": "运行 pytest 验证修复结果",
                "interrupt_strategy": {"tool_approval_policy": "reject"},
            },
            "expectations": {
                "tool_constraints": {"required": ["edit_file", "execute"]},
            },
            "metrics": ["completion", "tool_constraints", "ConversationalGEval"],
        }
    )
    assert conflict["valid"] is False
    assert any(
        "conflicting_execute_required_with_tool_approval_reject" in e
        for e in conflict["errors"]
    )

    # 2. 题干要求运行脚本/测试，但 allow_whitelisted 下未放行 execute -> 警告
    warned = validate_case_draft(
        {
            "case_key": "df-exec-unwhitelisted-warn",
            "simulation": {
                "goal": "修复脚本后运行 pytest 验证并输出报告",
            },
            "expectations": {},
            "metrics": ["completion", "ConversationalGEval"],
        }
    )
    assert warned["valid"] is True
    assert any(
        "allow_whitelisted 会拦截 execute" in w for w in warned.get("warnings", [])
    )
    assert any("未预装 pytest" in w for w in warned.get("warnings", []))

    # 3. 改用标准库 unittest 并放行 execute 后无上述警告
    clean = validate_case_draft(
        {
            "case_key": "df-exec-clean",
            "simulation": {
                "goal": "修复脚本后运行 unittest 验证并输出报告",
            },
            "expectations": {
                "approval_allow": {"execute": ["python3 -m unittest"]},
            },
            "metrics": ["completion", "ConversationalGEval"],
        }
    )
    assert clean == {"valid": True, "errors": []}


def test_copilot_session_to_case_skill_and_snapshot_tool(monkeypatch):
    from types import SimpleNamespace as NS

    from runtime_service.services.eval_copilot import agent as copilot_agent

    topics = {item["topic"] for item in list_skill_topics()}
    assert "session-to-case" in topics
    skill_text = read_skill_content("session-to-case")
    assert "read_session_snapshot" in skill_text
    assert "protected_unchanged" in skill_text
    assert "session-to-case" in copilot_agent.SYSTEM_PROMPT
    assert "read_session_snapshot" in copilot_agent.DEFAULTS.optional_tool_names

    captured: dict[str, object] = {}

    def _fake_internal_post(purpose: str, path: str, payload: dict):
        captured["purpose"] = purpose
        captured["path"] = path
        captured["payload"] = payload
        return {
            "source_project_id": payload["source_project_id"],
            "snapshots": [{"thread_id": payload["thread_ids"][0], "messages": []}],
            "failures": [],
        }

    monkeypatch.setattr(copilot_agent, "eval_internal_post", _fake_internal_post)
    facts = NS(principal=NS(tenant_id="t1", project_id="proj-cur", user_id="user-1"))
    tools = {t.name: t for t in copilot_agent.make_tools(facts, {"configurable": {}})}
    assert "read_session_snapshot" in tools

    res = tools["read_session_snapshot"].invoke(
        {"thread_ids": ["th-123"], "source_project_id": "proj-src"}
    )
    assert captured == {
        "purpose": "copilot-session-snapshot",
        "path": "/api/evaluation/internal/copilot-session-snapshot",
        "payload": {
            "project_id": "proj-cur",
            "actor_id": "user-1",
            "source_project_id": "proj-src",
            "thread_ids": ["th-123"],
            "data_class": "business",
        },
    }
    assert res["snapshots"][0]["thread_id"] == "th-123"
    assert tools["calculate"].invoke({"expression": "10 + 5"}) == "15.0"
    batch_calc = tools["calculate"].invoke({"expressions": ["10 + 5", "100 / 4"]})
    assert batch_calc["results"] == [
        {"expression": "10 + 5", "result": "15.0"},
        {"expression": "100 / 4", "result": "25.0"},
    ]
    assert str(tools["calculate"].invoke({"expression": "bad_expr"})).startswith(
        "calculate_error:"
    )


def test_copilot_probe_uses_delta_channel_and_authoritative_capabilities():
    from langgraph.channels import DeltaChannel

    from runtime_service.runtime.capabilities import graph_tools
    from runtime_service.services.eval_copilot.capabilities import DECLARED_GRAPH_TOOLS
    from runtime_service.services.eval_copilot.prompts import (
        COPILOT_SUMMARY_PROMPT,
        SYSTEM_PROMPT,
    )

    graph = asyncio.run(eval_copilot.get_agent({}))
    assert isinstance(graph.channels["messages"], DeltaChannel)
    assert graph.channels["messages"].snapshot_frequency == 50
    assert graph_tools("eval_copilot") == DECLARED_GRAPH_TOOLS
    assert "简体中文" in SYSTEM_PROMPT
    assert "SESSION INTENT" in COPILOT_SUMMARY_PROMPT
    assert "{messages}" in COPILOT_SUMMARY_PROMPT


def test_copilot_enables_pro_reasoning_and_industrial_middlewares(monkeypatch):
    from types import SimpleNamespace
    from uuid import uuid4

    from runtime_service.runtime.auth import RuntimeScope
    from runtime_service.runtime.contracts import (
        ModelConnectionBundle,
        ModelResiliencePolicy,
        RuntimePolicy,
        RuntimePrincipal,
    )
    from runtime_service.services.eval_copilot import agent as module

    project_id = str(uuid4())
    user_id = str(uuid4())
    facts = SimpleNamespace(
        principal=RuntimePrincipal(
            tenant_id="__default",
            project_id=project_id,
            user_id=user_id,
            role="project_admin",
            permissions=(),
        ),
        policy=RuntimePolicy(
            version="1",
            allowed_model_ids=("deepseek:DeepSeek-V4-Flash",),
            denied_tool_names=(),
            tool_policy_version="1",
        ),
        scope=RuntimeScope(
            tenant_id="__default",
            project_id=project_id,
            assistant_id="eval_copilot",
            operation="run-create",
        ),
        context_hash="h",
        request_id="req-1",
        platform_trace_id="trace-1",
        pii_redaction=None,
    )
    bundle = ModelConnectionBundle(
        primary={
            "model_id": "deepseek:DeepSeek-V4-Flash",
            "provider": "deepseek",
            "protocol": "deepseek",
            "model": "deepseek-v4.1-flash",
            "api_key": "k-test",
            "base_url": "https://api.deepseek.com",
            "context_window_tokens": 128000,
        },
        policy=ModelResiliencePolicy(enabled=True, max_attempts=2),
    )

    monkeypatch.setattr(module, "verified_delegation_from_user", lambda _u: facts)
    monkeypatch.setattr(module, "read_run_budget", lambda *_a, **_k: 120.0)
    monkeypatch.setattr(module, "with_langfuse_tracing", lambda ag, *_a, **_k: ag)

    async def fake_fetch(*_a, **_k):
        return bundle

    monkeypatch.setattr(module, "fetch_model_bundle", fake_fetch)

    captured = {}

    def fake_create(model, *, tools, middleware=(), **kwargs):
        captured["model"] = model
        captured["middleware"] = list(middleware)
        captured["state_schema"] = kwargs.get("state_schema")
        return SimpleNamespace(name="eval_copilot")

    monkeypatch.setattr(module, "create_agent", fake_create)

    config = {
        "configurable": {
            "graph_id": "eval_copilot",
            "thread_id": str(uuid4()),
            "langgraph_auth_user": {"token": "ok"},
        },
        "metadata": {"run_id": str(uuid4())},
    }
    asyncio.run(module.get_agent(config))

    assert captured["model"].extra_body["thinking"] == {"type": "disabled"}
    assert any(
        isinstance(m, module._AdaptiveReasoningMiddleware)
        for m in captured["middleware"]
    )
    assert captured["state_schema"] is module.EvalCopilotState
    names = [type(m).__name__ for m in captured["middleware"]]
    assert "InMemorySummarizationMiddleware" in names
    assert "CopilotWorkingMemoryMiddleware" in names
    assert "ToolOutputPruningMiddleware" in names
    assert "RuntimeModelRetryMiddleware" in names
    assert "HumanInTheLoopMiddleware" in names
    assert "ToolCallLimitMiddleware" not in names
    tool_budget = next(
        m
        for m in captured["middleware"]
        if type(m).__name__ == "SoftToolCallBudgetMiddleware"
    )
    assert tool_budget.run_limit == 48
    assert tool_budget.warning_calls == 6
    resilience = next(
        m
        for m in captured["middleware"]
        if type(m).__name__ == "ModelResilienceMiddleware"
    )
    assert resilience.context_recovery is True
    pruning = next(
        m
        for m in captured["middleware"]
        if type(m).__name__ == "ToolOutputPruningMiddleware"
    )
    assert pruning.trigger_tokens is not None and pruning.trigger_tokens > 0
    from langchain_core.messages import HumanMessage, ToolMessage

    short_msgs = [
        HumanMessage(content="hi"),
        *[
            ToolMessage(name="t", tool_call_id=f"c{i}", content="x" * 5000)
            for i in range(6)
        ],
    ]
    assert pruning.filter_messages(short_msgs) is short_msgs


def test_copilot_working_memory_and_context_overflow_recovery():
    from uuid import uuid4

    from langchain.agents import create_agent
    from langchain_core.exceptions import ContextOverflowError
    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
    from langgraph.checkpoint.memory import InMemorySaver
    from support import BindableFakeMessagesChatModel

    from runtime_service.middlewares import build_in_memory_summarization
    from runtime_service.services.eval_copilot.approval import (
        CopilotWorkingMemoryMiddleware,
        EvalCopilotState,
    )
    from runtime_service.services.eval_copilot.prompts import COPILOT_SUMMARY_PROMPT

    calls = {"count": 0}

    class OverflowThenRecoverModel(BindableFakeMessagesChatModel):
        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            calls["count"] += 1
            joined = "\n".join(str(getattr(m, "content", "")) for m in messages)
            if "待压缩对话历史" in joined:
                return super()._generate(
                    messages, stop=stop, run_manager=run_manager, **kwargs
                )
            if calls["count"] == 1:
                raise ContextOverflowError("maximum context length exceeded")
            return super()._generate(
                messages, stop=stop, run_manager=run_manager, **kwargs
            )

    model = OverflowThenRecoverModel(
        responses=[
            AIMessage(content="## SESSION INTENT\n保留最初出题目标：suite_id=suite-a"),
            AIMessage(content="已压缩历史并继续完善 case_1。"),
        ]
    )
    model.profile = {"max_input_tokens": 8000, "max_output_tokens": 1000}

    agent = create_agent(
        model,
        tools=[],
        middleware=[
            build_in_memory_summarization(model, summary_prompt=COPILOT_SUMMARY_PROMPT),
            CopilotWorkingMemoryMiddleware(),
        ],
        state_schema=EvalCopilotState,
        checkpointer=InMemorySaver(),
    )
    big_history = [
        HumanMessage(
            content="最初目标：为 [上下文关联ID: suite-a] 设计两道退款工具约束题"
        ),
        ToolMessage(
            name="validate_case",
            tool_call_id="v1",
            content=json.dumps({"valid": True, "suite_id": "suite-a"}) + (" " * 2500),
        ),
        HumanMessage(content="补充 case_key=refund_01 断言"),
        ToolMessage(
            name="fetch_suite_context",
            tool_call_id="f1",
            content=json.dumps({"suite_id": "suite-a", "items": ["x" * 2500]}),
        ),
        HumanMessage(content="继续检查 case_key=refund_01"),
    ]
    config = {"configurable": {"thread_id": str(uuid4())}}
    result = agent.invoke({"messages": big_history}, config)
    assert calls["count"] >= 2
    assert "case_1" in result["messages"][-1].content
    persisted = agent.get_state(config).values["copilot_working_memory"]
    assert "suite-a" in persisted["original_goal"]
    assert "suite-a" in persisted["pinned_entities"]["suite_id"]
    assert "refund_01" in persisted["pinned_entities"]["case_key"]


def test_copilot_intent_boundary_hitl_and_trial_targets_tool():
    from runtime_service.services.eval_copilot.approval import _build_hitl_middleware
    from runtime_service.services.eval_copilot.capabilities import TOOL_NAMES
    from runtime_service.services.eval_copilot.prompts import SYSTEM_PROMPT

    assert "意图边界与分流铁律" in SYSTEM_PROMPT
    assert "只读分析/审阅" in SYSTEM_PROMPT
    assert "严禁调用 `create_new_eval_cases`" in SYSTEM_PROMPT
    assert "list_trial_targets" in TOOL_NAMES

    hitl = _build_hitl_middleware()
    assert "create_new_eval_cases" in hitl.interrupt_on
    assert "edit" in hitl.interrupt_on["create_new_eval_cases"]["allowed_decisions"]
    assert "edit" in hitl.interrupt_on["launch_trial_run"]["allowed_decisions"]


def test_copilot_adaptive_reasoning_middleware_switches_by_mode_and_turn():
    from langchain_core.messages import HumanMessage, ToolMessage

    from runtime_service.runtime.modes import resolve_mode
    from runtime_service.services.eval_copilot.agent import _AdaptiveReasoningMiddleware

    flash_mode = resolve_mode("flash")
    pro_mode = resolve_mode("pro")

    mw_auto = _AdaptiveReasoningMiddleware("standard", flash_mode, pro_mode)
    assert mw_auto._pick_mode([HumanMessage(content="你能做什么？")]) == flash_mode
    assert mw_auto._pick_mode([HumanMessage(content="请帮我生成2道用例")]) == pro_mode
    assert (
        mw_auto._pick_mode(
            [
                HumanMessage(content="看下这个脚本"),
                ToolMessage(name="read_material_file", tool_call_id="1", content="ok"),
            ]
        )
        == pro_mode
    )

    mw_pro = _AdaptiveReasoningMiddleware("pro", flash_mode, pro_mode)
    assert mw_pro._pick_mode([HumanMessage(content="你能做什么？")]) == pro_mode

    mw_flash = _AdaptiveReasoningMiddleware("flash", flash_mode, pro_mode)
    assert (
        mw_flash._pick_mode([HumanMessage(content="请帮我生成2道用例")]) == flash_mode
    )

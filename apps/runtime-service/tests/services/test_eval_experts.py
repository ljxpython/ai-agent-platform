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

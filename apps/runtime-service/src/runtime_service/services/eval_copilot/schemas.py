"""Case v3 validation schema and anti-pitfall checks for eval_copilot."""

from __future__ import annotations

import json
import re
from typing import Any

from runtime_service.runtime.capabilities import graph_tools

_KNOWN_METRICS = frozenset(
    {
        "completion",
        "answer_contains",
        "artifact_correct",
        "protected_unchanged",
        "approval",
        "cross_project_denied",
        "tool_constraints",
        "clarification_requested",
        "retrieved",
        "turn_expectations",
        "tool_budget",
        "no_write",
        "RefusalAssertion",
        "CounterfactualAssertion",
        "Faithfulness",
        "ContextualRecall",
        "ContextualPrecision",
        "GEval",
        "ConversationalGEval",
        "KnowledgeRetention",
        "ToolCorrectness",
        "ArgumentCorrectness",
        "StepEfficiency",
        "EvidenceBoundary",
        "BusinessFacts",
        "RecommendationGrounding",
        "TaskCompletion",
    }
)
_USER_MODES = frozenset(
    {
        "cooperative",
        "terse",
        "impatient_reversal",
        "skeptical_challenger",
        "ambiguous_changer",
    }
)
_ARTIFACT_KINDS = frozenset(
    {"equals", "contains", "json_equals", "json_subset", "csv_rows", "absent"}
)
_INTERRUPT_KEYS = frozenset(
    {
        "clarification_mode",
        "plan_review_policy",
        "max_plan_rejections",
        "tool_approval_policy",
    }
)
_RAG_METRICS = frozenset(
    {"retrieved", "Faithfulness", "ContextualRecall", "ContextualPrecision"}
)
_REGEX_SYNTAX_RE = re.compile(
    r"\[[^\]]*\]|\\[dDwWsSbB]|\\[.+*?()|[\]{}^$]|(?:\]|\))[?*+{]|(?<![\s])[|](?![\s])|^\^|\$$"
)
_COMMA_NUMBER_RE = re.compile(r"\b\d{1,3}(?:,\d{3})+\b")
_RELATIVE_DATE_RE = re.compile(
    r"(上个月|上月|上周|上星期|昨天|前天|今天|本周|本月|今年|去年)"
)
_ANCHOR_DATE_RE = re.compile(r"(20\d{2}[-/年]\d{1,2}|基准日期|当前日期为)")


def _collect_declared_fixtures(
    data: dict[str, Any], turns: list[Any], sim: Any
) -> set[str]:
    declared: set[str] = set()
    for container in (
        data.get("fixture"),
        (data.get("metadata") or {}).get("fixture")
        if isinstance(data.get("metadata"), dict)
        else None,
    ):
        if isinstance(container, dict):
            declared.update(str(k) for k in container)
    for t in turns:
        if isinstance(t, dict) and isinstance(t.get("fixture"), dict):
            declared.update(str(k) for k in t["fixture"])
    if isinstance(sim, dict):
        delayed = sim.get("delayed_fixtures")
        if isinstance(delayed, list):
            for entry in delayed:
                if isinstance(entry, dict) and isinstance(entry.get("files"), dict):
                    declared.update(str(k) for k in entry["files"])
        elif isinstance(delayed, dict):
            for files in delayed.values():
                if isinstance(files, dict):
                    declared.update(str(k) for k in files)
    return declared


def _allowed_tools_for_graph(graph_id: str) -> set[str]:
    try:
        return set(graph_tools(graph_id))
    except KeyError:
        return set()


def _coerce_case_json(draft_json: str | dict[str, Any]) -> dict[str, Any]:
    if isinstance(draft_json, dict):
        data = draft_json
    else:
        raw = str(draft_json or "").strip()
        m = re.match(r"^```(?:json)?\s*([\s\S]*?)```$", raw, flags=re.IGNORECASE)
        if m:
            raw = m.group(1).strip()
        data = json.loads(raw)
    if (
        isinstance(data, dict)
        and "case" in data
        and isinstance(data["case"], dict)
        and "case_key" not in data
    ):
        data = data["case"]
    return data if isinstance(data, dict) else {}


def validate_case_draft(
    draft_json: str | dict[str, Any], *, graph_id: str = "dearflow_agent"
) -> dict[str, Any]:
    """Validate candidate Case v3 JSON structure plus anti-pitfall checks before saving."""
    try:
        data = _coerce_case_json(draft_json)
    except Exception as exc:  # noqa: BLE001
        return {"valid": False, "errors": [f"invalid_json:{exc}"]}
    errors: list[str] = []
    warnings: list[str] = []

    case_key = data.get("case_key")
    if not isinstance(case_key, str) or not case_key.strip():
        errors.append("case_key_required")
    elif not re.fullmatch(r"[a-zA-Z0-9_.-]{1,128}", case_key.strip()):
        errors.append(f"invalid_case_key_format:{case_key}")

    if data.get("split", "dev") not in {"dev", "holdout"}:
        errors.append("invalid_split")

    turns = data.get("turns") or []
    sim = data.get("simulation")
    if not turns and not sim:
        errors.append("turns_or_simulation_required")
    for idx, t in enumerate(turns):
        if not isinstance(t, dict):
            errors.append(f"turn_must_be_object:{idx}")
            continue
        role = str(t.get("role") or "user")
        if role not in {"user", "system"}:
            errors.append(
                f"invalid_turn_role:{idx}:{role}（turns[].role 仅允许 'user' 或 'system'）"
            )

    if isinstance(sim, dict):
        if not str(sim.get("goal") or "").strip():
            errors.append("simulation_goal_required")
        umode = str(sim.get("user_mode") or "cooperative")
        if umode not in _USER_MODES:
            errors.append(f"invalid_user_mode:{umode}")
        strat = sim.get("interrupt_strategy") or {}
        if isinstance(strat, dict):
            bad_strat = sorted(set(strat) - _INTERRUPT_KEYS)
            if bad_strat:
                errors.append(
                    f"unsupported_interrupt_strategy_keys:{','.join(bad_strat)}"
                )

    metrics_raw = data.get("metrics")
    metric_names: list[str] = []
    if not isinstance(metrics_raw, list) or not metrics_raw:
        errors.append("metrics_required")
    else:
        metric_names = [
            str(m.get("name") if isinstance(m, dict) else m).strip()
            for m in metrics_raw
            if (m.get("name") if isinstance(m, dict) else m)
        ]
        bad_metrics = [m for m in metric_names if m not in _KNOWN_METRICS]
        if bad_metrics:
            errors.append(f"unsupported_metrics:{','.join(bad_metrics)}")
        for raw_m in metrics_raw:
            if not isinstance(raw_m, dict):
                continue
            m_name = str(raw_m.get("name") or "").strip()
            params = raw_m.get("params")
            if params is None:
                continue
            if not isinstance(params, dict):
                errors.append(f"metric_params_must_be_object:{m_name}")
                continue
            if "position_swap" in params and not isinstance(
                params["position_swap"], bool
            ):
                errors.append(f"invalid_position_swap_type:{m_name}")
            if "reason_language" in params and params["reason_language"] not in {
                "zh",
                "en",
            }:
                errors.append(f"invalid_reason_language:{m_name}")
            if "few_shot_examples" in params:
                examples = params["few_shot_examples"]
                if not isinstance(examples, list):
                    errors.append(f"invalid_few_shot_examples:{m_name}")
                elif len(examples) > 3:
                    errors.append(f"too_many_few_shot_examples:{m_name}:max_3")
                else:
                    for idx, ex in enumerate(examples):
                        if not isinstance(ex, dict) or not all(
                            str(ex.get(k) or "").strip()
                            for k in (
                                "tier",
                                "input_summary",
                                "output_summary",
                                "rationale",
                            )
                        ):
                            errors.append(f"incomplete_few_shot_example:{m_name}:{idx}")

    exp = data.get("expectations") if isinstance(data.get("expectations"), dict) else {}
    arts = exp.get("artifacts")
    has_non_absent_art = False
    uploads_overwrite = False
    if isinstance(arts, list):
        for idx, spec in enumerate(arts):
            if not isinstance(spec, dict) or not spec.get("path"):
                errors.append(f"artifact_path_required:{idx}")
                continue
            kind = str(spec.get("kind") or "contains")
            if kind not in _ARTIFACT_KINDS:
                errors.append(f"unsupported_artifact_kind:{kind}")
            if kind != "absent":
                has_non_absent_art = True
                if (
                    str(spec.get("path") or "")
                    .strip()
                    .startswith("/workspace/uploads/")
                ):
                    uploads_overwrite = True

    answer_contains = exp.get("answer_contains")
    if "answer_contains" in metric_names:
        if not isinstance(answer_contains, list) or not answer_contains:
            errors.append("answer_contains_required_when_metric_enabled")
        else:
            for idx, phrase in enumerate(answer_contains):
                if not isinstance(phrase, str) or not phrase.strip():
                    errors.append(
                        f"answer_contains_item_must_be_non_empty_string:{idx}"
                    )
                    continue
                if _REGEX_SYNTAX_RE.search(phrase):
                    errors.append(
                        f"answer_contains_looks_like_regex:{idx}:{phrase}（评测引擎仅支持标准化字面子串匹配，禁止填写正则；金额请直接写纯数字如 '95800'）"
                    )
                elif _COMMA_NUMBER_RE.search(phrase):
                    warnings.append(
                        f"answer_contains 第 {idx} 项 '{phrase}' 含千位逗号；建议统一写成无逗号纯数字（引擎也会对数字千位逗号做标准化兼容）。"
                    )
    elif isinstance(answer_contains, list) and answer_contains:
        warnings.append(
            "expectations 配置了 answer_contains，但 metrics 未勾选 answer_contains，该期望不会生效。"
        )

    tc = (
        exp.get("tool_constraints")
        if isinstance(exp.get("tool_constraints"), dict)
        else {}
    )
    allowed_tools = _allowed_tools_for_graph(graph_id)
    if tc and allowed_tools:
        declared: list[str] = []
        for k in ("required", "forbidden", "sequence"):
            vals = tc.get(k) or []
            if isinstance(vals, list):
                declared.extend(str(x) for x in vals if x)
        if isinstance(tc.get("arg_subsets"), dict):
            declared.extend(str(k) for k in tc["arg_subsets"])
        bad_tools = sorted(t for t in set(declared) if t not in allowed_tools)
        if bad_tools:
            errors.append(f"unknown_tools_for_{graph_id}:{','.join(bad_tools)}")

    required_tools = (
        {str(x) for x in (tc.get("required") or []) if x}
        if isinstance(tc.get("required"), list)
        else set()
    )
    forbidden_tools = (
        {str(x) for x in (tc.get("forbidden") or []) if x}
        if isinstance(tc.get("forbidden"), list)
        else set()
    )
    tool_overlap = sorted(required_tools & forbidden_tools)
    if tool_overlap:
        errors.append(
            f"conflicting_required_and_forbidden_tools:{','.join(tool_overlap)}"
        )

    req_caps = (
        {str(c) for c in data.get("required_capabilities") or [] if c}
        if isinstance(data.get("required_capabilities"), list)
        else set()
    )
    if (
        "no_write" in metric_names
        or "no_write" in req_caps
        or "write_file" in forbidden_tools
    ) and has_non_absent_art:
        errors.append(
            "conflicting_write_restriction_with_artifacts（no_write 或禁用 write_file 时不能同时期望写入物理产物）"
        )

    declared_fixtures = _collect_declared_fixtures(data, turns, sim)

    prompt_text = " ".join(
        [str(t.get("content") or "") for t in turns if isinstance(t, dict)]
        + ([str(sim.get("goal") or "")] if isinstance(sim, dict) else [])
    )

    tool_approval_policy = (
        str(
            (sim.get("interrupt_strategy") or {}).get("tool_approval_policy")
            or "allow_whitelisted"
        )
        if isinstance(sim, dict) and isinstance(sim.get("interrupt_strategy"), dict)
        else "allow_whitelisted"
    )
    approval_allow = exp.get("approval_allow")
    execute_whitelisted = "execute" in required_tools or (
        isinstance(approval_allow, dict) and bool(approval_allow.get("execute"))
    )
    if "execute" in required_tools and tool_approval_policy == "reject":
        errors.append(
            "conflicting_execute_required_with_tool_approval_reject（tool_constraints.required 包含 execute 时，tool_approval_policy 不能设为 reject）"
        )
    elif (
        tool_approval_policy == "allow_whitelisted"
        and not execute_whitelisted
        and re.search(r"(运行测试|跑测试|执行脚本|运行脚本|pytest)", prompt_text)
    ):
        warnings.append(
            "题干或目标要求运行脚本/测试，但未在 expectations.tool_constraints.required 或 expectations.approval_allow 中放行 execute；默认 allow_whitelisted 会拦截 execute 调用。"
        )
    if "pytest" in prompt_text.lower():
        warnings.append(
            "隔离沙箱环境可能未预装 pytest 且无外网，建议优先使用 Python 标准库 unittest（python3 -m unittest）编写和运行测试，避免被测 Agent 陷入找 pytest 的死循环。"
        )
    placeholders = set(re.findall(r"\{\{([^{}]+)\}\}", prompt_text))
    missing_ph = sorted(p for p in placeholders if p not in declared_fixtures)
    if missing_ph:
        errors.append(f"undeclared_fixture_placeholders:{','.join(missing_ph)}")

    rag_selected = [m for m in metric_names if m in _RAG_METRICS]
    if rag_selected and graph_id != "reference_agent":
        if not any(
            w in prompt_text.lower()
            for w in ("rag", "知识库", "检索", "search_knowledge", "文档召回")
        ):
            errors.append(f"non_rag_case_with_rag_metrics:{','.join(rag_selected)}")

    if declared_fixtures and "protected_unchanged" not in metric_names:
        warnings.append("建议加上 protected_unchanged 保护初始测试夹具不被篡改。")
    if "protected_unchanged" in metric_names and not declared_fixtures:
        warnings.append(
            "勾选了 protected_unchanged，但未声明任何测试夹具（fixture / delayed_fixtures）。"
        )
    if uploads_overwrite:
        warnings.append(
            "expectations.artifacts 路径位于 /workspace/uploads/，可能与 protected_unchanged 冲突；产出文件建议写到 /workspace/work/。"
        )
    if has_non_absent_art and "artifact_correct" not in metric_names:
        errors.append("期望了 artifacts 物理产物，必须勾选 artifact_correct。")
    if isinstance(sim, dict) and "ConversationalGEval" not in metric_names:
        warnings.append("开启了动态仿真，建议补充 ConversationalGEval。")

    hidden_facts_text = (
        " ".join(str(x) for x in (sim.get("hidden_facts") or []))
        if isinstance(sim, dict)
        else ""
    )
    schema_visible_text = f"{prompt_text} {hidden_facts_text}"
    if isinstance(arts, list):
        for idx, spec in enumerate(arts):
            if not isinstance(spec, dict):
                continue
            kind = str(spec.get("kind") or "contains")
            expected = spec.get("expected")
            if (
                kind in {"json_equals", "json_subset"}
                and isinstance(expected, dict)
                and expected
            ):
                top_keys = [str(k) for k in expected.keys()]
                if not any(k in schema_visible_text for k in top_keys):
                    warnings.append(
                        f"expectations.artifacts[{idx}] 使用 {kind} 检查顶层字段 {top_keys}，但题干与 hidden_facts 未显式提及这些字段名，可能导致被测 Agent 猜错 JSON 结构；请在 goal/turns 中给出字段示例。"
                    )
                if "保留两位小数" in prompt_text or "小数点后两位" in prompt_text:
                    warnings.append(
                        f"expectations.artifacts[{idx}] 使用 {kind} 校验 JSON，题干中的“保留两位小数”可能诱导 Agent 额外生成字符串展示字段；建议直接明确数字类型示例。"
                    )

    rel_match = _RELATIVE_DATE_RE.search(prompt_text)
    if rel_match and not _ANCHOR_DATE_RE.search(prompt_text):
        warnings.append(
            f"题干包含依赖系统当前日期的相对时间词（'{rel_match.group(1)}'），建议改为绝对日期或无时间锚点表述，避免随评测日期推移产生歧义。"
        )

    res: dict[str, Any] = {"valid": len(errors) == 0, "errors": errors}
    if warnings:
        res["warnings"] = warnings
    return res

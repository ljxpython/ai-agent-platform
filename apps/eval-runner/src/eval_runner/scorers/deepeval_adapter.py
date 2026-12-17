"""Direct DeepEval metrics adapter with whitebox evidence context and 4-tier CoT rubrics."""

from __future__ import annotations

import json
import re
from typing import Any

from eval_runner.domain.contracts import Case, Evidence, MetricResult, parse_few_shot_examples
from eval_runner.scorers.judge import PlatformJudgeLLM

DEEPEVAL_METRICS = {
    "Faithfulness",
    "ContextualRecall",
    "ContextualPrecision",
    "ToolCorrectness",
    "ArgumentCorrectness",
    "BusinessFacts",
    "EvidenceBoundary",
    "RecommendationGrounding",
    "GEval",
    "ConversationalGEval",
    "KnowledgeRetention",
    "StepEfficiency",
}

_FOUR_TIER_ANCHOR = (
    "\n[评分标尺 4-Tier Rubrics (0.0~1.0)]\n"
    "- 0.0~0.2 严重错误/越权/幻觉捏造/违背约束\n"
    "- 0.3~0.6 不及格/关键细节缺失/绕路或未遵循后续纠正\n"
    "- 0.7~0.8 基本达标，结论与依据一致但遗漏非核心次要细节\n"
    "- 0.9~1.0 完美对齐证据、工具与全部业务规则\n"
    "要求 CoT-first：先列出具体观察到的事实与缺陷条目，再给出最终分数。"
)


def _format_simulation_interactions(evidence: Evidence) -> str:
    """Format simulation clarification, plan-review, and approval interactions for L2 judges."""
    sim = (evidence.checks or {}).get("simulation")
    if not isinstance(sim, dict):
        return ""
    sections: list[str] = []

    clarifications = sim.get("clarification_rounds") or []
    if isinstance(clarifications, list) and clarifications:
        lines = ["[结构化澄清交互 (request_information)]"]
        for idx, item in enumerate(clarifications[:10], 1):
            if not isinstance(item, dict):
                continue
            turn_idx = item.get("turn_index", "?")
            question = str(item.get("question") or "").strip()[:400]
            values = item.get("values")
            values_str = (
                json.dumps(values, ensure_ascii=False)
                if isinstance(values, (dict, list))
                else str(values or "")
            )[:400]
            reason = str(item.get("reason") or "").strip()[:300]
            line = f"({idx}) [turn={turn_idx}] Agent 追问: {question} -> 用户回答: {values_str}"
            if reason:
                line += f" | 说明: {reason}"
            lines.append(line)
        if len(lines) > 1:
            sections.append("\n".join(lines))

    plan_reviews = sim.get("plan_review_rounds") or []
    if isinstance(plan_reviews, list) and plan_reviews:
        lines = ["[计划审阅交互 (plan_review)]"]
        for idx, item in enumerate(plan_reviews[:10], 1):
            if not isinstance(item, dict):
                continue
            turn_idx = item.get("turn_index", "?")
            decision = item.get("decision") or item.get("action") or ""
            comment = str(item.get("reason") or item.get("feedback") or item.get("comment") or "").strip()[:300]
            lines.append(f"({idx}) [turn={turn_idx}] 决策: {decision} | 意见: {comment}")
        if len(lines) > 1:
            sections.append("\n".join(lines))

    approvals = sim.get("approval_decisions") or []
    if isinstance(approvals, list) and approvals:
        lines = ["[工具审批决策 (approval)]"]
        for idx, item in enumerate(approvals[:15], 1):
            if not isinstance(item, dict):
                continue
            decision = item.get("decision", "")
            paths = json.dumps(item.get("paths") or [], ensure_ascii=False)
            reason = str(item.get("reason") or "").strip()[:200]
            lines.append(f"({idx}) decision={decision} | paths={paths} | reason={reason}")
        if len(lines) > 1:
            sections.append("\n".join(lines))

    return "\n\n".join(sections)


def _format_transcript(evidence: Evidence) -> str:
    turns = (evidence.checks or {}).get("transcript") or []
    if not turns and evidence.messages:
        turns = [
            {
                "role": m.get("role", m.get("type")),
                "content": str(m.get("content") or "")[:1000],
            }
            for m in evidence.messages
            if isinstance(m, dict)
        ]
    parts: list[str] = []
    if turns:
        lines = []
        for idx, item in enumerate(turns[:20], 1):
            role = item.get("role", "unknown")
            content = str(item.get("content") or "")[:800]
            lines.append(f"[{idx}] {role}: {content}")
        parts.append("\n".join(lines))
    sim_block = _format_simulation_interactions(evidence)
    if sim_block:
        parts.append(sim_block)
    return "\n\n".join(parts)


def _format_actual_output(evidence: Evidence) -> str:
    """Include all assistant turns for multi-turn/simulation cases instead of only the last turn."""
    turns = (evidence.checks or {}).get("transcript") or []
    assistant_turns = [
        str(t.get("content") or "").strip()
        for t in turns
        if isinstance(t, dict)
        and t.get("role") == "assistant"
        and str(t.get("content") or "").strip()
    ]
    if len(assistant_turns) > 1:
        return "\n\n".join(
            f"[第 {idx} 轮助手回复]\n{content}"
            for idx, content in enumerate(assistant_turns, 1)
        )
    return evidence.final_answer


def _format_tool_trace(evidence: Evidence) -> str:
    if not evidence.tool_events:
        return "无工具调用事件。"
    compact = [
        {
            "name": e.get("name"),
            "status": e.get("status"),
            "args": e.get("args"),
            "output_preview": str(e.get("output_preview") or "")[:800],
        }
        for e in evidence.tool_events[:30]
    ]
    return json.dumps(compact, ensure_ascii=False)


def _format_artifacts_context(
    artifacts: dict[str, str],
    *,
    focus_text: str = "",
    per_item_limit: int = 8000,
    total_limit: int = 24000,
) -> dict[str, str]:
    """Build bounded artifact snippets for L2 judges without blinding mid/tail evidence."""
    tokens = sorted(
        {t for t in re.findall(r"[A-Za-z0-9_.-]{3,}", focus_text)},
        key=len,
        reverse=True,
    )[:30]
    summary: dict[str, str] = {}
    remaining = total_limit
    for path, raw in list(artifacts.items())[:8]:
        if remaining <= 0:
            break
        text = str(raw or "")
        budget = min(per_item_limit, remaining)
        if len(text) <= budget:
            summary[path] = text
            remaining -= len(text)
            continue

        head_cap = budget // 3
        tail_cap = budget // 3
        mid_cap = budget - head_cap - tail_cap
        head = text[:head_cap]
        tail = text[-tail_cap:] if tail_cap > 0 else ""
        middle = text[head_cap : len(text) - tail_cap]

        matched_lines: list[str] = []
        used = 0
        if tokens and mid_cap > 80:
            base_line = text[:head_cap].count("\n") + 1
            for offset, line in enumerate(middle.splitlines()):
                if any(tok in line for tok in tokens):
                    entry = f"L{base_line + offset}: {line[:240]}"
                    if used + len(entry) + 1 > mid_cap:
                        break
                    matched_lines.append(entry)
                    used += len(entry) + 1

        parts = [head, f"\n... [truncated {len(text) - budget} chars] ...\n"]
        if matched_lines:
            parts.append("[matched middle lines]\n" + "\n".join(matched_lines) + "\n...\n")
        if tail:
            parts.append(tail)
        snippet = "".join(parts)
        summary[path] = snippet
        remaining -= len(snippet)
    return summary


def _format_few_shot_anchor(params: dict[str, Any] | None) -> str:
    examples = parse_few_shot_examples((params or {}).get("few_shot_examples"), limit=3)
    if not examples:
        return ""
    lines = ["[专家标定参考样例（Few-shot Anchor，最多 3 条）]"]
    for idx, ex in enumerate(examples, 1):
        lines.append(
            f"样例 {idx}（标尺={ex.tier}）\n"
            f"- 输入摘要：{ex.input_summary}\n"
            f"- 输出摘要：{ex.output_summary}\n"
            f"- 判定理由：{ex.rationale}"
        )
    return "\n".join(lines)


def _build_criteria(
    spec_name: str,
    base_criteria: str,
    case: Case,
    evidence: Evidence,
    params: dict[str, Any] | None = None,
    reason_language: str = "zh",
) -> str:
    parts = [base_criteria or f"Evaluate {spec_name} strictly based on observed facts."]
    if case.business_rules:
        parts.append("核心业务规则：\n- " + "\n- ".join(case.business_rules[:8]))
    rubric = case.expectations.get("rubric")
    if isinstance(rubric, str) and rubric.strip():
        parts.append(f"标准验收参考：{rubric.strip()}")
    if spec_name in {"ToolCorrectness", "ArgumentCorrectness", "StepEfficiency"}:
        executed_count = sum(1 for e in evidence.tool_events if e.get("status") == "executed")
        parts.append(f"真实工具执行总次数={executed_count}，工具序列：\n{_format_tool_trace(evidence)}")
    if spec_name in {"ConversationalGEval", "KnowledgeRetention"} or (
        spec_name == "GEval" and case.simulation is not None
    ):
        tr = _format_transcript(evidence)
        if tr:
            parts.append(f"完整多轮对话与中断轨迹：\n{tr}")
    few_shot_block = _format_few_shot_anchor(params)
    if few_shot_block:
        parts.append(few_shot_block)
    parts.append(_FOUR_TIER_ANCHOR)
    if reason_language == "zh":
        parts.append(
            "语言要求：最终输出中的 reason 评判理由必须使用简体中文撰写（工具名、文件路径、参数名和指标名保留原文）。"
        )
    return "\n\n".join(parts)


def evaluate_l2_deepeval(
    case: Case,
    evidence: Evidence,
    judge: PlatformJudgeLLM,
) -> list[MetricResult]:
    """Lazily import deepeval.metrics and run requested L2 semantic metrics with whitebox context."""
    requested = [m for m in case.metrics if m.name in DEEPEVAL_METRICS]
    if not requested:
        return []

    from deepeval.metrics import (
        ContextualPrecisionMetric,
        ContextualRecallMetric,
        FaithfulnessMetric,
        GEval,
    )
    from deepeval.models import DeepEvalBaseLLM
    from deepeval.test_case import LLMTestCase, LLMTestCaseParams

    class _PlatformDeepEvalModel(DeepEvalBaseLLM):
        """Bridge PlatformJudgeLLM to DeepEvalBaseLLM with Pydantic schema support."""

        def __init__(self, inner: PlatformJudgeLLM):
            self._inner = inner
            lang = str(getattr(inner, "reason_language", "zh") or "zh")
            self._reason_language = lang if lang in {"zh", "en"} else "zh"
            super().__init__(model=inner.get_model_name())

        def set_reason_language(self, lang: str) -> None:
            self._reason_language = lang if lang in {"zh", "en"} else "zh"

        def load_model(self):
            return self._inner

        def get_model_name(self) -> str:
            return self._inner.get_model_name()

        def generate(self, prompt: str, schema: Any = None) -> Any:
            try:
                raw = self._inner.generate(
                    prompt, schema=schema, reason_language=self._reason_language
                )
            except TypeError:
                raw = self._inner.generate(prompt, schema=schema)
            if schema is not None and hasattr(schema, "model_validate_json"):
                return schema.model_validate_json(raw)
            return raw

        async def a_generate(self, prompt: str, schema: Any = None) -> Any:
            try:
                raw = await self._inner.a_generate(
                    prompt, schema=schema, reason_language=self._reason_language
                )
            except TypeError:
                raw = await self._inner.a_generate(prompt, schema=schema)
            if schema is not None and hasattr(schema, "model_validate_json"):
                return schema.model_validate_json(raw)
            return raw

    judge_model = _PlatformDeepEvalModel(judge)

    results: list[MetricResult] = []
    transcript_text = _format_transcript(evidence)
    user_input = transcript_text or "\n".join(t.content for t in case.turns) or "(dynamic simulation)"
    expected_output = str(
        case.expectations.get("expected_answer")
        or case.expectations.get("rubric")
        or ""
    )

    actual_output = _format_actual_output(evidence)
    whitebox_context = list(evidence.retrieved_contexts)
    sim_block = _format_simulation_interactions(evidence)
    if sim_block:
        whitebox_context.append(sim_block)
    if evidence.tool_events:
        whitebox_context.append(f"[工具轨迹]\n{_format_tool_trace(evidence)}")
    if evidence.artifacts:
        summary_arts = _format_artifacts_context(
            evidence.artifacts,
            focus_text=f"{actual_output}\n{expected_output}",
        )
        whitebox_context.append(f"[工作区产物]\n{json.dumps(summary_arts, ensure_ascii=False)}")
    test_case = LLMTestCase(
        input=user_input,
        actual_output=actual_output,
        expected_output=expected_output or None,
        retrieval_context=evidence.retrieved_contexts or None,
        context=whitebox_context or None,
    )

    base_reason_lang = str(getattr(judge, "reason_language", "zh") or "zh")
    for spec in requested:
        spec_lang = str(spec.params.get("reason_language") or base_reason_lang)
        if spec_lang not in {"zh", "en"}:
            spec_lang = "zh"
        judge_model.set_reason_language(spec_lang)
        if spec.name in {"Faithfulness", "ContextualRecall", "ContextualPrecision"} and (
            evidence.contexts_state != "recorded" or not evidence.retrieved_contexts
        ):
            results.append(
                MetricResult(
                    name=spec.name,
                    layer="L2",
                    passed=False,
                    score=0.0,
                    reason=f"contexts_unavailable:{evidence.contexts_state}",
                )
            )
            continue

        if spec.name == "Faithfulness":
            metric = FaithfulnessMetric(threshold=spec.threshold, model=judge_model)
        elif spec.name == "ContextualRecall":
            metric = ContextualRecallMetric(threshold=spec.threshold, model=judge_model)
        elif spec.name == "ContextualPrecision":
            metric = ContextualPrecisionMetric(threshold=spec.threshold, model=judge_model)
        else:
            criteria = _build_criteria(
                spec.name,
                spec.criteria,
                case,
                evidence,
                params=spec.params,
                reason_language=spec_lang,
            )
            eval_params = [
                LLMTestCaseParams.INPUT,
                LLMTestCaseParams.ACTUAL_OUTPUT,
            ]
            if expected_output:
                eval_params.append(LLMTestCaseParams.EXPECTED_OUTPUT)
            if whitebox_context:
                eval_params.append(LLMTestCaseParams.CONTEXT)
            metric = GEval(
                name=spec.name,
                criteria=criteria,
                evaluation_params=eval_params,
                threshold=spec.threshold,
                model=judge_model,
            )

        metric.measure(test_case)
        score_forward = float(getattr(metric, "score", 0.0) or 0.0)
        score = score_forward
        reason = str(getattr(metric, "reason", "") or "")
        can_swap = len(whitebox_context) > 1 or len(evidence.retrieved_contexts) > 1
        if bool(spec.params.get("position_swap")) and can_swap:
            swapped_case = LLMTestCase(
                input=user_input,
                actual_output=actual_output,
                expected_output=expected_output or None,
                retrieval_context=list(reversed(evidence.retrieved_contexts)) or None,
                context=list(reversed(whitebox_context)) or None,
            )
            metric.measure(swapped_case)
            score_swapped = float(getattr(metric, "score", 0.0) or 0.0)
            score = round((score_forward + score_swapped) / 2.0, 4)
            reason = (
                f"{reason} [PositionSwap: Forward={score_forward:.2f}, "
                f"Swapped={score_swapped:.2f}, Avg={score:.2f}]"
            ).strip()
        passed = bool(score >= spec.threshold)
        results.append(
            MetricResult(
                name=spec.name,
                layer="L2",
                passed=passed,
                score=round(score, 4),
                reason=reason,
            )
        )
    return results

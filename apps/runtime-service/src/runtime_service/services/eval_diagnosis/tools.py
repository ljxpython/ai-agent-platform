"""Read-only diagnostic tools, skill reader, and calculator for eval_diagnosis."""

from __future__ import annotations

from typing import Any

import httpx
from langchain.tools import tool

from runtime_service.services.eval_diagnosis.schemas import (
    OptimizationActionItem,
    normalize_optimization_action_items,
)
from runtime_service.services.eval_experts_common import (
    eval_internal_post as _common_eval_internal_post,
)
from runtime_service.services.eval_experts_common import (
    list_bundled_skills,
    read_bundled_skill,
    safe_calculate,
    safe_calculate_batch,
)
from runtime_service.services.eval_experts_common import (
    safe_eval_internal_post as _common_safe_eval_internal_post,
)

_SKILLS_PKG = "runtime_service.services.eval_diagnosis"


def eval_internal_post(
    purpose: str, path: str, payload: dict[str, Any]
) -> dict[str, Any]:
    """Call platform-api /api/evaluation/internal/* via HMAC using module `httpx.Client`."""

    return _common_eval_internal_post(purpose, path, payload, client_cls=httpx.Client)


def safe_eval_internal_post(
    purpose: str, path: str, payload: dict[str, Any]
) -> dict[str, Any]:
    """Fail-soft wrapper returning structured error dict for diagnostic tools."""

    return _common_safe_eval_internal_post(
        purpose, path, payload, poster=eval_internal_post
    )


def list_diagnosis_skill_topics() -> list[dict[str, str]]:
    """List bundled Markdown skills under `eval_diagnosis/skills/`."""

    return list_bundled_skills(_SKILLS_PKG)


def read_diagnosis_skill_content(topic: str) -> str:
    """Safely read one bundled diagnosis skill Markdown file with traversal protection."""

    return read_bundled_skill(_SKILLS_PKG, topic)


def make_tools(facts: Any):
    """Build read-only diagnostic and advisory tools bound to trusted project scope."""
    project_id = facts.principal.project_id

    @tool
    def list_diagnosis_skills() -> list[dict[str, str]]:
        """列出内置诊断方法论与 Agent 优化知识 Skill 主题清单。"""
        return list_diagnosis_skill_topics()

    @tool
    def read_diagnosis_skill(topic: str) -> str:
        """按主题读取诊断与 Agent 优化指南（如 trace-and-log-analysis、prompt-and-instruction-tuning、tool-and-execution-hardening、rag-data-and-retrieval-tuning、latency-cost-and-model-routing）。"""
        return read_diagnosis_skill_content(topic)

    @tool
    def read_case_diagnosis_packet(
        run_id: str,
        case_key: str,
        attempt_idx: int = 1,
    ) -> dict[str, Any]:
        """一次性读取单个评测用例的精炼业务全貌包（CaseDiagnosisPacket）：包含考题标尺与完整裁判 reason、去噪截断的多轮对话与工具轨迹、前置抽取的 429/503/超时高危异常日志与 4 项紧凑指标（不含万字 waterfall 与 200 OK 心跳噪声）。"""
        return safe_eval_internal_post(
            "diagnosis-case-packet",
            "/api/evaluation/internal/diagnosis-case-packet",
            {
                "project_id": project_id,
                "run_id": run_id,
                "case_key": case_key,
                "attempt_idx": attempt_idx,
            },
        )

    @tool
    def read_evidence(
        run_id: str,
        ref: str = "overview",
        offset: int = 0,
        status_filter: str = "",
        error_category_filter: str = "",
    ) -> dict[str, Any]:
        """分页读取评测静态概览（overview）、用例清单（list_cases，支持 status_filter / error_category_filter）或单题白盒摘要（case:<case_key>）。"""
        return safe_eval_internal_post(
            "diagnosis-evidence",
            "/api/evaluation/internal/diagnosis-evidence",
            {
                "project_id": project_id,
                "run_id": run_id,
                "ref": ref,
                "offset": offset,
                **({"status_filter": status_filter} if status_filter else {}),
                **(
                    {"error_category_filter": error_category_filter}
                    if error_category_filter
                    else {}
                ),
            },
        )

    @tool
    def analyze_run_failures(run_id: str) -> dict[str, Any]:
        """一次性聚类整场评测的失败分布、高频报错指标、异常工具、死循环用例及 TTFT/Token 离群 Top-5。"""
        return safe_eval_internal_post(
            "diagnosis-cluster",
            "/api/evaluation/internal/diagnosis-cluster",
            {"project_id": project_id, "run_id": run_id},
        )

    @tool
    def summarize_group_runs(run_ids: list[str] | str) -> dict[str, Any]:
        """一次性横向汇总一组（多评测集/多场次）打擂任务的精简指标（评测集名、综合分、TSR、L1 通过率、门禁结果与 Top 失败索引），用于整组全局归因。仅在诊断作用域为 group 时调用；单题诊断严禁调用此工具。"""
        normalized_ids = (
            [s.strip() for s in run_ids.split(",") if s.strip()]
            if isinstance(run_ids, str)
            else [str(s).strip() for s in (run_ids or []) if str(s).strip()]
        )
        return safe_eval_internal_post(
            "diagnosis-group-summary",
            "/api/evaluation/internal/diagnosis-group-summary",
            {"project_id": project_id, "run_ids": normalized_ids},
        )

    @tool
    def fetch_cleaned_agent_trace(
        run_id: str,
        case_key: str,
        attempt_idx: int = 1,
        focus: str = "waterfall",
        span_id: str = "",
        offset: int = 0,
    ) -> dict[str, Any]:
        """获取经后端脱敏、去噪与重复历史消息折叠后的真实 Agent MLflow Trace 链路及运行时诊断：focus='waterfall' 看 Span 耗时瀑布与逐轮 Token/循环；focus='errors' 看报错节点；focus='span_detail' 配合 span_id 分页精读脱敏节点输入输出。"""
        return safe_eval_internal_post(
            "diagnosis-trace",
            "/api/evaluation/internal/diagnosis-trace",
            {
                "project_id": project_id,
                "run_id": run_id,
                "case_key": case_key,
                "attempt_idx": attempt_idx,
                "focus": focus,
                "span_id": span_id,
                "offset": offset,
            },
        )

    @tool
    def fetch_agent_runtime_logs(
        run_id: str,
        case_key: str = "",
        level: str = "WARN_ERROR",
        source: str = "all",
        offset: int = 0,
    ) -> dict[str, Any]:
        """获取并清理与本次评测关联的跨服务日志（eval_run_logs 执行日志 + Loki/系统结构化日志），已完成回声过滤与敏感脱敏；level 可选 WARN_ERROR 或 ALL，source 可选 all / eval_run_logs / loki。"""
        return safe_eval_internal_post(
            "diagnosis-logs",
            "/api/evaluation/internal/diagnosis-logs",
            {
                "project_id": project_id,
                "run_id": run_id,
                "case_key": case_key,
                "level": level,
                "source": source,
                "offset": offset,
            },
        )

    @tool
    def inspect_case_definition_and_capabilities(
        run_id: str, case_key: str = ""
    ) -> dict[str, Any]:
        """只读查询本场评测冻结的考题定义（turns/simulation/expectations/metrics）及目标 Graph 真实可用工具列表，用于排除考题误配与核查工具名合法性。"""
        return safe_eval_internal_post(
            "diagnosis-case-context",
            "/api/evaluation/internal/diagnosis-case-context",
            {
                "project_id": project_id,
                "run_id": run_id,
                "case_key": case_key,
            },
        )

    @tool
    def compare_eval_runs(
        baseline_run_id: str, candidate_run_id: str
    ) -> dict[str, Any]:
        """横向对比两场评测（baseline vs candidate）的退化/改善用例、7 维指标变化、TTFT P95 与成本差异。"""
        return safe_eval_internal_post(
            "diagnosis-compare",
            "/api/evaluation/internal/diagnosis-compare",
            {
                "project_id": project_id,
                "baseline_run_id": baseline_run_id,
                "candidate_run_id": candidate_run_id,
            },
        )

    @tool
    def list_suite_run_history(
        run_id_or_suite_id: str, limit: int = 10
    ) -> dict[str, Any]:
        """查看所属评测集最近 N 场历史打擂走势（版本、模型、综合分、TSR、TTFT P95、死循环率与费用）。"""
        return safe_eval_internal_post(
            "diagnosis-history",
            "/api/evaluation/internal/diagnosis-history",
            {
                "project_id": project_id,
                "run_id_or_suite_id": run_id_or_suite_id,
                "limit": limit,
            },
        )

    @tool
    def calculate(
        expression: str = "",
        expressions: list[str] | None = None,
    ) -> str | dict[str, Any]:
        """安全数学计算器：支持单条 `expression` 或批量 `expressions` 列表（一次算完多个退化幅度/百分比/均值，严禁拆多次调用），严禁心算。"""
        if expressions:
            return {"results": safe_calculate_batch(expressions)}
        return safe_calculate(expression)

    @tool
    def emit_optimization_plan(
        title: str,
        root_cause_layer: str,
        summary: str,
        action_items: list[OptimizationActionItem],
        tradeoffs: list[str] | None = None,
        verification_focus: str = "",
    ) -> dict[str, Any]:
        """生成结构化 Agent 优化方案卡（无副作用）。action_items 每项必须使用英文键 area（如 prompt/tool/rag/routing）、change（具体改动说明）和可选 diff（Before/After 示例）；请在回复末尾附上返回的 JSON 代码块以便用户一键复制改造清单。"""
        placeholder_vals = {"", "占位", "placeholder", "todo", "tbd"}
        if (
            str(title or "").strip().lower() in placeholder_vals
            or str(summary or "").strip().lower() in placeholder_vals
        ):
            return {
                "error": "请直接填写真实完整的 title 与 summary，严禁传入“占位”等草稿字段。"
            }
        plan = {
            "title": title,
            "root_cause_layer": root_cause_layer,
            "summary": summary,
            "action_items": normalize_optimization_action_items(action_items),
            "tradeoffs": list(tradeoffs or [])[:6],
            "verification_focus": verification_focus,
        }
        return {
            "optimization_plan": plan,
            "render_hint": '请在回复末尾附上 ```json {"optimization_plan": ...} ``` 代码块，以便前端渲染结构化优化行动建议卡。',
        }

    tools = [
        list_diagnosis_skills,
        read_diagnosis_skill,
        read_case_diagnosis_packet,
        read_evidence,
        analyze_run_failures,
        summarize_group_runs,
        fetch_cleaned_agent_trace,
        fetch_agent_runtime_logs,
        inspect_case_definition_and_capabilities,
        compare_eval_runs,
        list_suite_run_history,
        calculate,
        emit_optimization_plan,
    ]
    for item in tools:
        item.handle_tool_error = True
    return tools


CASE_AUDITOR_TOOL_NAMES: frozenset[str] = frozenset(
    {"read_case_diagnosis_packet", "fetch_cleaned_agent_trace"}
)


def make_case_auditor_tools(facts: Any):
    """Build strictly isolated single-case read-only tools for the case_auditor subagent."""
    return [t for t in make_tools(facts) if t.name in CASE_AUDITOR_TOOL_NAMES]

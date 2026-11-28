"""Read-only diagnostic tools, internal HMAC client, skill reader, and calculator for eval_diagnosis."""

from __future__ import annotations

import ast
import hashlib
import hmac
import json
import operator
import os
import time
from importlib.resources import files
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx
from langchain.tools import tool
from langchain_core.tools import ToolException

from runtime_service.services.eval_diagnosis.schemas import (
    OptimizationActionItem,
    normalize_optimization_action_items,
)

_SKILLS_PKG = "runtime_service.services.eval_diagnosis"

_ALLOWED_CALC_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
    ast.USub: operator.neg,
}

_ALLOWED_CALC_FUNCS = {
    "abs": abs,
    "round": lambda val, ndigits=0: round(val, int(ndigits)),
    "min": min,
    "max": max,
}


def eval_internal_post(
    purpose: str, path: str, payload: dict[str, Any]
) -> dict[str, Any]:
    """Call platform-api /api/evaluation/internal/* via HMAC signature."""
    endpoint = urlsplit(os.getenv("PLATFORM_RUNTIME_MODEL_CONFIG_URL", ""))
    secret = os.getenv("PLATFORM_RUNTIME_DELEGATION_SECRET", "")
    if not endpoint.hostname or not secret:
        raise ToolException("eval_platform_internal_unconfigured")
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    stamp = str(int(time.time()))
    sig = hmac.new(
        secret.encode(),
        b"\n".join([purpose.encode(), stamp.encode(), body]),
        hashlib.sha256,
    ).hexdigest()
    url = urlunsplit((endpoint.scheme, endpoint.netloc, path, "", ""))
    try:
        with httpx.Client(
            timeout=30, follow_redirects=False, trust_env=False
        ) as client:
            resp = client.post(
                url,
                content=body,
                headers={
                    "content-type": "application/json",
                    "x-eval-time": stamp,
                    "x-eval-signature": sig,
                },
            )
            resp.raise_for_status()
            return resp.json()
    except httpx.HTTPStatusError as exc:
        detail = _extract_http_error_detail(exc)
        msg = (
            f"HTTP {exc.response.status_code}: {detail}"
            if detail
            else f"HTTP {exc.response.status_code}"
        )
        raise ToolException(msg) from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise ToolException(f"eval_internal_unavailable:{type(exc).__name__}") from exc


def _extract_http_error_detail(exc: httpx.HTTPStatusError) -> str:
    try:
        err_body = exc.response.json()
        err_obj = err_body.get("error") if isinstance(err_body, dict) else None
        if isinstance(err_obj, dict) and err_obj.get("message"):
            return str(err_obj["message"])
        if isinstance(err_body, dict) and err_body.get("detail"):
            return str(err_body["detail"])
    except ValueError:
        return exc.response.text[:300]
    return ""


def safe_eval_internal_post(
    purpose: str, path: str, payload: dict[str, Any]
) -> dict[str, Any]:
    """Fail-soft wrapper returning structured error dict for diagnostic tools."""
    try:
        return eval_internal_post(purpose, path, payload)
    except ToolException as exc:
        return {"ok": False, "error": str(exc)}


def safe_calculate(expression: str) -> str:
    """Safely evaluate basic arithmetic expressions without eval(); raise ToolException on invalid input."""

    def _eval(node: ast.AST) -> float:
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.BinOp) and type(node.op) in _ALLOWED_CALC_OPS:
            return _ALLOWED_CALC_OPS[type(node.op)](_eval(node.left), _eval(node.right))
        if isinstance(node, ast.UnaryOp) and type(node.op) in _ALLOWED_CALC_OPS:
            return _ALLOWED_CALC_OPS[type(node.op)](_eval(node.operand))
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in _ALLOWED_CALC_FUNCS
            and not node.keywords
        ):
            fn = _ALLOWED_CALC_FUNCS[node.func.id]
            return float(fn(*(_eval(arg) for arg in node.args)))
        raise ValueError("unsupported_expression")

    try:
        tree = ast.parse(str(expression or "").strip(), mode="eval")
        return str(round(_eval(tree.body), 6))
    except (ValueError, SyntaxError, ZeroDivisionError, TypeError) as exc:
        raise ToolException(
            f"calculate_invalid_expression:{type(exc).__name__}: 仅支持四则运算、幂运算及 abs/round/min/max，不能传入变量或复杂语句。"
        ) from exc


def list_diagnosis_skill_topics() -> list[dict[str, str]]:
    """List bundled Markdown skills under `eval_diagnosis/skills/`."""
    root = Path(str(files(_SKILLS_PKG).joinpath("skills")))
    out: list[dict[str, str]] = []
    if not root.is_dir():
        return out
    for p in sorted(root.glob("*.md")):
        lines = p.read_text(encoding="utf-8").splitlines()
        first_line = lines[0].lstrip("# ").strip() if lines else p.stem
        out.append({"topic": p.stem, "title": first_line})
    return out


def read_diagnosis_skill_content(topic: str) -> str:
    """Safely read one bundled diagnosis skill Markdown file with traversal protection."""
    clean = str(topic or "").strip().removesuffix(".md")
    if not clean or "/" in clean or "\\" in clean or ".." in clean:
        raise ToolException(f"invalid_skill_topic:{topic}")
    root = Path(str(files(_SKILLS_PKG).joinpath("skills")))
    target = root / f"{clean}.md"
    if not target.is_file():
        available = ", ".join(item["topic"] for item in list_diagnosis_skill_topics())
        raise ToolException(f"skill_not_found:{clean}; available=[{available}]")
    return target.read_text(encoding="utf-8")[:12000]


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
    def calculate(expression: str) -> str:
        """安全数学计算器：用于精确核算退化幅度、Token 降幅、缓存命中率或耗时占比，严禁心算。"""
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
        read_evidence,
        analyze_run_failures,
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

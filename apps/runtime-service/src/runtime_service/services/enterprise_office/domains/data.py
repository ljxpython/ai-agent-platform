"""Data analytics vertical domain: budget burn rate, hours variance, and delay metrics."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel

from runtime_service.services.enterprise_office.domain_registry import (
    DomainSpec,
    DomainToolSpec,
)
from runtime_service.services.enterprise_office.domains._helpers import validate_args
from runtime_service.services.enterprise_office.mock_store import get_mock_store


class QueryBusinessMetricsInput(BaseModel):
    project_id: str | None = None
    department: str | None = None
    period: str | None = None


def _compute_row_metrics(row: Any) -> dict[str, Any]:
    budget_total = float(row["budget_total"] or 0.0)
    budget_spent = float(row["budget_spent"] or 0.0)
    planned_hours = float(row["planned_hours"] or 0.0)
    actual_hours = float(row["actual_hours"] or 0.0)

    burn_rate_pct = (
        round((budget_spent / budget_total) * 100, 2) if budget_total > 0 else 0.0
    )
    hours_variance = round(actual_hours - planned_hours, 2)
    hours_overrun_pct = (
        round((hours_variance / planned_hours) * 100, 2) if planned_hours > 0 else 0.0
    )
    return {
        "metric_id": row["metric_id"],
        "project_id": row["project_id"],
        "department": row["department"],
        "period": row["period"],
        "budget_total": budget_total,
        "budget_spent": budget_spent,
        "budget_burn_rate_pct": burn_rate_pct,
        "planned_hours": planned_hours,
        "actual_hours": actual_hours,
        "hours_variance": hours_variance,
        "hours_overrun_pct": hours_overrun_pct,
        "delayed_task_count": int(row["delayed_task_count"] or 0),
    }


def _to_markdown_table(items: list[dict[str, Any]]) -> str:
    if not items:
        return ""
    header = (
        "| 指标ID | 项目 | 部门 | 周期 | 预算消耗率 | 工时偏差(h) | 延期任务数 |\n"
        "| --- | --- | --- | --- | --- | --- | --- |"
    )
    rows = [
        f"| {m['metric_id']} | {m['project_id'] or '-'} | {m['department']} | {m['period']} "
        f"| {m['budget_burn_rate_pct']}% ({m['budget_spent']:.0f}/{m['budget_total']:.0f}) "
        f"| {m['hours_variance']:+.1f} ({m['hours_overrun_pct']:+.1f}%) | {m['delayed_task_count']} |"
        for m in items
    ]
    return f"{header}\n" + "\n".join(rows)


async def query_business_metrics_handler(
    args: Mapping[str, Any], context: Mapping[str, Any]
) -> dict[str, Any]:
    parsed, err = validate_args(QueryBusinessMetricsInput, args)
    if err is not None or parsed is None:
        return err or {"status": "error", "error": "invalid_args"}

    clauses: list[str] = []
    params: list[Any] = []
    if parsed.project_id:
        clauses.append("project_id = ?")
        params.append(parsed.project_id.strip())
    if parsed.department:
        clauses.append("department LIKE ?")
        params.append(f"%{parsed.department.strip()}%")
    ignored_period_note = ""
    if parsed.period:
        cleaned_period = parsed.period.strip()
        if re.search(r"\d{4}", cleaned_period):
            clauses.append("period = ?")
            params.append(cleaned_period)
        else:
            ignored_period_note = f"已忽略非标准周期词 '{cleaned_period}'（仅支持如 2026-Q4 / 2026-12），返回当前可用指标。"

    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    store = get_mock_store(context)
    with store.session() as conn:
        rows = conn.execute(
            f"""
            SELECT metric_id, project_id, department, period,
                   budget_total, budget_spent, planned_hours, actual_hours, delayed_task_count
            FROM business_metrics
            {where}
            ORDER BY period DESC, metric_id
            """,
            params,
        ).fetchall()

    metrics = [_compute_row_metrics(r) for r in rows]
    if not metrics:
        return {"status": "no_hit", "metrics": [], "summary": {}, "markdown_table": ""}

    total_budget = sum(m["budget_total"] for m in metrics)
    total_spent = sum(m["budget_spent"] for m in metrics)
    total_planned = sum(m["planned_hours"] for m in metrics)
    total_actual = sum(m["actual_hours"] for m in metrics)
    total_delayed = sum(m["delayed_task_count"] for m in metrics)
    summary = {
        "record_count": len(metrics),
        "total_budget": total_budget,
        "total_spent": total_spent,
        "overall_burn_rate_pct": round((total_spent / total_budget) * 100, 2)
        if total_budget > 0
        else 0.0,
        "total_planned_hours": total_planned,
        "total_actual_hours": total_actual,
        "total_hours_variance": round(total_actual - total_planned, 2),
        "total_delayed_tasks": total_delayed,
    }
    out = {
        "status": "ok",
        "metrics": metrics,
        "summary": summary,
        "markdown_table": _to_markdown_table(metrics),
    }
    if ignored_period_note:
        out["note"] = ignored_period_note
    return out


def build_data_domain_spec() -> DomainSpec:
    return DomainSpec(
        domain="data",
        description="经营与项目数据分析域：只读聚合预算消耗率、研发工时偏差与延期任务指标。",
        l0_utterances=(
            "查一下项目预算和工时数据",
            "研发部工时偏差统计",
            "查询经营指标数据",
        ),
        default_l0_tool="query_business_metrics",
        tools=(
            DomainToolSpec(
                name="query_business_metrics",
                domain="data",
                action_kind="read",
                description=(
                    "按 project_id / department / period 查询预算消耗率、工时偏差及统计表格；"
                    "period 仅用于明确账期（如 '2026-Q4'、'2026-12'），不确定时请留空勿传'上周'等模糊词。"
                ),
                handler=query_business_metrics_handler,
                required_args=(),
                cacheable=True,
            ),
        ),
    )

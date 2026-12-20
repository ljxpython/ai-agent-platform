"""Direct domain: Enterprise business metrics (read-only)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from runtime_service.services.enterprise_workflow_hybrid.backends.protocol import (
    DomainBackend,
)
from runtime_service.services.enterprise_workflow_hybrid.domain_registry import (
    DomainSpec,
    DomainToolSpec,
)


class QueryMetricsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    metric_topic: str = Field(min_length=1, max_length=120)


def _query_metrics(args: dict[str, Any], backend: DomainBackend) -> dict[str, Any]:
    return backend.query_business_metrics(args["metric_topic"])


def build_data_domain() -> DomainSpec:
    return DomainSpec(
        domain="data",
        description="经营预算与项目群健康度指标只读查询",
        execution_mode="direct",
        tools=(
            DomainToolSpec(
                domain="data",
                name="query_business_metrics",
                description="查询部门预算使用率、在建项目与高风险项目数",
                input_model=QueryMetricsInput,
                handler=_query_metrics,
                action_kind="read",
            ),
        ),
    )

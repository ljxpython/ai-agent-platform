"""Direct domain: Lazy LightRAG MCP knowledge retrieval with 4-state normalization."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from runtime_service.services.enterprise_workflow_hybrid.backends.protocol import (
    DomainBackend,
)
from runtime_service.services.enterprise_workflow_hybrid.domain_registry import (
    DomainSpec,
    DomainToolSpec,
)


class KnowledgeQueryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(min_length=1, max_length=500)
    mode: str = Field(default="hybrid", max_length=40)


class KnowledgeDocListInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    prefix: str = Field(default="", max_length=120)


class KnowledgeStatsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


def normalize_knowledge_result(raw: Any, tool_name: str) -> dict[str, Any]:
    """Normalize remote LightRAG responses into strict ok/no_hit/unbound/error semantics."""
    if not isinstance(raw, Mapping):
        return {
            "status": "ok" if raw else "no_hit",
            "tool_name": tool_name,
            "result": raw,
            "sources": [],
        }
    status = str(raw.get("status") or "")
    if status in {"ok", "no_hit", "unbound", "error"}:
        return dict(raw)
    sources = list(raw.get("sources") or [])
    answer = str(raw.get("answer") or raw.get("content") or "")
    inferred = "ok" if (answer or sources) else "no_hit"
    return {**dict(raw), "status": inferred, "sources": sources}


async def _run_kb(
    tool_name: str, args: dict[str, Any], backend: DomainBackend
) -> dict[str, Any]:
    raw = await backend.query_knowledge(tool_name, args)
    return normalize_knowledge_result(raw, tool_name)


def build_knowledge_domain() -> DomainSpec:
    return DomainSpec(
        domain="knowledge",
        description="企业制度与项目知识图谱检索（LightRAG MCP 按需懒加载）",
        execution_mode="direct",
        tools=(
            DomainToolSpec(
                domain="knowledge",
                name="mcp_query_project_knowledge",
                description="检索项目绑定的 LightRAG 制度与知识文档",
                input_model=KnowledgeQueryInput,
                handler=lambda a, b: _run_kb("mcp_query_project_knowledge", a, b),
                action_kind="read",
            ),
            DomainToolSpec(
                domain="knowledge",
                name="mcp_query_knowledge_graph",
                description="检索项目知识图谱实体关系",
                input_model=KnowledgeQueryInput,
                handler=lambda a, b: _run_kb("mcp_query_knowledge_graph", a, b),
                action_kind="read",
            ),
            DomainToolSpec(
                domain="knowledge",
                name="mcp_list_project_documents",
                description="列举项目知识库已索引文档列表",
                input_model=KnowledgeDocListInput,
                handler=lambda a, b: _run_kb("mcp_list_project_documents", a, b),
                action_kind="read",
            ),
            DomainToolSpec(
                domain="knowledge",
                name="mcp_get_knowledge_stats",
                description="查询项目知识库索引规模与统计状态",
                input_model=KnowledgeStatsInput,
                handler=lambda a, b: _run_kb("mcp_get_knowledge_stats", a, b),
                action_kind="read",
            ),
        ),
    )

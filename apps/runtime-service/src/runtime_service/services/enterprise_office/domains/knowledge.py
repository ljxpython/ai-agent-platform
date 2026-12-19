"""Knowledge vertical domain backed by platform LightRAG Graph MCP."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import BaseModel, Field

from runtime_service.services.enterprise_office.domain_registry import (
    DomainSpec,
    DomainToolSpec,
)
from runtime_service.services.enterprise_office.domains._helpers import validate_args
from runtime_service.tools.knowledge import KNOWLEDGE_GRAPH_TOOL, KNOWLEDGE_TOOL


class QueryProjectKnowledgeInput(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    top_k: int = Field(default=8, ge=1, le=8)
    mode: str = Field(default="mix")
    document_ids: list[str] | None = None


class QueryKnowledgeGraphInput(BaseModel):
    entity_name: str = Field(min_length=1, max_length=200)
    depth: int = Field(default=1, ge=1, le=2)
    max_nodes: int = Field(default=30, ge=1, le=30)


def _decode_raw_mcp_payload(raw: Any) -> dict[str, Any]:
    if isinstance(raw, tuple) and raw:
        raw = raw[1] if len(raw) > 1 and isinstance(raw[1], Mapping) else raw[0]
    if isinstance(raw, Mapping):
        if isinstance(raw.get("structured_content"), Mapping):
            return dict(raw["structured_content"])
        if isinstance(raw.get("structuredContent"), Mapping):
            return dict(raw["structuredContent"])
        return dict(raw)
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, Mapping) and isinstance(item.get("text"), str):
                raw = item["text"]
                break
    if isinstance(raw, str):
        text = raw.strip()
        if text:
            try:
                parsed = json.loads(text)
                if isinstance(parsed, Mapping):
                    return dict(parsed)
            except ValueError:
                return {"status": "ok", "sources": [], "raw_text": text}
    return {"status": "error", "error": "knowledge_retrieval_failed"}


def normalize_knowledge_payload(raw: Any) -> dict[str, Any]:
    """Normalize mcp_query_project_knowledge output into structured Critic evidence."""
    payload = _decode_raw_mcp_payload(raw)
    if (
        payload.get("code") == "knowledge_retrieval_failed"
        or payload.get("status") == "error"
    ):
        return {
            "status": "error",
            "sources": [],
            "error": payload.get("error")
            or payload.get("code")
            or "knowledge_retrieval_failed",
        }
    if payload.get("status") == "unbound":
        return {
            "status": "unbound",
            "sources": [],
            "message": payload.get("message") or "当前项目尚未绑定知识库。",
        }

    raw_sources = payload.get("sources")
    sources: list[dict[str, Any]] = []
    if isinstance(raw_sources, list):
        for src in raw_sources[:8]:
            if not isinstance(src, Mapping):
                continue
            item: dict[str, Any] = {
                "source_id": str(src.get("source_id") or ""),
                "document_id": str(src.get("document_id") or ""),
                "title": str(src.get("title") or ""),
                "preview": str(src.get("preview") or ""),
            }
            if isinstance(src.get("locator"), Mapping):
                item["locator"] = dict(src["locator"])
            if item["title"] or item["preview"]:
                sources.append(item)

    status = str(payload.get("status") or ("ok" if sources else "no_hit"))
    if status == "ok" and not sources:
        status = "no_hit"
    return {
        "status": status
        if status in {"ok", "no_hit", "unbound", "error"}
        else "no_hit",
        "sources": sources,
    }


def normalize_knowledge_graph_payload(raw: Any) -> dict[str, Any]:
    """Normalize mcp_query_knowledge_graph N-degree subgraph output."""
    payload = _decode_raw_mcp_payload(raw)
    if (
        payload.get("code") == "knowledge_retrieval_failed"
        or payload.get("status") == "error"
    ):
        return {
            "status": "error",
            "nodes": [],
            "edges": [],
            "error": payload.get("error")
            or payload.get("code")
            or "knowledge_retrieval_failed",
        }
    if payload.get("status") == "unbound":
        return {
            "status": "unbound",
            "nodes": [],
            "edges": [],
            "message": payload.get("message") or "当前项目尚未绑定知识库。",
        }
    nodes = [
        dict(n) for n in (payload.get("nodes") or [])[:30] if isinstance(n, Mapping)
    ]
    edges = [
        dict(e) for e in (payload.get("edges") or [])[:100] if isinstance(e, Mapping)
    ]
    status = str(payload.get("status") or ("ok" if nodes else "no_hit"))
    if status == "ok" and not nodes:
        status = "no_hit"
    return {
        "status": status
        if status in {"ok", "no_hit", "unbound", "error"}
        else "no_hit",
        "entity_name": payload.get("entity_name") or "",
        "nodes": nodes,
        "edges": edges,
    }


def _wrap_mcp_knowledge_tool(mcp_tool: Any):
    async def _handler(
        args: Mapping[str, Any], _ctx: Mapping[str, Any]
    ) -> dict[str, Any]:
        parsed, err = validate_args(QueryProjectKnowledgeInput, args)
        if err is not None or parsed is None:
            return err or {"status": "error", "sources": [], "error": "invalid_args"}
        mode = (
            parsed.mode
            if parsed.mode in {"mix", "naive", "hybrid", "local", "global"}
            else "mix"
        )
        call_args: dict[str, Any] = {
            "query": parsed.query,
            "top_k": parsed.top_k,
            "mode": mode,
        }
        if parsed.document_ids is not None:
            call_args["document_ids"] = parsed.document_ids
        raw = await mcp_tool.ainvoke(call_args)
        return normalize_knowledge_payload(raw)

    return _handler


def _wrap_mcp_graph_tool(mcp_tool: Any):
    async def _handler(
        args: Mapping[str, Any], _ctx: Mapping[str, Any]
    ) -> dict[str, Any]:
        parsed, err = validate_args(QueryKnowledgeGraphInput, args)
        if err is not None or parsed is None:
            return err or {
                "status": "error",
                "nodes": [],
                "edges": [],
                "error": "invalid_args",
            }
        call_args = {
            "entity_name": parsed.entity_name,
            "depth": parsed.depth,
            "max_nodes": parsed.max_nodes,
        }
        raw = await mcp_tool.ainvoke(call_args)
        return normalize_knowledge_graph_payload(raw)

    return _handler


async def _unbound_knowledge_handler(
    _args: Mapping[str, Any], _ctx: Mapping[str, Any]
) -> dict[str, Any]:
    return {
        "status": "unbound",
        "sources": [],
        "message": "当前项目尚未绑定 LightRAG 企业知识库 MCP。",
    }


async def _unbound_graph_handler(
    _args: Mapping[str, Any], _ctx: Mapping[str, Any]
) -> dict[str, Any]:
    return {
        "status": "unbound",
        "nodes": [],
        "edges": [],
        "message": "当前项目尚未绑定 LightRAG 知识图谱 MCP。",
    }


def build_knowledge_domain_spec(
    mcp_tools: Sequence[Any] | None = None,
) -> DomainSpec:
    """Build knowledge DomainSpec backed by LightRAG MCP tools (or unbound fail-closed stubs)."""
    by_name = {getattr(t, "name", ""): t for t in (mcp_tools or [])}
    query_tool = by_name.get(KNOWLEDGE_TOOL)
    graph_tool = by_name.get(KNOWLEDGE_GRAPH_TOOL)

    return DomainSpec(
        domain="knowledge",
        description="企业知识与规章制度检索（直连平台 LightRAG 图知识库 MCP：naive/mix 检索与子图探索）。",
        l0_utterances=(
            "查一下公司制度",
            "报销标准是什么",
            "项目变更审批规则",
            "年假怎么计算",
            "封网期请假要求",
        ),
        default_l0_tool=KNOWLEDGE_TOOL,
        tools=(
            DomainToolSpec(
                name=KNOWLEDGE_TOOL,
                domain="knowledge",
                action_kind="read",
                description=(
                    "检索当前项目绑定的 LightRAG 企业知识库（支持 naive/mix 模式，"
                    "提取 title/preview/locator 结构化依据）。"
                ),
                handler=_wrap_mcp_knowledge_tool(query_tool)
                if query_tool is not None
                else _unbound_knowledge_handler,
                required_args=("query",),
                cacheable=True,
            ),
            DomainToolSpec(
                name=KNOWLEDGE_GRAPH_TOOL,
                domain="knowledge",
                action_kind="read",
                description="按实体探索 LightRAG 知识图谱 N 度关联子图（depth<=2, max_nodes<=30）。",
                handler=_wrap_mcp_graph_tool(graph_tool)
                if graph_tool is not None
                else _unbound_graph_handler,
                required_args=("entity_name",),
                cacheable=True,
            ),
        ),
    )

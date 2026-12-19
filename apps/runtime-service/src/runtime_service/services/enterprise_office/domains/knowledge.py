"""Knowledge vertical domain backed by platform LightRAG Graph MCP."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any

from pydantic import BaseModel, Field

from runtime_service.services.enterprise_office.domain_registry import (
    DomainSpec,
    DomainToolSpec,
)
from runtime_service.services.enterprise_office.domains._helpers import validate_args
from runtime_service.tools.knowledge import (
    KNOWLEDGE_GRAPH_TOOL,
    KNOWLEDGE_LIST_DOCS_TOOL,
    KNOWLEDGE_STATS_TOOL,
    KNOWLEDGE_TOOL,
)


class QueryProjectKnowledgeInput(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    top_k: int = Field(default=8, ge=1, le=8)
    mode: str = Field(default="mix")
    document_ids: list[str] | None = None


class QueryKnowledgeGraphInput(BaseModel):
    entity_name: str = Field(min_length=1, max_length=200)
    depth: int = Field(default=1, ge=1, le=2)
    max_nodes: int = Field(default=30, ge=1, le=30)


class ListProjectKnowledgeDocsInput(BaseModel):
    limit: int = Field(default=50, ge=1, le=100)


class ProjectKnowledgeStatsInput(BaseModel):
    pass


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


def normalize_knowledge_docs_payload(raw: Any) -> dict[str, Any]:
    """Normalize mcp_list_project_knowledge_documents output safely."""
    payload = _decode_raw_mcp_payload(raw)
    if (
        payload.get("code") == "knowledge_retrieval_failed"
        or payload.get("status") == "error"
    ):
        return {
            "status": "error",
            "total": 0,
            "documents": [],
            "error": payload.get("error")
            or payload.get("code")
            or "knowledge_retrieval_failed",
        }
    if payload.get("status") == "unbound":
        return {
            "status": "unbound",
            "total": 0,
            "documents": [],
            "message": payload.get("message") or "当前项目尚未绑定知识库。",
        }
    raw_docs = payload.get("documents")
    documents: list[dict[str, Any]] = []
    if isinstance(raw_docs, list):
        for doc in raw_docs[:100]:
            if not isinstance(doc, Mapping):
                continue
            entry: dict[str, Any] = {
                "document_id": str(doc.get("document_id") or ""),
                "filename": str(doc.get("filename") or ""),
                "status": str(doc.get("status") or ""),
            }
            for opt_key in ("chunks_count", "content_length", "updated_at"):
                if doc.get(opt_key) is not None:
                    entry[opt_key] = doc[opt_key]
            if entry["document_id"] or entry["filename"]:
                documents.append(entry)
    raw_total = payload.get("total")
    total = int(raw_total) if isinstance(raw_total, int) else len(documents)
    return {
        "status": "ok",
        "total": max(total, len(documents)),
        "documents": documents,
    }


def normalize_knowledge_stats_payload(raw: Any) -> dict[str, Any]:
    """Normalize mcp_get_project_knowledge_stats output with bounded public metrics."""
    payload = _decode_raw_mcp_payload(raw)
    if (
        payload.get("code") == "knowledge_retrieval_failed"
        or payload.get("status") == "error"
    ):
        return {
            "status": "error",
            "error": payload.get("error")
            or payload.get("error_code")
            or payload.get("code")
            or "stats_collection_failed",
        }
    if payload.get("status") == "unbound":
        return {
            "status": "unbound",
            "message": payload.get("message") or "当前项目尚未绑定知识库。",
        }
    allowed_keys = (
        "project_name",
        "active_version",
        "total_documents",
        "total_entities",
        "total_relations",
        "total_chunks",
        "storage_bytes",
        "snapshot_sealed",
        "snapshot_valid",
        "updated_at",
    )
    out: dict[str, Any] = {"status": str(payload.get("status") or "ok")}
    for key in allowed_keys:
        if key in payload and payload[key] is not None:
            out[key] = payload[key]
    return out


def _wrap_mcp_list_docs_tool(mcp_tool: Any):
    async def _handler(
        args: Mapping[str, Any], _ctx: Mapping[str, Any]
    ) -> dict[str, Any]:
        parsed, err = validate_args(ListProjectKnowledgeDocsInput, args)
        if err is not None or parsed is None:
            return err or {
                "status": "error",
                "total": 0,
                "documents": [],
                "error": "invalid_args",
            }
        raw = await mcp_tool.ainvoke({"limit": parsed.limit})
        return normalize_knowledge_docs_payload(raw)

    return _handler


def _wrap_mcp_stats_tool(mcp_tool: Any):
    async def _handler(
        args: Mapping[str, Any], _ctx: Mapping[str, Any]
    ) -> dict[str, Any]:
        _, err = validate_args(ProjectKnowledgeStatsInput, args)
        if err is not None:
            return err
        raw = await mcp_tool.ainvoke({})
        return normalize_knowledge_stats_payload(raw)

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


async def _unbound_list_docs_handler(
    _args: Mapping[str, Any], _ctx: Mapping[str, Any]
) -> dict[str, Any]:
    return {
        "status": "unbound",
        "total": 0,
        "documents": [],
        "message": "当前项目尚未绑定 LightRAG 文档目录 MCP。",
    }


async def _unbound_stats_handler(
    _args: Mapping[str, Any], _ctx: Mapping[str, Any]
) -> dict[str, Any]:
    return {
        "status": "unbound",
        "message": "当前项目尚未绑定 LightRAG 知识库统计 MCP。",
    }


def _lazy_tool_handler(
    tool_name: str,
    input_model: type[BaseModel],
    resolve_tool: Callable[[str], Awaitable[Any | None]],
    wrap_fn: Callable[[Any], Callable[..., Awaitable[dict[str, Any]]]],
    unbound_fn: Callable[
        [Mapping[str, Any], Mapping[str, Any]], Awaitable[dict[str, Any]]
    ],
):
    async def _handler(
        args: Mapping[str, Any], ctx: Mapping[str, Any]
    ) -> dict[str, Any]:
        _, err = validate_args(input_model, args)
        if err is not None:
            return err
        tool = await resolve_tool(tool_name)
        if tool is None:
            return await unbound_fn(args, ctx)
        return await wrap_fn(tool)(args, ctx)

    return _handler


def build_knowledge_domain_spec(
    mcp_tools: Sequence[Any] | None = None,
    *,
    mcp_loader: Callable[[], Awaitable[Sequence[Any]]] | None = None,
) -> DomainSpec:
    """Build knowledge DomainSpec backed by LightRAG MCP tools (eager or lazy on-demand)."""
    resolve_tool: Callable[[str], Awaitable[Any | None]] | None = None
    eager_by_name: dict[str, Any] = {}
    if mcp_tools is None and mcp_loader is not None:
        lock = asyncio.Lock()
        resolved: dict[str, Any] | None = None

        async def _resolve_tool(tool_name: str) -> Any | None:
            nonlocal resolved
            if resolved is None:
                async with lock:
                    if resolved is None:
                        loaded = await mcp_loader()
                        resolved = {getattr(t, "name", ""): t for t in (loaded or [])}
            return resolved.get(tool_name)

        resolve_tool = _resolve_tool
    else:
        eager_by_name = {getattr(t, "name", ""): t for t in (mcp_tools or [])}

    def _build_handler(
        tool_name: str, input_model: type[BaseModel], wrap_fn: Any, unbound_fn: Any
    ):
        if resolve_tool is not None:
            return _lazy_tool_handler(
                tool_name, input_model, resolve_tool, wrap_fn, unbound_fn
            )
        found = eager_by_name.get(tool_name)
        return wrap_fn(found) if found is not None else unbound_fn

    kb_handler = _build_handler(
        KNOWLEDGE_TOOL,
        QueryProjectKnowledgeInput,
        _wrap_mcp_knowledge_tool,
        _unbound_knowledge_handler,
    )
    graph_handler = _build_handler(
        KNOWLEDGE_GRAPH_TOOL,
        QueryKnowledgeGraphInput,
        _wrap_mcp_graph_tool,
        _unbound_graph_handler,
    )
    list_docs_handler = _build_handler(
        KNOWLEDGE_LIST_DOCS_TOOL,
        ListProjectKnowledgeDocsInput,
        _wrap_mcp_list_docs_tool,
        _unbound_list_docs_handler,
    )
    stats_handler = _build_handler(
        KNOWLEDGE_STATS_TOOL,
        ProjectKnowledgeStatsInput,
        _wrap_mcp_stats_tool,
        _unbound_stats_handler,
    )

    return DomainSpec(
        domain="knowledge",
        description=(
            "企业知识库与规章制度查询（直连平台 LightRAG MCP："
            "制度内容检索、实体关系子图、托管文档清单与知识库统计）。"
        ),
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
                    "按问题语义检索当前项目 LightRAG 制度与知识正文片段"
                    "（仅用于内容问答，不能用来列清单或统计文档总数）。"
                ),
                handler=kb_handler,
                required_args=("query",),
                cacheable=True,
            ),
            DomainToolSpec(
                name=KNOWLEDGE_GRAPH_TOOL,
                domain="knowledge",
                action_kind="read",
                description="按实体探索 LightRAG 知识图谱 N 度关联子图（depth<=2, max_nodes<=30）。",
                handler=graph_handler,
                required_args=("entity_name",),
                cacheable=True,
            ),
            DomainToolSpec(
                name=KNOWLEDGE_LIST_DOCS_TOOL,
                domain="knowledge",
                action_kind="read",
                description=(
                    "列出当前项目知识库中已托管的文档名称、ID、解析状态与精确数量 total"
                    "（用于回答“知识库有哪些文档/共有多少份文件”，可选 limit=1..100）。"
                ),
                handler=list_docs_handler,
                required_args=(),
                cacheable=True,
            ),
            DomainToolSpec(
                name=KNOWLEDGE_STATS_TOOL,
                domain="knowledge",
                action_kind="read",
                description=(
                    "查看当前项目知识库的整体统计指标"
                    "（total_documents 文档数、total_entities 实体数、total_relations 关系数、"
                    "total_chunks 分块数、active_version 版本与存储大小，无需入参）。"
                ),
                handler=stats_handler,
                required_args=(),
                cacheable=True,
            ),
        ),
    )

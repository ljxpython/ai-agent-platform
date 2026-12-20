"""Document vertical domain: read versioned markdown docs, unified diff, HITL export."""

from __future__ import annotations

import difflib
from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, Field

from runtime_service.services.enterprise_office.domain_registry import (
    DomainSpec,
    DomainToolSpec,
)
from runtime_service.services.enterprise_office.domains._helpers import (
    next_record_id,
    utc_now_iso,
    validate_args,
)
from runtime_service.services.enterprise_office.mock_store import get_mock_store

_MAX_DOC_CHARS = 8000


class ReadOfficeDocInput(BaseModel):
    doc_id: str | None = None
    project_id: str | None = None
    version: int | None = Field(default=None, ge=1, le=999)


class DiffOfficeDocsInput(BaseModel):
    doc_id_a: str = Field(min_length=1, max_length=64)
    doc_id_b: str = Field(min_length=1, max_length=64)


class ExportOfficeDocInput(BaseModel):
    project_id: str | None = None
    title: str = Field(min_length=1, max_length=200)
    content_md: str = Field(min_length=1, max_length=24000)
    author_emp_id: str = Field(min_length=1, max_length=64)
    format: str = Field(default="markdown", min_length=1, max_length=32)


def _format_doc_row(row: Any, *, max_chars: int = _MAX_DOC_CHARS) -> dict[str, Any]:
    raw = str(row["content_md"] or "")
    truncated = len(raw) > max_chars
    return {
        "doc_id": row["doc_id"],
        "project_id": row["project_id"],
        "title": row["title"],
        "version": row["version"],
        "format": row["format"],
        "content_md": raw[:max_chars],
        "truncated": truncated,
        "author_emp_id": row["author_emp_id"],
        "updated_at": row["updated_at"],
    }


async def read_office_doc_handler(
    args: Mapping[str, Any], context: Mapping[str, Any]
) -> dict[str, Any]:
    parsed, err = validate_args(ReadOfficeDocInput, args)
    if err is not None or parsed is None:
        return err or {"status": "error", "error": "invalid_args"}

    clauses: list[str] = []
    params: list[Any] = []
    if parsed.doc_id:
        clauses.append("doc_id = ?")
        params.append(parsed.doc_id.strip())
    if parsed.project_id:
        clauses.append("project_id = ?")
        params.append(parsed.project_id.strip())
    if parsed.version is not None:
        clauses.append("version = ?")
        params.append(parsed.version)

    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    store = get_mock_store(context)
    with store.session() as conn:
        rows = conn.execute(
            f"""
            SELECT doc_id, project_id, title, version, format, content_md, author_emp_id, updated_at
            FROM office_docs
            {where}
            ORDER BY version DESC, updated_at DESC
            LIMIT 10
            """,
            params,
        ).fetchall()

    if not rows:
        return {
            "status": "no_hit",
            "doc_id": parsed.doc_id,
            "project_id": parsed.project_id,
            "version": parsed.version,
            "docs": [],
        }
    docs = [_format_doc_row(r) for r in rows]
    return {"status": "ok", "count": len(docs), "doc": docs[0], "docs": docs}


async def diff_office_docs_handler(
    args: Mapping[str, Any], context: Mapping[str, Any]
) -> dict[str, Any]:
    parsed, err = validate_args(DiffOfficeDocsInput, args)
    if err is not None or parsed is None:
        return err or {"status": "error", "error": "invalid_args"}

    store = get_mock_store(context)
    with store.session() as conn:
        doc_a = conn.execute(
            "SELECT * FROM office_docs WHERE doc_id = ?", (parsed.doc_id_a.strip(),)
        ).fetchone()
        doc_b = conn.execute(
            "SELECT * FROM office_docs WHERE doc_id = ?", (parsed.doc_id_b.strip(),)
        ).fetchone()

    missing = [
        did
        for did, row in ((parsed.doc_id_a, doc_a), (parsed.doc_id_b, doc_b))
        if row is None
    ]
    if missing:
        return {"status": "error", "error": f"unknown_doc:{missing}"}

    lines_a = str(doc_a["content_md"]).splitlines(keepends=True)
    lines_b = str(doc_b["content_md"]).splitlines(keepends=True)
    diff_lines = list(
        difflib.unified_diff(
            lines_a,
            lines_b,
            fromfile=f"{doc_a['doc_id']} (v{doc_a['version']})",
            tofile=f"{doc_b['doc_id']} (v{doc_b['version']})",
            lineterm="",
        )
    )
    added = sum(
        1 for ln in diff_lines if ln.startswith("+") and not ln.startswith("+++")
    )
    removed = sum(
        1 for ln in diff_lines if ln.startswith("-") and not ln.startswith("---")
    )
    diff_text = "\n".join(diff_lines)
    truncated = len(diff_text) > _MAX_DOC_CHARS
    return {
        "status": "ok",
        "doc_id_a": doc_a["doc_id"],
        "version_a": doc_a["version"],
        "doc_id_b": doc_b["doc_id"],
        "version_b": doc_b["version"],
        "changed": bool(added or removed),
        "added_lines": added,
        "removed_lines": removed,
        "unified_diff": diff_text[:_MAX_DOC_CHARS],
        "truncated": truncated,
    }


async def export_office_doc_handler(
    args: Mapping[str, Any], context: Mapping[str, Any]
) -> dict[str, Any]:
    parsed, err = validate_args(ExportOfficeDocInput, args)
    if err is not None or parsed is None:
        return err or {"status": "error", "error": "invalid_args"}

    store = get_mock_store(context)
    idem_key = str(context.get("idempotency_key") or "") or None

    def _write(conn):
        author = conn.execute(
            "SELECT emp_id, name FROM employees WHERE emp_id = ?",
            (parsed.author_emp_id.strip(),),
        ).fetchone()
        if author is None:
            return {
                "status": "error",
                "error": f"unknown_author:{parsed.author_emp_id}",
            }

        project_id = parsed.project_id.strip() if parsed.project_id else None
        if project_id:
            proj = conn.execute(
                "SELECT project_id FROM projects WHERE project_id = ?",
                (project_id,),
            ).fetchone()
            if proj is None:
                return {"status": "error", "error": f"unknown_project:{project_id}"}
            row_ver = conn.execute(
                "SELECT COALESCE(MAX(version), 0) AS max_ver FROM office_docs WHERE project_id = ?",
                (project_id,),
            ).fetchone()
        else:
            row_ver = conn.execute(
                "SELECT COALESCE(MAX(version), 0) AS max_ver FROM office_docs WHERE title = ?",
                (parsed.title.strip(),),
            ).fetchone()

        next_version = int(row_ver["max_ver"]) + 1
        doc_id = next_record_id("DOC")
        now = utc_now_iso()
        conn.execute(
            """
            INSERT INTO office_docs (
                doc_id, project_id, title, version, format, content_md, author_emp_id, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                doc_id,
                project_id,
                parsed.title.strip(),
                next_version,
                parsed.format.strip(),
                parsed.content_md,
                author["emp_id"],
                now,
            ),
        )
        return {
            "status": "ok",
            "doc_id": doc_id,
            "project_id": project_id,
            "title": parsed.title.strip(),
            "version": next_version,
            "format": parsed.format.strip(),
            "author_emp_id": author["emp_id"],
            "author_name": author["name"],
            "updated_at": now,
        }

    return store.run_idempotent_write(
        idempotency_key=idem_key, tool_name="export_office_doc", fn=_write
    )


def build_document_domain_spec() -> DomainSpec:
    return DomainSpec(
        domain="document",
        description="企业文档协同域：读取多版本周报/方案文档、计算结构化行级版本差异、审批后导出正式文档。",
        l0_utterances=(
            "查一下项目周报文档",
            "对比文档版本差异",
            "查看最新周报草稿",
        ),
        default_l0_tool="read_office_doc",
        tools=(
            DomainToolSpec(
                name="read_office_doc",
                domain="document",
                action_kind="read",
                description="按 doc_id / project_id / version 读取企业办公文档内容与版本号。",
                handler=read_office_doc_handler,
                required_args=(),
                cacheable=True,
            ),
            DomainToolSpec(
                name="diff_office_docs",
                domain="document",
                action_kind="read",
                description="精确对比两篇文档（doc_id_a vs doc_id_b）的行级 unified diff 与增删统计。",
                handler=diff_office_docs_handler,
                required_args=("doc_id_a", "doc_id_b"),
                cacheable=True,
            ),
            DomainToolSpec(
                name="export_office_doc",
                domain="document",
                action_kind="write",
                description="生成递增版本号并正式导出归档办公文档；归属项目文档请务必传入 project_id（需人工审批后落库）。",
                handler=export_office_doc_handler,
                required_args=("title", "content_md", "author_emp_id"),
                cacheable=False,
            ),
        ),
    )

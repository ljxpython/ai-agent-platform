"""Unit tests for Phase 2 extension domains (document & data) and 8-domain registry parity."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from runtime_service.services.enterprise_office.capabilities import (
    LOCAL_TOOL_NAMES,
    OFFICE_READ_TOOLS,
    OFFICE_WRITE_TOOLS,
)
from runtime_service.services.enterprise_office.domains import (
    build_office_domain_registry,
)
from runtime_service.services.enterprise_office.mock_store import MockOfficeStore
from runtime_service.services.enterprise_office.schemas import ALL_OFFICE_DOMAINS


def _ctx(
    tmp_path: Path, thread_id: str = "t-phase2", idem: str | None = None
) -> dict[str, Any]:
    data: dict[str, Any] = {"thread_id": thread_id, "mock_db_dir": str(tmp_path)}
    if idem:
        data["idempotency_key"] = idem
    return data


def test_full_8_domain_registry_matches_capabilities_exactly() -> None:
    registry = build_office_domain_registry()
    for domain in ALL_OFFICE_DOMAINS:
        assert registry.get_domain(domain) is not None, f"Missing domain: {domain}"

    non_kb_reads = {
        t.name
        for t in registry.list_tools()
        if t.domain != "knowledge" and t.action_kind == "read"
    }
    non_kb_writes = {
        t.name
        for t in registry.list_tools()
        if t.domain != "knowledge" and t.action_kind == "write"
    }
    assert non_kb_reads == set(OFFICE_READ_TOOLS)
    assert non_kb_writes == set(OFFICE_WRITE_TOOLS)
    assert (non_kb_reads | non_kb_writes) == set(LOCAL_TOOL_NAMES)


def test_document_domain_read_diff_and_idempotent_export(tmp_path: Path) -> None:
    reg = build_office_domain_registry()
    ctx = _ctx(tmp_path)

    # Read seeded project docs
    docs_res = asyncio.run(
        reg.get_tool("read_office_doc").handler({"project_id": "PRJ-Q4-PAY"}, ctx)
    )
    assert docs_res["status"] == "ok"
    assert docs_res["count"] == 2
    assert docs_res["doc"]["doc_id"] == "DOC-PAY-W50"
    assert docs_res["doc"]["version"] == 2

    miss = asyncio.run(
        reg.get_tool("read_office_doc").handler({"doc_id": "DOC-NONE"}, ctx)
    )
    assert miss["status"] == "no_hit"

    # Diff W49 vs W50
    diff_res = asyncio.run(
        reg.get_tool("diff_office_docs").handler(
            {"doc_id_a": "DOC-PAY-W49", "doc_id_b": "DOC-PAY-W50"}, ctx
        )
    )
    assert diff_res["status"] == "ok"
    assert diff_res["changed"] is True
    assert diff_res["added_lines"] > 0
    assert diff_res["removed_lines"] > 0
    assert "TASK-PAY-03" in diff_res["unified_diff"]

    bad_diff = asyncio.run(
        reg.get_tool("diff_office_docs").handler(
            {"doc_id_a": "DOC-PAY-W49", "doc_id_b": "DOC-BAD"}, ctx
        )
    )
    assert bad_diff["status"] == "error"

    # Export increments version -> 3 and obeys idempotency
    export_args = {
        "project_id": "PRJ-Q4-PAY",
        "title": "Q4 支付网关重构项目正式周报（W50）",
        "content_md": "# 正式周报\n- 明确标注 TASK-PAY-03 阻塞风险。",
        "author_emp_id": "EMP-1007",
    }
    exported = asyncio.run(
        reg.get_tool("export_office_doc").handler(
            export_args, _ctx(tmp_path, idem="k-doc-1")
        )
    )
    assert exported["status"] == "ok"
    assert exported["version"] == 3

    replayed = asyncio.run(
        reg.get_tool("export_office_doc").handler(
            export_args, _ctx(tmp_path, idem="k-doc-1")
        )
    )
    assert replayed["_idempotent_replay"] is True
    assert replayed["doc_id"] == exported["doc_id"]

    # Isolated thread must still only have seeded docs
    other_store = MockOfficeStore(thread_id="other-thread", base_dir=tmp_path)
    with other_store.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM office_docs").fetchone()[0] == 3


def test_data_domain_metrics_aggregation_and_markdown_table(tmp_path: Path) -> None:
    reg = build_office_domain_registry()
    ctx = _ctx(tmp_path)

    pay_metrics = asyncio.run(
        reg.get_tool("query_business_metrics").handler(
            {"project_id": "PRJ-Q4-PAY"}, ctx
        )
    )
    assert pay_metrics["status"] == "ok"
    assert pay_metrics["summary"]["record_count"] == 1
    row = pay_metrics["metrics"][0]
    assert row["budget_burn_rate_pct"] == 81.67
    assert row["hours_variance"] == 320.0
    assert "| MTR-PAY-2026Q4 |" in pay_metrics["markdown_table"]

    dept_metrics = asyncio.run(
        reg.get_tool("query_business_metrics").handler({"department": "研发中心"}, ctx)
    )
    assert dept_metrics["summary"]["record_count"] == 2
    assert dept_metrics["summary"]["total_delayed_tasks"] == 4

    vague_period = asyncio.run(
        reg.get_tool("query_business_metrics").handler(
            {"project_id": "PRJ-Q4-PAY", "period": "上周"}, ctx
        )
    )
    assert vague_period["status"] == "ok"
    assert vague_period["summary"]["record_count"] == 1
    assert "note" in vague_period

    empty = asyncio.run(
        reg.get_tool("query_business_metrics").handler({"project_id": "PRJ-NONE"}, ctx)
    )
    assert empty["status"] == "no_hit"

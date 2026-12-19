"""Unit tests for Phase 1 vertical domains (hr_admin, knowledge, meeting, project, approval, email)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from runtime_service.services.enterprise_office.capabilities import (
    OFFICE_READ_TOOLS,
    OFFICE_WRITE_TOOLS,
    PHASE1_LOCAL_TOOLS,
)
from runtime_service.services.enterprise_office.domains import (
    build_office_domain_registry,
)


class _StubMcpTool:
    def __init__(self, name: str, handler) -> None:
        self.name = name
        self.description = f"stub {name}"
        self._handler = handler
        self.calls: list[dict[str, Any]] = []

    async def ainvoke(self, args: dict[str, Any]):
        self.calls.append(dict(args))
        return await self._handler(args)


def _ctx(
    tmp_path: Path, thread_id: str = "t-domains", idem: str | None = None
) -> dict[str, Any]:
    data: dict[str, Any] = {"thread_id": thread_id, "mock_db_dir": str(tmp_path)}
    if idem:
        data["idempotency_key"] = idem
    return data


def test_registry_aligns_with_capabilities_and_enforces_denied_tools(
    tmp_path: Path,
) -> None:
    registry = build_office_domain_registry()
    tool_names = {t.name for t in registry.list_tools()}
    assert set(PHASE1_LOCAL_TOOLS) <= tool_names
    for tool in registry.list_tools():
        if tool.domain == "knowledge":
            continue
        if tool.action_kind == "read":
            assert tool.name in OFFICE_READ_TOOLS
        else:
            assert tool.name in OFFICE_WRITE_TOOLS

    filtered = build_office_domain_registry(denied_tool_names={"send_email"})
    assert filtered.get_tool("send_email") is None
    assert filtered.get_tool("search_emails") is not None


def test_hr_admin_disambiguation_balance_and_ticket(tmp_path: Path) -> None:
    reg = build_office_domain_registry()
    ctx = _ctx(tmp_path)

    # Ambiguous surname / honorific match -> Wang Qiang & Wang Min
    ambig = asyncio.run(reg.get_tool("lookup_employee").handler({"query": "王总"}, ctx))
    assert ambig["status"] == "ambiguous"
    assert ambig["ambiguous"] is True
    assert {c["name"] for c in ambig["candidates"]} == {"王强", "王敏"}

    # Exact lookup
    exact = asyncio.run(reg.get_tool("lookup_employee").handler({"query": "李明"}, ctx))
    assert exact["status"] == "ok"
    assert exact["employee"]["emp_id"] == "EMP-1001"

    # HR balance + manager + assets
    bal = asyncio.run(
        reg.get_tool("query_hr_balance_and_assets").handler({"emp_id": "EMP-1001"}, ctx)
    )
    assert bal["status"] == "ok"
    assert bal["annual_leave_days"] == 10.5
    assert bal["manager"]["emp_id"] == "EMP-1002"
    assert len(bal["assets"]) == 2

    # Ticket creation + unknown employee guard
    bad_tkt = asyncio.run(
        reg.get_tool("create_admin_ticket").handler(
            {"emp_id": "EMP-9999", "category": "it_asset_loan", "detail": "x"},
            _ctx(tmp_path, idem="k-bad"),
        )
    )
    assert bad_tkt["status"] == "error"

    tkt = asyncio.run(
        reg.get_tool("create_admin_ticket").handler(
            {
                "emp_id": "EMP-1001",
                "category": "it_asset_loan",
                "detail": "续借POS机7天",
            },
            _ctx(tmp_path, idem="k-tkt-1"),
        )
    )
    assert tkt["status"] == "ok"
    assert tkt["ticket_id"].startswith("TKT-")


def test_knowledge_domain_handles_unbound_and_mcp_normalization() -> None:
    unbound_reg = build_office_domain_registry(mcp_tools=[])
    res_unbound = asyncio.run(
        unbound_reg.get_tool("mcp_query_project_knowledge").handler(
            {"query": "报销"}, {}
        )
    )
    assert res_unbound["status"] == "unbound"

    async def _kb(args: dict[str, Any]):
        return json.dumps(
            {
                "status": "ok",
                "sources": [
                    {
                        "source_id": "s1",
                        "document_id": "kd_" + "a" * 32,
                        "chunk_id": "c1",
                        "title": "[1] 02_研发项目分级与变更管理规范.md",
                        "kind": "knowledge",
                        "preview": "S级项目关键任务阻塞>=3天必须发起项目变更审批。",
                        "truncated": False,
                        "locator": {
                            "unit": "page",
                            "start": 2,
                            "end": 2,
                            "block_type": "text",
                        },
                    }
                ],
            },
            ensure_ascii=False,
        )

    async def _kg(args: dict[str, Any]):
        return {
            "status": "ok",
            "entity_name": args["entity_name"],
            "nodes": [{"id": "n1", "label": "S级项目", "entity_type": "policy"}],
            "edges": [{"source": "n1", "target": "n2", "relation": "REQUIRES"}],
        }

    kb_stub = _StubMcpTool("mcp_query_project_knowledge", _kb)
    kg_stub = _StubMcpTool("mcp_query_knowledge_graph", _kg)
    reg = build_office_domain_registry(mcp_tools=[kb_stub, kg_stub])

    kb_out = asyncio.run(
        reg.get_tool("mcp_query_project_knowledge").handler(
            {"query": "S级项目阻塞", "mode": "mix", "top_k": 5}, {}
        )
    )
    assert kb_out["status"] == "ok"
    assert len(kb_out["sources"]) == 1
    assert "locator" in kb_out["sources"][0]
    assert kb_stub.calls[0]["mode"] == "mix"

    kg_out = asyncio.run(
        reg.get_tool("mcp_query_knowledge_graph").handler(
            {"entity_name": "PRJ-Q4-PAY", "depth": 2, "max_nodes": 20}, {}
        )
    )
    assert kg_out["status"] == "ok"
    assert kg_out["nodes"][0]["label"] == "S级项目"


def test_meeting_project_approval_email_tools(tmp_path: Path) -> None:
    reg = build_office_domain_registry()
    ctx = _ctx(tmp_path)

    # Meeting search & calendar conflict
    mtgs = asyncio.run(
        reg.get_tool("search_meetings").handler({"project_id": "PRJ-Q4-PAY"}, ctx)
    )
    assert mtgs["count"] >= 2
    assert any("可全量" in m["summary"] for m in mtgs["meetings"])

    cal_conflict = asyncio.run(
        reg.get_tool("check_calendar_conflicts").handler(
            {
                "emp_ids": ["EMP-1001", "EMP-1002"],
                "start_at": "2026-12-22T10:15:00",
                "end_at": "2026-12-22T10:45:00",
            },
            ctx,
        )
    )
    assert cal_conflict["has_conflict"] is True
    assert len(cal_conflict["conflicts"]) == 2

    cal_free = asyncio.run(
        reg.get_tool("check_calendar_conflicts").handler(
            {
                "emp_ids": ["EMP-1001", "EMP-1002"],
                "start_at": "2026-12-22T16:30:00",
                "end_at": "2026-12-22T17:30:00",
            },
            ctx,
        )
    )
    assert cal_free["has_conflict"] is False

    # Project tasks read + write
    tasks = asyncio.run(
        reg.get_tool("query_project_tasks").handler({"project_id": "PRJ-Q4-PAY"}, ctx)
    )
    assert any(
        t["task_id"] == "TASK-PAY-03" and t["delay_days"] == 3 for t in tasks["tasks"]
    )

    updated = asyncio.run(
        reg.get_tool("update_project_task").handler(
            {
                "task_id": "TASK-PAY-03",
                "status": "in_progress",
                "delay_days": 2,
                "notes": "已拿到银行受理回执",
            },
            _ctx(tmp_path, idem="k-upd-1"),
        )
    )
    assert updated["status"] == "ok"
    assert updated["new_status"] == "in_progress"

    # Approval validation + conflict-of-interest guard + submit
    val_bad = asyncio.run(
        reg.get_tool("validate_approval_payload").handler(
            {"category": "project_change", "payload": {"project_id": "PRJ-Q4-PAY"}}, ctx
        )
    )
    assert val_bad["valid"] is False
    assert "approver_emp_id" in val_bad["missing_fields"]

    coi = asyncio.run(
        reg.get_tool("submit_approval").handler(
            {
                "category": "project_change",
                "project_id": "PRJ-Q4-PAY",
                "applicant_emp_id": "EMP-1002",
                "approver_emp_id": "EMP-1002",
                "reason": "自我审批测试",
            },
            _ctx(tmp_path, idem="k-coi"),
        )
    )
    assert coi["status"] == "error"
    assert "doa_conflict_of_interest" in coi["error"]

    apr = asyncio.run(
        reg.get_tool("submit_approval").handler(
            {
                "category": "project_change",
                "project_id": "PRJ-Q4-PAY",
                "applicant_emp_id": "EMP-1001",
                "approver_emp_id": "EMP-1002",
                "reason": "TASK-PAY-03 证书阻塞达 3 天",
                "payload": {"delay_days": 3},
            },
            _ctx(tmp_path, idem="k-apr-1"),
        )
    )
    assert apr["status"] == "ok"
    assert apr["approval_id"].startswith("APR-")

    # Email recipient fabrication guard + valid send
    bad_email = asyncio.run(
        reg.get_tool("send_email").handler(
            {
                "to_emails": ["madeup@unknown.example"],
                "subject": "通知",
                "body": "测试",
            },
            _ctx(tmp_path, idem="k-eml-bad"),
        )
    )
    assert bad_email["status"] == "error"
    assert "unknown_recipient_email" in bad_email["error"]

    good_email = asyncio.run(
        reg.get_tool("send_email").handler(
            {
                "to_emails": ["zhangwei@acmecorp.example"],
                "cc_emails": ["liuyang@acmecorp.example"],
                "subject": "PRJ-Q4-PAY 变更审批提醒",
                "body": "已发起项目变更单，请复核。",
            },
            _ctx(tmp_path, idem="k-eml-ok"),
        )
    )
    assert good_email["status"] == "ok"
    sent = asyncio.run(
        reg.get_tool("search_emails").handler(
            {"folder": "sent", "keyword": "PRJ-Q4-PAY"}, ctx
        )
    )
    assert sent["count"] == 1
    sent_default_folder = asyncio.run(
        reg.get_tool("search_emails").handler(
            {"keyword": "PRJ-Q4-PAY 变更审批提醒"}, ctx
        )
    )
    assert sent_default_folder["count"] == 1
    assert sent_default_folder["emails"][0]["folder"] == "sent"

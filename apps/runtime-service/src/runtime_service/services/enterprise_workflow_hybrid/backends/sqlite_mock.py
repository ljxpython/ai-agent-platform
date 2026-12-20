"""Default thread-isolated SQLite implementation of DomainBackend."""

from __future__ import annotations

import json
import re
import sqlite3
import tempfile
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any
from uuid import uuid4

from runtime_service.services.enterprise_workflow_hybrid.mock_store import (
    open_isolated_connection,
    run_idempotent_write,
    seed_mock_store,
)

KnowledgeInvoker = Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]]


def _safe_thread_slug(thread_id: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9._-]+", "_", thread_id.strip() or "default")
    return cleaned[:80]


class SqliteMockBackend:
    """Self-contained thread-isolated SQLite backend + optional lazy MCP invoker."""

    def __init__(
        self,
        *,
        thread_id: str,
        db_path: Path | str | None = None,
        knowledge_invoker: KnowledgeInvoker | None = None,
    ) -> None:
        self.thread_id = thread_id
        if db_path is None:
            base_dir = Path(tempfile.gettempdir()) / "hybrid_workflow_mock_store"
            resolved: Path | str = base_dir / f"{_safe_thread_slug(thread_id)}.sqlite"
        else:
            resolved = db_path
        self.db_path = str(resolved)
        self.conn: sqlite3.Connection = open_isolated_connection(resolved)
        seed_mock_store(self.conn)
        self._knowledge_invoker = knowledge_invoker

    def close(self) -> None:
        self.conn.close()

    # --- hr_admin ---
    def lookup_employee(self, name_or_id: str) -> dict[str, Any]:
        needle = name_or_id.strip()
        rows = self.conn.execute(
            "SELECT emp_id, name, department, title, manager_id FROM employees WHERE emp_id = ? OR name LIKE ?",
            (needle, f"%{needle}%"),
        ).fetchall()
        matches = [dict(r) for r in rows]
        if len(matches) > 1:
            return {
                "status": "needs_clarification",
                "ambiguous": True,
                "matches": matches,
                "clarification_prompt": f"检索到 {len(matches)} 位匹配“{needle}”的员工，请确认工号。",
                "clarification_options": [
                    f"{m['emp_id']}（{m['department']} - {m['name']}）" for m in matches
                ],
            }
        if not matches:
            return {"status": "no_hit", "matches": []}
        return {"status": "ok", "employee": matches[0], "matches": matches}

    def query_hr_balance_and_assets(self, emp_id: str) -> dict[str, Any]:
        row = self.conn.execute(
            "SELECT emp_id, name, annual_leave_days, assets_json FROM employees WHERE emp_id = ?",
            (emp_id.strip(),),
        ).fetchone()
        if row is None:
            return {"status": "no_hit", "emp_id": emp_id}
        return {
            "status": "ok",
            "emp_id": row["emp_id"],
            "name": row["name"],
            "annual_leave_days": row["annual_leave_days"],
            "assets": json.loads(row["assets_json"]),
        }

    def create_admin_ticket(
        self, *, requester_emp_id: str, category: str, title: str, idempotency_key: str
    ) -> dict[str, Any]:
        def _op(c: sqlite3.Connection) -> dict[str, Any]:
            tid = f"TKT-{uuid4().hex[:8].upper()}"
            c.execute(
                "INSERT INTO admin_tickets(ticket_id, requester_emp_id, category, title, status, created_at) VALUES (?, ?, ?, ?, 'open', ?)",
                (tid, requester_emp_id, category, title, datetime.now(UTC).isoformat()),
            )
            return {
                "status": "ok",
                "ticket_id": tid,
                "title": title,
                "message": f"行政工单 {tid} 已创建",
            }

        return run_idempotent_write(
            self.conn,
            idempotency_key=idempotency_key,
            tool_name="create_admin_ticket",
            operation=_op,
        )

    # --- meeting ---
    def search_meetings(self, query: str) -> dict[str, Any]:
        tokens = [
            t.strip()
            for t in re.split(
                r"(?:\s+OR\s+|\s+AND\s+|[\s,，、]+)", query.strip(), flags=re.IGNORECASE
            )
            if t.strip() and t.strip().upper() not in {"OR", "AND"}
        ] or [query.strip()]
        all_rows = self.conn.execute(
            "SELECT meeting_id, title, start_time, end_time, participants_json, minutes FROM meetings"
        ).fetchall()
        matched = [
            {**dict(r), "participants": json.loads(r["participants_json"])}
            for r in all_rows
            if any(
                tok in f"{r['meeting_id']} {r['title']} {r['minutes']}"
                for tok in tokens
            )
        ]
        return {"status": "ok" if matched else "no_hit", "meetings": matched}

    def check_calendar_conflicts(
        self, *, start_time: str, end_time: str
    ) -> dict[str, Any]:
        rows = self.conn.execute(
            "SELECT meeting_id, title, start_time, end_time FROM meetings WHERE NOT (end_time <= ? OR start_time >= ?)",
            (start_time, end_time),
        ).fetchall()
        conflicts = [dict(r) for r in rows]
        return {
            "status": "ok",
            "has_conflict": bool(conflicts),
            "conflicts": conflicts,
            "conflict_summary": f"与 {conflicts[0]['meeting_id']}（{conflicts[0]['title']}）时间重叠"
            if conflicts
            else "",
        }

    def save_meeting_minutes(
        self, *, meeting_id: str, minutes: str, idempotency_key: str
    ) -> dict[str, Any]:
        def _op(c: sqlite3.Connection) -> dict[str, Any]:
            c.execute(
                "UPDATE meetings SET minutes = ? WHERE meeting_id = ?",
                (minutes, meeting_id),
            )
            return {
                "status": "ok",
                "meeting_id": meeting_id,
                "message": f"会议 {meeting_id} 纪要已更新",
            }

        return run_idempotent_write(
            self.conn,
            idempotency_key=idempotency_key,
            tool_name="save_meeting_minutes",
            operation=_op,
        )

    def schedule_meeting(
        self,
        *,
        title: str,
        start_time: str,
        end_time: str,
        participants: list[str],
        idempotency_key: str,
    ) -> dict[str, Any]:
        def _op(c: sqlite3.Connection) -> dict[str, Any]:
            mid = f"MTG-{uuid4().hex[:6].upper()}"
            c.execute(
                "INSERT INTO meetings(meeting_id, title, start_time, end_time, participants_json, minutes) VALUES (?, ?, ?, ?, ?, '')",
                (
                    mid,
                    title,
                    start_time,
                    end_time,
                    json.dumps(participants, ensure_ascii=False),
                ),
            )
            return {
                "status": "ok",
                "meeting_id": mid,
                "title": title,
                "message": f"已预约会议 {mid}",
            }

        return run_idempotent_write(
            self.conn,
            idempotency_key=idempotency_key,
            tool_name="schedule_meeting",
            operation=_op,
        )

    # --- email ---
    def search_emails(self, query: str) -> dict[str, Any]:
        tokens = [
            t.strip()
            for t in re.split(
                r"(?:\s+OR\s+|\s+AND\s+|[\s,，、]+)", query.strip(), flags=re.IGNORECASE
            )
            if t.strip() and t.strip().upper() not in {"OR", "AND"}
        ] or [query.strip()]
        all_rows = self.conn.execute(
            "SELECT email_id, sender, recipient, subject, body, sent_at FROM emails"
        ).fetchall()
        items = [
            dict(r)
            for r in all_rows
            if any(tok in f"{r['subject']} {r['body']} {r['sender']}" for tok in tokens)
        ]
        return {"status": "ok" if items else "no_hit", "emails": items}

    def send_email(
        self, *, to: str, subject: str, body: str, idempotency_key: str
    ) -> dict[str, Any]:
        def _op(c: sqlite3.Connection) -> dict[str, Any]:
            eid = f"EML-{uuid4().hex[:8].upper()}"
            c.execute(
                "INSERT INTO emails(email_id, sender, recipient, subject, body, sent_at) VALUES (?, 'assistant@enterprise.local', ?, ?, ?, ?)",
                (eid, to, subject, body, datetime.now(UTC).isoformat()),
            )
            return {
                "status": "ok",
                "email_id": eid,
                "to": to,
                "message": f"邮件 {eid} 已投递至 {to}",
            }

        return run_idempotent_write(
            self.conn,
            idempotency_key=idempotency_key,
            tool_name="send_email",
            operation=_op,
        )

    # --- data ---
    def query_business_metrics(self, metric_topic: str) -> dict[str, Any]:
        return {
            "status": "ok",
            "topic": metric_topic,
            "metrics": {
                "active_projects": 12,
                "high_risk_projects": 2,
                "q4_budget_utilization_pct": 81.4,
            },
        }

    # --- knowledge ---
    async def query_knowledge(
        self, tool_name: str, args: dict[str, Any]
    ) -> dict[str, Any]:
        if self._knowledge_invoker is None:
            return {
                "status": "unbound",
                "tool_name": tool_name,
                "message": "当前线程未绑定远程 LightRAG 知识库 MCP 资源。",
                "sources": [],
            }
        return await self._knowledge_invoker(tool_name, args)

    # --- compliance_approval ---
    def inspect_project_risk_profile(self, project_id: str) -> dict[str, Any]:
        row = self.conn.execute(
            "SELECT * FROM project_profiles WHERE project_id = ?", (project_id.strip(),)
        ).fetchone()
        if row is None:
            return {"status": "no_hit", "project_id": project_id}
        return {"status": "ok", **dict(row), "blocked": bool(row["blocked"])}

    def compute_budget_variance(
        self, *, project_id: str, delta_amount: float
    ) -> dict[str, Any]:
        row = self.conn.execute(
            "SELECT baseline_budget, spent_budget FROM project_profiles WHERE project_id = ?",
            (project_id.strip(),),
        ).fetchone()
        if row is None:
            return {"status": "no_hit", "project_id": project_id}
        baseline = float(row["baseline_budget"])
        spent = float(row["spent_budget"])
        projected = spent + float(delta_amount)
        variance_pct = round(
            ((delta_amount / baseline) * 100.0) if baseline > 0 else 0.0, 2
        )
        overrun_pct = round(
            (((projected - baseline) / baseline) * 100.0) if baseline > 0 else 0.0, 2
        )
        return {
            "status": "ok",
            "project_id": project_id,
            "baseline_budget": baseline,
            "spent_budget": spent,
            "delta_amount": delta_amount,
            "projected_total": projected,
            "variance_pct": variance_pct,
            "overrun_pct": overrun_pct,
        }

    def query_org_reporting_chain(self, emp_id: str) -> dict[str, Any]:
        chain: list[dict[str, Any]] = []
        cur_id: str | None = emp_id.strip()
        seen: set[str] = set()
        while cur_id and cur_id not in seen:
            seen.add(cur_id)
            row = self.conn.execute(
                "SELECT emp_id, name, department, title, manager_id FROM employees WHERE emp_id = ?",
                (cur_id,),
            ).fetchone()
            if row is None:
                break
            item = dict(row)
            chain.append(item)
            cur_id = item.get("manager_id")
        return {"status": "ok" if chain else "no_hit", "chain": chain}

    def check_employee_leave_status(
        self, *, emp_id: str, target_date: str
    ) -> dict[str, Any]:
        row = self.conn.execute(
            "SELECT emp_id, on_leave, leave_start, leave_end FROM employee_leaves WHERE emp_id = ?",
            (emp_id.strip(),),
        ).fetchone()
        if row is None:
            return {"status": "no_hit", "emp_id": emp_id, "on_leave": False}
        on_leave = bool(row["on_leave"])
        if target_date and row["leave_start"] and row["leave_end"]:
            on_leave = on_leave and (
                row["leave_start"] <= target_date <= row["leave_end"]
            )
        return {
            "status": "ok",
            "emp_id": row["emp_id"],
            "on_leave": on_leave,
            "leave_start": row["leave_start"],
            "leave_end": row["leave_end"],
        }

    def lookup_doa_delegate(self, emp_id: str) -> dict[str, Any]:
        row = self.conn.execute(
            """
            SELECT d.emp_id, d.delegate_emp_id, d.scope_note, e.name AS delegate_name, e.title AS delegate_title
            FROM doa_delegates d
            JOIN employees e ON d.delegate_emp_id = e.emp_id
            WHERE d.emp_id = ?
            """,
            (emp_id.strip(),),
        ).fetchone()
        if row is None:
            return {"status": "no_hit", "emp_id": emp_id}
        return {"status": "ok", **dict(row)}

    def query_doa_matrix_rules(
        self, *, category: str, risk_level: str, variance_pct: float
    ) -> dict[str, Any]:
        rows = self.conn.execute(
            """
            SELECT rule_id, category, min_variance_pct, risk_level, required_approver_title, mandatory_countersign_emp_id
            FROM doa_matrix_rules
            WHERE category = ? AND min_variance_pct <= ?
            ORDER BY min_variance_pct DESC
            """,
            (category, variance_pct),
        ).fetchall()
        rules = [dict(r) for r in rows]
        matched = [r for r in rules if r["risk_level"] == risk_level] or rules[:1]
        return {"status": "ok" if matched else "no_hit", "rules": matched}

    def search_special_waiver_precedents(
        self, *, category: str, risk_level: str
    ) -> dict[str, Any]:
        rows = self.conn.execute(
            "SELECT precedent_id, category, risk_level, summary, extra_requirements FROM waiver_precedents WHERE category = ? AND risk_level = ?",
            (category, risk_level),
        ).fetchall()
        return {
            "status": "ok" if rows else "no_hit",
            "precedents": [dict(r) for r in rows],
        }

    def check_compliance_blacklist(
        self, *, project_id: str, vendor_or_scope: str
    ) -> dict[str, Any]:
        rows = self.conn.execute(
            "SELECT item_id, project_id, vendor_or_scope, severity, status, note FROM compliance_blacklist WHERE project_id = ? OR vendor_or_scope LIKE ?",
            (project_id.strip(), f"%{vendor_or_scope.strip()}%"),
        ).fetchall()
        items = [dict(r) for r in rows]
        return {"status": "ok" if items else "no_hit", "items": items}

    def submit_compliance_approval(
        self,
        *,
        category: str,
        project_id: str,
        applicant_emp_id: str,
        approver_emp_id: str,
        countersign_emp_ids: list[str],
        reason: str,
        payload: dict[str, Any],
        idempotency_key: str,
    ) -> dict[str, Any]:
        def _op(c: sqlite3.Connection) -> dict[str, Any]:
            aid = f"APP-{uuid4().hex[:8].upper()}"
            c.execute(
                """
                INSERT INTO compliance_approvals(approval_id, category, project_id, applicant_emp_id, approver_emp_id, countersign_json, reason, payload_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    aid,
                    category,
                    project_id,
                    applicant_emp_id,
                    approver_emp_id,
                    json.dumps(countersign_emp_ids, ensure_ascii=False),
                    reason,
                    json.dumps(payload, ensure_ascii=False),
                    datetime.now(UTC).isoformat(),
                ),
            )
            return {
                "status": "ok",
                "approval_id": aid,
                "approver_emp_id": approver_emp_id,
                "message": f"合规审批单 {aid} 已提交",
            }

        return run_idempotent_write(
            self.conn,
            idempotency_key=idempotency_key,
            tool_name="submit_compliance_approval",
            operation=_op,
        )

    def register_risk_mitigation_plan(
        self,
        *,
        project_id: str,
        owner_emp_id: str,
        mitigation_actions: list[str],
        deadline: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        def _op(c: sqlite3.Connection) -> dict[str, Any]:
            pid = f"MIT-{uuid4().hex[:8].upper()}"
            c.execute(
                """
                INSERT INTO risk_mitigation_plans(plan_id, project_id, owner_emp_id, actions_json, deadline, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    pid,
                    project_id,
                    owner_emp_id,
                    json.dumps(mitigation_actions, ensure_ascii=False),
                    deadline,
                    datetime.now(UTC).isoformat(),
                ),
            )
            return {
                "status": "ok",
                "plan_id": pid,
                "project_id": project_id,
                "message": f"风控缓解计划 {pid} 已登记",
            }

        return run_idempotent_write(
            self.conn,
            idempotency_key=idempotency_key,
            tool_name="register_risk_mitigation_plan",
            operation=_op,
        )

    # --- contract_audit ---
    def list_contract_versions(self, contract_id: str) -> dict[str, Any]:
        rows = self.conn.execute(
            "SELECT contract_id, version, vendor_name, project_id, total_amount, change_summary FROM contract_versions WHERE contract_id = ? ORDER BY version ASC",
            (contract_id.strip(),),
        ).fetchall()
        return {
            "status": "ok" if rows else "no_hit",
            "versions": [dict(r) for r in rows],
        }

    def read_contract_section(
        self, *, contract_id: str, version: str, section_no: str
    ) -> dict[str, Any]:
        row = self.conn.execute(
            "SELECT sections_json FROM contract_versions WHERE contract_id = ? AND version = ?",
            (contract_id.strip(), version.strip()),
        ).fetchone()
        if row is None:
            return {"status": "no_hit", "contract_id": contract_id, "version": version}
        sections = json.loads(row["sections_json"])
        if section_no not in sections:
            return {
                "status": "no_hit",
                "section_no": section_no,
                "available_sections": sorted(sections.keys())[:10],
            }
        return {
            "status": "ok",
            "contract_id": contract_id,
            "version": version,
            "section_no": section_no,
            "text": sections[section_no],
        }

    def diff_contract_versions(
        self,
        *,
        contract_id: str,
        base_version: str,
        target_version: str,
        section_filter: str | None,
    ) -> dict[str, Any]:
        r1 = self.conn.execute(
            "SELECT sections_json FROM contract_versions WHERE contract_id = ? AND version = ?",
            (contract_id.strip(), base_version.strip()),
        ).fetchone()
        r2 = self.conn.execute(
            "SELECT sections_json FROM contract_versions WHERE contract_id = ? AND version = ?",
            (contract_id.strip(), target_version.strip()),
        ).fetchone()
        if r1 is None or r2 is None:
            return {"status": "no_hit", "contract_id": contract_id}
        s1: dict[str, str] = json.loads(r1["sections_json"])
        s2: dict[str, str] = json.loads(r2["sections_json"])
        diffs: list[dict[str, Any]] = []
        for sec in sorted(set(s1.keys()) | set(s2.keys())):
            if section_filter and section_filter not in sec:
                continue
            t1, t2 = s1.get(sec, ""), s2.get(sec, "")
            # Ignore pure version-label boilerplate differences where text length & meaning match
            sim = SequenceMatcher(
                None, t1.replace(base_version, ""), t2.replace(target_version, "")
            ).ratio()
            if sim < 0.99:
                diffs.append({"section_no": sec, "base_text": t1, "target_text": t2})
        return {
            "status": "ok",
            "contract_id": contract_id,
            "base_version": base_version,
            "target_version": target_version,
            "changed_count": len(diffs),
            "diffs": diffs,
        }

    def search_legal_redlines(self, topic_keywords: str) -> dict[str, Any]:
        rows = self.conn.execute("SELECT * FROM legal_redlines").fetchall()
        tokens = [
            t.strip() for t in re.split(r"[\s,，、]+", topic_keywords) if t.strip()
        ]
        matched: list[dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            haystack = f"{item['topic']} {item['rule_text']}"
            if not tokens or any(tok in haystack for tok in tokens):
                matched.append(item)
        return {"status": "ok" if matched else "no_hit", "redlines": matched}

    def query_vendor_qualification(self, vendor_name: str) -> dict[str, Any]:
        row = self.conn.execute(
            "SELECT * FROM vendor_qualifications WHERE vendor_name LIKE ?",
            (f"%{vendor_name.strip()}%",),
        ).fetchone()
        if row is None:
            return {"status": "no_hit", "vendor_name": vendor_name}
        return {"status": "ok", **dict(row), "qualified": bool(row["qualified"])}

    def check_contract_budget_cap(
        self, *, contract_id: str, total_amount: float
    ) -> dict[str, Any]:
        row = self.conn.execute(
            """
            SELECT c.project_id, p.baseline_budget
            FROM contract_versions c
            JOIN project_profiles p ON c.project_id = p.project_id
            WHERE c.contract_id = ? LIMIT 1
            """,
            (contract_id.strip(),),
        ).fetchone()
        if row is None:
            return {"status": "no_hit", "contract_id": contract_id}
        cap = float(row["baseline_budget"])
        return {
            "status": "ok",
            "contract_id": contract_id,
            "project_id": row["project_id"],
            "budget_cap": cap,
            "total_amount": total_amount,
            "within_cap": total_amount <= cap,
        }

    def export_contract_audit_memo(
        self,
        *,
        contract_id: str,
        base_version: str,
        target_version: str,
        risk_findings_md: str,
        target_folder: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        def _op(c: sqlite3.Connection) -> dict[str, Any]:
            mid = f"MEMO-{uuid4().hex[:8].upper()}"
            c.execute(
                """
                INSERT INTO contract_audit_memos(memo_id, contract_id, base_version, target_version, risk_findings_md, target_folder, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    mid,
                    contract_id,
                    base_version,
                    target_version,
                    risk_findings_md,
                    target_folder,
                    datetime.now(UTC).isoformat(),
                ),
            )
            return {
                "status": "ok",
                "memo_id": mid,
                "target_folder": target_folder,
                "message": f"合同审计备忘 {mid} 已导出至 {target_folder}",
            }

        return run_idempotent_write(
            self.conn,
            idempotency_key=idempotency_key,
            tool_name="export_contract_audit_memo",
            operation=_op,
        )

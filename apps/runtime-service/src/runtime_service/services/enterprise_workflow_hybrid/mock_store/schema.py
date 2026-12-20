"""SQLite schema and idempotent write transaction helper for hybrid mock store."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def ensure_schema(conn: sqlite3.Connection) -> None:
    """Create all domain tables and idempotency ledger in an isolated SQLite DB."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS employees (
            emp_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            department TEXT NOT NULL,
            title TEXT NOT NULL,
            manager_id TEXT,
            annual_leave_days REAL NOT NULL DEFAULT 10.0,
            assets_json TEXT NOT NULL DEFAULT '[]'
        );
        CREATE TABLE IF NOT EXISTS employee_leaves (
            emp_id TEXT PRIMARY KEY,
            on_leave INTEGER NOT NULL DEFAULT 0,
            leave_start TEXT,
            leave_end TEXT
        );
        CREATE TABLE IF NOT EXISTS doa_delegates (
            emp_id TEXT PRIMARY KEY,
            delegate_emp_id TEXT NOT NULL,
            scope_note TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS project_profiles (
            project_id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            risk_level TEXT NOT NULL,
            baseline_budget REAL NOT NULL,
            spent_budget REAL NOT NULL,
            blocked INTEGER NOT NULL DEFAULT 0,
            block_reason TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS doa_matrix_rules (
            rule_id TEXT PRIMARY KEY,
            category TEXT NOT NULL,
            min_variance_pct REAL NOT NULL,
            risk_level TEXT NOT NULL,
            required_approver_title TEXT NOT NULL,
            mandatory_countersign_emp_id TEXT
        );
        CREATE TABLE IF NOT EXISTS waiver_precedents (
            precedent_id TEXT PRIMARY KEY,
            category TEXT NOT NULL,
            risk_level TEXT NOT NULL,
            summary TEXT NOT NULL,
            extra_requirements TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS compliance_blacklist (
            item_id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            vendor_or_scope TEXT NOT NULL,
            severity TEXT NOT NULL,
            status TEXT NOT NULL,
            note TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS contract_versions (
            contract_id TEXT NOT NULL,
            version TEXT NOT NULL,
            vendor_name TEXT NOT NULL,
            project_id TEXT NOT NULL,
            total_amount REAL NOT NULL,
            change_summary TEXT NOT NULL,
            sections_json TEXT NOT NULL,
            PRIMARY KEY (contract_id, version)
        );
        CREATE TABLE IF NOT EXISTS legal_redlines (
            redline_id TEXT PRIMARY KEY,
            topic TEXT NOT NULL,
            rule_text TEXT NOT NULL,
            min_liability_cap REAL
        );
        CREATE TABLE IF NOT EXISTS vendor_qualifications (
            vendor_name TEXT PRIMARY KEY,
            rating TEXT NOT NULL,
            qualified INTEGER NOT NULL DEFAULT 1,
            note TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS meetings (
            meeting_id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            start_time TEXT NOT NULL,
            end_time TEXT NOT NULL,
            participants_json TEXT NOT NULL,
            minutes TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS emails (
            email_id TEXT PRIMARY KEY,
            sender TEXT NOT NULL,
            recipient TEXT NOT NULL,
            subject TEXT NOT NULL,
            body TEXT NOT NULL,
            sent_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS admin_tickets (
            ticket_id TEXT PRIMARY KEY,
            requester_emp_id TEXT NOT NULL,
            category TEXT NOT NULL,
            title TEXT NOT NULL,
            status TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS compliance_approvals (
            approval_id TEXT PRIMARY KEY,
            category TEXT NOT NULL,
            project_id TEXT NOT NULL,
            applicant_emp_id TEXT NOT NULL,
            approver_emp_id TEXT NOT NULL,
            countersign_json TEXT NOT NULL,
            reason TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS risk_mitigation_plans (
            plan_id TEXT PRIMARY KEY,
            project_id TEXT NOT NULL,
            owner_emp_id TEXT NOT NULL,
            actions_json TEXT NOT NULL,
            deadline TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS contract_audit_memos (
            memo_id TEXT PRIMARY KEY,
            contract_id TEXT NOT NULL,
            base_version TEXT NOT NULL,
            target_version TEXT NOT NULL,
            risk_findings_md TEXT NOT NULL,
            target_folder TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS idempotency_ledger (
            idempotency_key TEXT PRIMARY KEY,
            tool_name TEXT NOT NULL,
            result_json TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        """
    )
    conn.commit()


def open_isolated_connection(db_path: Path | str) -> sqlite3.Connection:
    """Open thread-isolated SQLite connection (WAL enabled for file databases)."""
    path_str = str(db_path)
    if path_str != ":memory:":
        Path(path_str).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path_str, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    if path_str != ":memory:":
        conn.execute("PRAGMA journal_mode=WAL")
    ensure_schema(conn)
    return conn


def run_idempotent_write(
    conn: sqlite3.Connection,
    *,
    idempotency_key: str,
    tool_name: str,
    operation: Callable[[sqlite3.Connection], dict[str, Any]],
) -> dict[str, Any]:
    """Execute write callback inside one SQLite transaction guarding against replay."""
    if idempotency_key:
        row = conn.execute(
            "SELECT result_json FROM idempotency_ledger WHERE idempotency_key = ?",
            (idempotency_key,),
        ).fetchone()
        if row is not None:
            cached = json.loads(str(row["result_json"]))
            cached["idempotent_replay"] = True
            return cached

    with conn:
        result = operation(conn)
        if idempotency_key:
            conn.execute(
                """
                INSERT INTO idempotency_ledger(idempotency_key, tool_name, result_json, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (
                    idempotency_key,
                    tool_name,
                    json.dumps(result, ensure_ascii=False, default=str),
                    datetime.now(UTC).isoformat(),
                ),
            )
    return result

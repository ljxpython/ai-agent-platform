"""Thread-isolated SQLite engine and idempotent write transaction helper."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import tempfile
import threading
from collections.abc import Callable, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from runtime_service.services.enterprise_office.mock_store.seed import seed_database

_SAFE_THREAD_RE = re.compile(r"[^A-Za-z0-9_.-]+")

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS _store_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS employees (
    emp_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    email TEXT NOT NULL,
    department TEXT NOT NULL,
    role_title TEXT NOT NULL,
    manager_emp_id TEXT,
    annual_leave_days REAL NOT NULL,
    assets_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS meetings (
    meeting_id TEXT PRIMARY KEY,
    project_id TEXT,
    title TEXT NOT NULL,
    meeting_date TEXT NOT NULL,
    attendees_json TEXT NOT NULL,
    summary TEXT NOT NULL,
    transcript_excerpt TEXT NOT NULL,
    action_items_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS calendar_events (
    event_id TEXT PRIMARY KEY,
    emp_id TEXT NOT NULL,
    title TEXT NOT NULL,
    start_at TEXT NOT NULL,
    end_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS projects (
    project_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    owner_emp_id TEXT NOT NULL,
    status TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS project_tasks (
    task_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    title TEXT NOT NULL,
    assignee_emp_id TEXT NOT NULL,
    status TEXT NOT NULL,
    delay_days INTEGER NOT NULL DEFAULT 0,
    notes TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS approval_requests (
    approval_id TEXT PRIMARY KEY,
    project_id TEXT,
    applicant_emp_id TEXT NOT NULL,
    approver_emp_id TEXT NOT NULL,
    category TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS emails (
    email_id TEXT PRIMARY KEY,
    folder TEXT NOT NULL,
    sender_email TEXT NOT NULL,
    recipients_json TEXT NOT NULL,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    sent_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS admin_tickets (
    ticket_id TEXT PRIMARY KEY,
    emp_id TEXT NOT NULL,
    category TEXT NOT NULL,
    detail TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS action_executions (
    thread_id TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    tool_name TEXT NOT NULL,
    result_json TEXT NOT NULL,
    executed_at TEXT NOT NULL,
    PRIMARY KEY (thread_id, idempotency_key)
);

CREATE TABLE IF NOT EXISTS office_docs (
    doc_id TEXT PRIMARY KEY,
    project_id TEXT,
    title TEXT NOT NULL,
    version INTEGER NOT NULL,
    format TEXT NOT NULL,
    content_md TEXT NOT NULL,
    author_emp_id TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS business_metrics (
    metric_id TEXT PRIMARY KEY,
    project_id TEXT,
    department TEXT NOT NULL,
    period TEXT NOT NULL,
    budget_total REAL NOT NULL,
    budget_spent REAL NOT NULL,
    planned_hours REAL NOT NULL,
    actual_hours REAL NOT NULL,
    delayed_task_count INTEGER NOT NULL DEFAULT 0
);
"""


def resolve_mock_db_dir(context: Mapping[str, Any] | None = None) -> Path:
    """Resolve storage directory from context -> env -> OS temp directory."""
    if context and context.get("mock_db_dir"):
        return Path(str(context["mock_db_dir"]))
    env_dir = os.environ.get("ENTERPRISE_OFFICE_MOCK_DB_DIR", "").strip()
    if env_dir:
        return Path(env_dir)
    return Path(tempfile.gettempdir()) / "enterprise_office_mock_db"


def _thread_db_filename(thread_id: str) -> str:
    cleaned = thread_id.strip() or "default"
    prefix = _SAFE_THREAD_RE.sub("_", cleaned)[:48].strip("_.") or "thread"
    digest = hashlib.sha256(cleaned.encode("utf-8")).hexdigest()[:12]
    return f"{prefix}-{digest}.sqlite3"


class MockOfficeStore:
    """SQLite store backed by one isolated database file per thread_id."""

    def __init__(
        self, *, thread_id: str = "default", base_dir: Path | str | None = None
    ) -> None:
        self.thread_id = str(thread_id or "default")
        self.base_dir = (
            Path(base_dir) if base_dir is not None else resolve_mock_db_dir()
        )
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.base_dir / _thread_db_filename(self.thread_id)
        self._lock = threading.RLock()
        self._initialized = False

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _ensure_initialized(self) -> None:
        if self._initialized:
            return
        with self._lock:
            if self._initialized:
                return
            conn = self._connect()
            try:
                conn.executescript(_SCHEMA_SQL)
                seed_database(conn)
            finally:
                conn.close()
            self._initialized = True

    @contextmanager
    def session(self):
        """Yield an initialized SQLite connection guarded by an instance RLock."""
        self._ensure_initialized()
        with self._lock:
            conn = self._connect()
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def run_idempotent_write(
        self,
        *,
        idempotency_key: str | None,
        tool_name: str,
        fn: Callable[[sqlite3.Connection], dict[str, Any]],
    ) -> dict[str, Any]:
        """Execute a mutating SQLite operation once per (thread_id, idempotency_key)."""
        with self.session() as conn:
            if idempotency_key:
                existing = conn.execute(
                    """
                    SELECT result_json FROM action_executions
                    WHERE thread_id = ? AND idempotency_key = ?
                    """,
                    (self.thread_id, idempotency_key),
                ).fetchone()
                if existing is not None:
                    cached = json.loads(existing["result_json"])
                    if isinstance(cached, dict):
                        cached["_idempotent_replay"] = True
                        return cached

            result = fn(conn)
            if idempotency_key and result.get("status") != "error":
                now = datetime.now(UTC).isoformat()
                conn.execute(
                    """
                    INSERT OR IGNORE INTO action_executions (
                        thread_id, idempotency_key, tool_name, result_json, executed_at
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        self.thread_id,
                        idempotency_key,
                        tool_name,
                        json.dumps(result, ensure_ascii=False),
                        now,
                    ),
                )
            return result


def get_mock_store(context: Mapping[str, Any] | None = None) -> MockOfficeStore:
    """Create a thread-scoped MockOfficeStore from tool execution context."""
    ctx = context or {}
    thread_id = str(ctx.get("thread_id") or "default-thread")
    base_dir = resolve_mock_db_dir(ctx)
    return MockOfficeStore(thread_id=thread_id, base_dir=base_dir)

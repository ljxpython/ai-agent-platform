"""Tests for thread-isolated MockOfficeStore, seed data, idempotency, and policy fixtures."""

from __future__ import annotations

from pathlib import Path

from runtime_service.services.enterprise_office.mock_store import (
    POLICY_DOC_TITLES,
    MockOfficeStore,
)


def _fixtures_dir() -> Path:
    import runtime_service.services.enterprise_office as pkg

    return Path(pkg.__file__).resolve().parent / "fixtures" / "enterprise_policies"


def test_mock_store_isolates_threads_and_prevents_double_seeding(
    tmp_path: Path,
) -> None:
    store_a = MockOfficeStore(thread_id="thread-alpha", base_dir=tmp_path)
    store_b = MockOfficeStore(thread_id="thread-beta", base_dir=tmp_path)

    with store_a.session() as conn:
        conn.execute(
            "UPDATE project_tasks SET status = 'done', delay_days = 0 WHERE task_id = 'TASK-PAY-03'"
        )
        row_a = conn.execute(
            "SELECT status, delay_days FROM project_tasks WHERE task_id = 'TASK-PAY-03'"
        ).fetchone()
        assert row_a["status"] == "done"
        assert row_a["delay_days"] == 0

    with store_b.session() as conn:
        row_b = conn.execute(
            "SELECT status, delay_days FROM project_tasks WHERE task_id = 'TASK-PAY-03'"
        ).fetchone()
        assert row_b["status"] == "blocked"
        assert row_b["delay_days"] == 3

    reopened_a = MockOfficeStore(thread_id="thread-alpha", base_dir=tmp_path)
    with reopened_a.session() as conn:
        row_reopened = conn.execute(
            "SELECT status FROM project_tasks WHERE task_id = 'TASK-PAY-03'"
        ).fetchone()
        assert row_reopened["status"] == "done"
        assert conn.execute("SELECT COUNT(*) FROM employees").fetchone()[0] == 7


def test_seed_contains_conflict_and_disambiguation_data(tmp_path: Path) -> None:
    store = MockOfficeStore(thread_id="seed-check", base_dir=tmp_path)
    with store.session() as conn:
        wangs = conn.execute(
            "SELECT emp_id, name, role_title FROM employees WHERE name LIKE '王%'"
        ).fetchall()
        assert len(wangs) == 2
        assert {r["name"] for r in wangs} == {"王强", "王敏"}

        meeting = conn.execute(
            "SELECT summary FROM meetings WHERE meeting_id = 'MTG-20261212-PAY'"
        ).fetchone()
        task = conn.execute(
            "SELECT status, delay_days FROM project_tasks WHERE task_id = 'TASK-PAY-03'"
        ).fetchone()
        assert "可全量" in meeting["summary"]
        assert task["status"] == "blocked"
        assert task["delay_days"] == 3


def test_idempotent_write_survives_store_reinstantiation(tmp_path: Path) -> None:
    calls = 0

    def _insert(conn):
        nonlocal calls
        calls += 1
        conn.execute(
            """
            INSERT INTO admin_tickets (ticket_id, emp_id, category, detail, status, created_at)
            VALUES ('TKT-NEW-1', 'EMP-1001', 'it_asset_loan', '测试设备', 'open', '2026-12-19T00:00:00')
            """
        )
        return {"status": "ok", "ticket_id": "TKT-NEW-1"}

    store1 = MockOfficeStore(thread_id="thread-idem", base_dir=tmp_path)
    first = store1.run_idempotent_write(
        idempotency_key="idem-key-1", tool_name="create_admin_ticket", fn=_insert
    )
    assert first["status"] == "ok"
    assert first.get("_idempotent_replay") is None
    assert calls == 1

    # Simulate process restart / new store instance for the same thread_id
    store2 = MockOfficeStore(thread_id="thread-idem", base_dir=tmp_path)
    second = store2.run_idempotent_write(
        idempotency_key="idem-key-1", tool_name="create_admin_ticket", fn=_insert
    )
    assert second["ticket_id"] == "TKT-NEW-1"
    assert second["_idempotent_replay"] is True
    assert calls == 1


def test_policy_fixtures_exist_with_substantial_cross_referenced_content() -> None:
    fixtures_dir = _fixtures_dir()
    total_chars = 0
    for title in POLICY_DOC_TITLES:
        path = fixtures_dir / title
        assert path.is_file(), f"Missing policy fixture: {title}"
        text = path.read_text(encoding="utf-8")
        assert "/Users/" not in text and "/home/" not in text
        total_chars += len(text)
    assert total_chars >= 12000

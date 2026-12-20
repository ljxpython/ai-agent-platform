"""Meeting & Calendar vertical domain: minutes search, conflict detection, HITL scheduling."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, Field

from runtime_service.services.enterprise_office.domain_registry import (
    DomainSpec,
    DomainToolSpec,
)
from runtime_service.services.enterprise_office.domains._helpers import (
    decode_json_list,
    next_record_id,
    utc_now_iso,
    validate_args,
)
from runtime_service.services.enterprise_office.mock_store import get_mock_store


class SearchMeetingsInput(BaseModel):
    project_id: str | None = None
    keyword: str | None = None
    limit: int = Field(default=5, ge=1, le=20)


class CheckCalendarConflictsInput(BaseModel):
    emp_ids: list[str] = Field(min_length=1, max_length=20)
    start_at: str = Field(min_length=8, max_length=40)
    end_at: str = Field(min_length=8, max_length=40)


class SaveMeetingMinutesInput(BaseModel):
    project_id: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=1, max_length=200)
    summary: str = Field(min_length=1, max_length=4000)
    attendees: list[str] = Field(default_factory=list, max_length=30)
    action_items: list[str] = Field(default_factory=list, max_length=30)


class ScheduleMeetingInput(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    attendee_emp_ids: list[str] = Field(min_length=1, max_length=20)
    start_at: str = Field(min_length=8, max_length=40)
    end_at: str = Field(min_length=8, max_length=40)


async def search_meetings_handler(
    args: Mapping[str, Any], context: Mapping[str, Any]
) -> dict[str, Any]:
    parsed, err = validate_args(SearchMeetingsInput, args)
    if err is not None or parsed is None:
        return err or {"status": "error", "error": "invalid_args"}

    clauses: list[str] = []
    params: list[Any] = []
    if parsed.project_id:
        clauses.append("project_id = ?")
        params.append(parsed.project_id.strip())
    if parsed.keyword:
        kw = f"%{parsed.keyword.strip()}%"
        clauses.append("(title LIKE ? OR summary LIKE ? OR transcript_excerpt LIKE ?)")
        params.extend([kw, kw, kw])

    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    sql = (
        "SELECT meeting_id, project_id, title, meeting_date, attendees_json, "
        "summary, transcript_excerpt, action_items_json "
        f"FROM meetings {where} ORDER BY meeting_date DESC LIMIT ?"
    )
    params.append(parsed.limit)

    store = get_mock_store(context)
    with store.session() as conn:
        rows = conn.execute(sql, params).fetchall()

    meetings = [
        {
            "meeting_id": r["meeting_id"],
            "project_id": r["project_id"],
            "title": r["title"],
            "meeting_date": r["meeting_date"],
            "attendees": decode_json_list(r["attendees_json"]),
            "summary": r["summary"],
            "transcript_excerpt": r["transcript_excerpt"],
            "action_items": decode_json_list(r["action_items_json"]),
        }
        for r in rows
    ]
    return {"status": "ok", "count": len(meetings), "meetings": meetings}


async def check_calendar_conflicts_handler(
    args: Mapping[str, Any], context: Mapping[str, Any]
) -> dict[str, Any]:
    parsed, err = validate_args(CheckCalendarConflictsInput, args)
    if err is not None or parsed is None:
        return err or {"status": "error", "error": "invalid_args"}

    if parsed.start_at >= parsed.end_at:
        return {
            "status": "error",
            "error": "invalid_time_range: start_at must be earlier than end_at",
        }

    emp_ids = [e.strip() for e in parsed.emp_ids if e.strip()]
    placeholders = ",".join("?" for _ in emp_ids)
    store = get_mock_store(context)
    with store.session() as conn:
        rows = conn.execute(
            f"""
            SELECT c.event_id, c.emp_id, e.name AS emp_name, c.title, c.start_at, c.end_at
            FROM calendar_events c
            LEFT JOIN employees e ON e.emp_id = c.emp_id
            WHERE c.emp_id IN ({placeholders})
              AND c.start_at < ?
              AND c.end_at > ?
            ORDER BY c.start_at
            """,
            (*emp_ids, parsed.end_at, parsed.start_at),
        ).fetchall()

    conflicts = [dict(r) for r in rows]
    return {
        "status": "ok",
        "checked_emp_ids": emp_ids,
        "start_at": parsed.start_at,
        "end_at": parsed.end_at,
        "has_conflict": bool(conflicts),
        "conflicts": conflicts,
    }


async def save_meeting_minutes_handler(
    args: Mapping[str, Any], context: Mapping[str, Any]
) -> dict[str, Any]:
    parsed, err = validate_args(SaveMeetingMinutesInput, args)
    if err is not None or parsed is None:
        return err or {"status": "error", "error": "invalid_args"}

    store = get_mock_store(context)
    idem_key = str(context.get("idempotency_key") or "") or None

    def _write(conn):
        proj = conn.execute(
            "SELECT project_id FROM projects WHERE project_id = ?",
            (parsed.project_id.strip(),),
        ).fetchone()
        if proj is None:
            return {"status": "error", "error": f"unknown_project:{parsed.project_id}"}
        meeting_id = next_record_id("MTG")
        now = utc_now_iso()
        attendees = [str(a).strip() for a in parsed.attendees if str(a).strip()]
        conn.execute(
            """
            INSERT INTO meetings (
                meeting_id, project_id, title, meeting_date,
                attendees_json, summary, transcript_excerpt, action_items_json
            ) VALUES (?, ?, ?, ?, ?, ?, '', ?)
            """,
            (
                meeting_id,
                proj["project_id"],
                parsed.title.strip(),
                now[:16].replace("T", " "),
                json.dumps(attendees, ensure_ascii=False),
                parsed.summary.strip(),
                json.dumps(parsed.action_items, ensure_ascii=False),
            ),
        )
        return {
            "status": "ok",
            "meeting_id": meeting_id,
            "project_id": proj["project_id"],
            "title": parsed.title.strip(),
            "attendees": attendees,
            "action_items": list(parsed.action_items),
        }

    return store.run_idempotent_write(
        idempotency_key=idem_key, tool_name="save_meeting_minutes", fn=_write
    )


async def schedule_meeting_handler(
    args: Mapping[str, Any], context: Mapping[str, Any]
) -> dict[str, Any]:
    parsed, err = validate_args(ScheduleMeetingInput, args)
    if err is not None or parsed is None:
        return err or {"status": "error", "error": "invalid_args"}

    if parsed.start_at >= parsed.end_at:
        return {
            "status": "error",
            "error": "invalid_time_range: start_at must be earlier than end_at",
        }

    store = get_mock_store(context)
    idem_key = str(context.get("idempotency_key") or "") or None

    def _write(conn):
        attendees = [e.strip() for e in parsed.attendee_emp_ids if e.strip()]
        placeholders = ",".join("?" for _ in attendees)
        found = {
            r["emp_id"]
            for r in conn.execute(
                f"SELECT emp_id FROM employees WHERE emp_id IN ({placeholders})",
                attendees,
            ).fetchall()
        }
        missing = [e for e in attendees if e not in found]
        if missing:
            return {"status": "error", "error": f"unknown_attendees:{missing}"}

        created_events: list[dict[str, Any]] = []
        for emp_id in attendees:
            event_id = next_record_id("EVT")
            conn.execute(
                """
                INSERT INTO calendar_events (event_id, emp_id, title, start_at, end_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    event_id,
                    emp_id,
                    parsed.title.strip(),
                    parsed.start_at,
                    parsed.end_at,
                ),
            )
            created_events.append({"event_id": event_id, "emp_id": emp_id})
        return {
            "status": "ok",
            "title": parsed.title.strip(),
            "start_at": parsed.start_at,
            "end_at": parsed.end_at,
            "events": created_events,
        }

    return store.run_idempotent_write(
        idempotency_key=idem_key, tool_name="schedule_meeting", fn=_write
    )


def build_meeting_domain_spec() -> DomainSpec:
    return DomainSpec(
        domain="meeting",
        description="会议与日程域：历史纪要检索、参会人日程冲突核查、纪要归档及会议预约。",
        l0_utterances=(
            "查一下上周会议纪要",
            "查一下会议纪要",
            "看看日程有没有冲突",
        ),
        default_l0_tool="search_meetings",
        tools=(
            DomainToolSpec(
                name="search_meetings",
                domain="meeting",
                action_kind="read",
                description="按 project_id 或关键词检索会议纪要与转写摘要。",
                handler=search_meetings_handler,
                required_args=(),
                cacheable=True,
            ),
            DomainToolSpec(
                name="check_calendar_conflicts",
                domain="meeting",
                action_kind="read",
                description="检查指定 emp_ids 列表在 [start_at, end_at) 时段是否存在日程重叠冲突。",
                handler=check_calendar_conflicts_handler,
                required_args=("emp_ids", "start_at", "end_at"),
                cacheable=True,
            ),
            DomainToolSpec(
                name="save_meeting_minutes",
                domain="meeting",
                action_kind="write",
                description="保存结构化会议纪要、参会人列表 attendees 与待办行动项 action_items（需人工审批后落库）。",
                handler=save_meeting_minutes_handler,
                required_args=("project_id", "title", "summary"),
                cacheable=False,
            ),
            DomainToolSpec(
                name="schedule_meeting",
                domain="meeting",
                action_kind="write",
                description="为参会人预约会议日程（需人工审批后写入日历）。",
                handler=schedule_meeting_handler,
                required_args=("title", "attendee_emp_ids", "start_at", "end_at"),
                cacheable=False,
            ),
        ),
    )

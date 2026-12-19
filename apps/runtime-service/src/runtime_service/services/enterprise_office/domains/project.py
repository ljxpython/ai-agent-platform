"""Project WBS ledger domain: query project task delays/blocks and update task status under HITL."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal

from pydantic import BaseModel, Field

from runtime_service.services.enterprise_office.domain_registry import (
    DomainSpec,
    DomainToolSpec,
)
from runtime_service.services.enterprise_office.domains._helpers import (
    utc_now_iso,
    validate_args,
)
from runtime_service.services.enterprise_office.mock_store import get_mock_store


class QueryProjectTasksInput(BaseModel):
    project_id: str | None = None
    status: Literal["todo", "in_progress", "blocked", "done"] | None = None
    min_delay_days: int | None = Field(default=None, ge=0, le=365)


class UpdateProjectTaskInput(BaseModel):
    task_id: str = Field(min_length=1, max_length=64)
    status: Literal["todo", "in_progress", "blocked", "done"]
    delay_days: int | None = Field(default=None, ge=0, le=365)
    notes: str | None = Field(default=None, max_length=1000)


async def query_project_tasks_handler(
    args: Mapping[str, Any], context: Mapping[str, Any]
) -> dict[str, Any]:
    parsed, err = validate_args(QueryProjectTasksInput, args)
    if err is not None or parsed is None:
        return err or {"status": "error", "error": "invalid_args"}

    clauses: list[str] = []
    params: list[Any] = []
    if parsed.project_id:
        clauses.append("t.project_id = ?")
        params.append(parsed.project_id.strip())
    if parsed.status:
        clauses.append("t.status = ?")
        params.append(parsed.status)
    if parsed.min_delay_days is not None:
        clauses.append("t.delay_days >= ?")
        params.append(parsed.min_delay_days)

    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    store = get_mock_store(context)
    with store.session() as conn:
        task_rows = conn.execute(
            f"""
            SELECT t.task_id, t.project_id, p.name AS project_name, p.status AS project_status,
                   p.owner_emp_id AS project_owner_emp_id,
                   t.title, t.assignee_emp_id, e.name AS assignee_name,
                   t.status, t.delay_days, t.notes, t.updated_at
            FROM project_tasks t
            JOIN projects p ON p.project_id = t.project_id
            LEFT JOIN employees e ON e.emp_id = t.assignee_emp_id
            {where}
            ORDER BY t.project_id, t.task_id
            """,
            params,
        ).fetchall()

        proj_clause = "WHERE project_id = ?" if parsed.project_id else ""
        proj_params = [parsed.project_id.strip()] if parsed.project_id else []
        project_rows = conn.execute(
            f"SELECT project_id, name, owner_emp_id, status FROM projects {proj_clause} ORDER BY project_id",
            proj_params,
        ).fetchall()

    tasks = [dict(r) for r in task_rows]
    projects = [dict(r) for r in project_rows]
    return {
        "status": "ok",
        "projects": projects,
        "count": len(tasks),
        "tasks": tasks,
    }


async def update_project_task_handler(
    args: Mapping[str, Any], context: Mapping[str, Any]
) -> dict[str, Any]:
    parsed, err = validate_args(UpdateProjectTaskInput, args)
    if err is not None or parsed is None:
        return err or {"status": "error", "error": "invalid_args"}

    store = get_mock_store(context)
    idem_key = str(context.get("idempotency_key") or "") or None

    def _write(conn):
        existing = conn.execute(
            "SELECT task_id, project_id, delay_days, notes FROM project_tasks WHERE task_id = ?",
            (parsed.task_id.strip(),),
        ).fetchone()
        if existing is None:
            return {"status": "error", "error": f"unknown_task:{parsed.task_id}"}

        new_delay = (
            existing["delay_days"] if parsed.delay_days is None else parsed.delay_days
        )
        new_notes = existing["notes"] if parsed.notes is None else parsed.notes.strip()
        now = utc_now_iso()
        conn.execute(
            """
            UPDATE project_tasks
            SET status = ?, delay_days = ?, notes = ?, updated_at = ?
            WHERE task_id = ?
            """,
            (parsed.status, new_delay, new_notes, now, existing["task_id"]),
        )
        return {
            "status": "ok",
            "task_id": existing["task_id"],
            "project_id": existing["project_id"],
            "new_status": parsed.status,
            "delay_days": new_delay,
            "notes": new_notes,
            "updated_at": now,
        }

    return store.run_idempotent_write(
        idempotency_key=idem_key, tool_name="update_project_task", fn=_write
    )


def build_project_domain_spec() -> DomainSpec:
    return DomainSpec(
        domain="project",
        description="项目与任务台账域：查询 WBS 任务真实状态/阻塞延误天数，以及受控更新任务台账。",
        l0_utterances=(
            "查一下项目进度",
            "看看有哪些阻塞任务",
            "项目任务延期情况",
        ),
        default_l0_tool="query_project_tasks",
        tools=(
            DomainToolSpec(
                name="query_project_tasks",
                domain="project",
                action_kind="read",
                description="查询项目台账、灯色与 WBS 任务状态、阻塞原因及 delay_days。",
                handler=query_project_tasks_handler,
                required_args=(),
                cacheable=True,
            ),
            DomainToolSpec(
                name="update_project_task",
                domain="project",
                action_kind="write",
                description="更新任务台账状态、延误天数与备注说明（需人工审批后落库）。",
                handler=update_project_task_handler,
                required_args=("task_id", "status"),
                cacheable=False,
            ),
        ),
    )

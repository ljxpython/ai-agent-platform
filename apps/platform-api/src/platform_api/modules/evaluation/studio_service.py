"""Sync SQLAlchemy control-plane service for native evaluation studio."""

from __future__ import annotations

import copy
import hashlib
import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import delete, or_, select

from platform_api.core.db import session_scope
from platform_api.core.errors import BadRequestError, ConflictError, NotFoundError
from platform_api.modules.agents.infra.sqlalchemy.models import AgentRecord
from platform_api.modules.evaluation.models import (
    EvalCase,
    EvalHumanReview,
    EvalPatrolSchedule,
    EvalRun,
    EvalRunCase,
    EvalRunLog,
    EvalSandboxProject,
    EvalSuite,
    EvalSuiteVersion,
)
from platform_api.modules.evaluation.targets import (
    _DEFAULT_GRAPH_FEATURES,
    infer_case_required_capabilities,
)
from platform_api.modules.projects.models import ProjectMemberRecord, ProjectRecord
from platform_api.modules.runtime_catalog.infra.sqlalchemy.models import (
    RuntimeCatalogModelRecord,
)


def _extract_case_preview(case: EvalCase) -> dict[str, Any]:
    turns = case.turns_json if isinstance(case.turns_json, list) else []
    sim = case.simulation_json if isinstance(case.simulation_json, dict) else None
    exp = case.expectations_json if isinstance(case.expectations_json, dict) else {}
    question = ""
    if turns:
        question = str(turns[0].get("content") or "")
    elif sim:
        question = str(sim.get("goal") or "")
    expected_answer = str(exp.get("expected_answer") or "")
    return {
        "id": case.id,
        "case_key": case.case_key,
        "split": case.split,
        "mode": "simulation" if sim else "fixed",
        "question": question,
        "ground_truth": expected_answer,
        "metrics_count": len(case.metrics_json or []),
    }


def _hash_payload(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def _resolve_project_tenant_id(session, project_id: str) -> str | None:
    try:
        proj_uuid = UUID(str(project_id))
    except (ValueError, TypeError):
        return None
    proj = session.get(ProjectRecord, proj_uuid)
    return str(proj.tenant_id) if proj is not None else None


def _can_read_suite(session, suite: EvalSuite | None, project_id: str) -> bool:
    if suite is None:
        return False
    if suite.owner_project_id == project_id:
        return True
    if getattr(suite, "visibility", "project") != "shared":
        return False
    owner_tenant = _resolve_project_tenant_id(session, suite.owner_project_id)
    curr_tenant = _resolve_project_tenant_id(session, project_id)
    if owner_tenant is not None and curr_tenant is not None:
        return owner_tenant == curr_tenant
    # Allow unit tests without ProjectRecord rows to exercise shared suites.
    return owner_tenant is None and curr_tenant is None


def _require_readable_suite(
    session, suite_id: str, project_id: str, *, message: str = "评测集不存在。"
) -> EvalSuite:
    """只要当前项目可见（自有或同租户 shared）即可读写该评测集。"""
    suite = session.get(EvalSuite, suite_id)
    if not _can_read_suite(session, suite, project_id):
        raise NotFoundError(code="eval_suite_not_found", message=message)
    return suite


def _can_access_run(run: EvalRun | None, project_id: str) -> bool:
    return run is not None and (
        run.owner_project_id == project_id or run.target_project_id == project_id
    )


def _serialize_suite(row: EvalSuite) -> dict[str, Any]:
    return {
        "id": row.id,
        "name": row.name,
        "description": row.description,
        "suite_type": row.suite_type,
        "visibility": getattr(row, "visibility", "project"),
        "owner_project_id": row.owner_project_id,
        "source_project_id": row.source_project_id,
        "default_graph_id": row.default_graph_id,
        "created_by": row.created_by,
        "archived_at": row.archived_at.isoformat() if row.archived_at else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def _serialize_case(row: EvalCase) -> dict[str, Any]:
    return {
        "id": row.id,
        "suite_id": row.suite_id,
        "case_key": row.case_key,
        "split": row.split,
        "schema_version": row.schema_version,
        "required_capabilities": row.required_capabilities_json,
        "turns": row.turns_json,
        "simulation": row.simulation_json,
        "expectations": row.expectations_json,
        "metrics": row.metrics_json,
        "metadata": row.metadata_json,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def _serialize_version(row: EvalSuiteVersion) -> dict[str, Any]:
    return {
        "id": row.id,
        "suite_id": row.suite_id,
        "version_num": row.version_num,
        "content_hash": row.content_hash,
        "case_count": len(row.frozen_cases_json),
        "published_by": row.published_by,
        "published_at": row.published_at.isoformat() if row.published_at else None,
    }


def filter_cases_by_scope(
    cases: list[dict[str, Any]],
    *,
    case_keys: list[str] | set[str] | None = None,
    split_filter: str = "all",
) -> list[dict[str, Any]]:
    """Filter cases by split ('all'/'dev'/'holdout') and optional case_keys intersection."""
    norm_split = split_filter if split_filter in {"dev", "holdout"} else "all"
    selected = set(case_keys) if case_keys else None
    out: list[dict[str, Any]] = []
    for c in cases:
        if not isinstance(c, dict):
            continue
        case_split = "holdout" if c.get("split") == "holdout" else "dev"
        if norm_split != "all" and case_split != norm_split:
            continue
        if selected is not None and c.get("case_key") not in selected:
            continue
        out.append(c)
    return out


def _serialize_run(row: EvalRun) -> dict[str, Any]:
    snap = (
        row.target_snapshot_json if isinstance(row.target_snapshot_json, dict) else {}
    )
    raw_split_filter = snap.get("split_filter")
    split_filter = (
        raw_split_filter if raw_split_filter in {"all", "dev", "holdout"} else "all"
    )
    return {
        "id": row.id,
        "suite_id": row.suite_id,
        "version_id": row.version_id,
        "owner_project_id": row.owner_project_id,
        "target_project_id": row.target_project_id,
        "target_graph_id": row.target_graph_id,
        "target_agent_id": row.target_agent_id,
        "target_model_id": row.target_model_id,
        "judge_model_id": row.judge_model_id,
        "embedding_model_id": row.embedding_model_id,
        "matrix_group_id": row.matrix_group_id,
        "trigger_type": getattr(row, "trigger_type", "manual"),
        "patrol_schedule_id": getattr(row, "patrol_schedule_id", None),
        "mode": row.mode,
        "concurrency": row.concurrency,
        "repeat_k": row.repeat_k,
        "split_filter": split_filter,
        "judge_position_swap": bool(snap.get("judge_position_swap")),
        "judge_reason_language": (
            "en" if snap.get("judge_reason_language") == "en" else "zh"
        ),
        "status": row.status,
        "gate_exit_code": row.gate_exit_code,
        "summary_metrics": row.summary_metrics_json,
        "created_by": row.created_by,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "finished_at": row.finished_at.isoformat() if row.finished_at else None,
    }


def _serialize_run_case(row: EvalRunCase) -> dict[str, Any]:
    return {
        "id": row.id,
        "run_id": row.run_id,
        "case_key": row.case_key,
        "attempt_idx": row.attempt_idx,
        "status": row.status,
        "thread_id": row.thread_id,
        "trace_ids": row.trace_ids_json,
        "rule_passed": row.rule_passed,
        "overall_score": row.overall_score,
        "duration_ms": row.duration_ms,
        "ttft_ms": row.ttft_ms,
        "token_usage": row.token_usage_json,
        "cost_usd": row.cost_usd,
        "error_category": row.error_category,
        "evidence_path": row.evidence_path,
        "results": row.results_json,
    }


def list_suites(
    factory, *, project_id: str, include_archived: bool = False
) -> dict[str, Any]:
    with session_scope(factory) as session:
        stmt = select(EvalSuite).where(
            or_(
                EvalSuite.owner_project_id == project_id,
                EvalSuite.visibility == "shared",
            )
        )
        if not include_archived:
            stmt = stmt.where(EvalSuite.archived_at.is_(None))
        raw_suites = session.scalars(stmt.order_by(EvalSuite.updated_at.desc())).all()
        suites = [s for s in raw_suites if _can_read_suite(session, s, project_id)]
        project_names: dict[str, str] = {
            str(p.id): p.name for p in session.scalars(select(ProjectRecord)).all()
        }
        items = []
        for suite in suites:
            suite_cases = session.scalars(
                select(EvalCase)
                .where(EvalCase.suite_id == suite.id)
                .order_by(EvalCase.case_key.asc())
            ).all()
            latest_ver = session.scalars(
                select(EvalSuiteVersion)
                .where(EvalSuiteVersion.suite_id == suite.id)
                .order_by(EvalSuiteVersion.version_num.desc())
            ).first()
            suite_runs = session.scalars(
                select(EvalRun)
                .where(EvalRun.suite_id == suite.id)
                .order_by(EvalRun.created_at.desc())
            ).all()
            scores = [
                float(
                    r.summary_metrics_json.get(
                        "overall_score", r.summary_metrics_json.get("tsr_pass_at_1")
                    )
                )
                for r in suite_runs
                if isinstance(r.summary_metrics_json, dict)
                and (
                    r.summary_metrics_json.get("overall_score") is not None
                    or r.summary_metrics_json.get("tsr_pass_at_1") is not None
                )
            ]
            items.append(
                {
                    **_serialize_suite(suite),
                    "can_manage": True,
                    "owner_project_name": project_names.get(suite.owner_project_id),
                    "source_project_name": (
                        project_names.get(suite.source_project_id)
                        if suite.source_project_id
                        else None
                    ),
                    "case_count": len(suite_cases),
                    "sample_cases": [_extract_case_preview(c) for c in suite_cases[:3]],
                    "runs_count": len(suite_runs),
                    "best_score": max(scores) if scores else None,
                    "latest_score": scores[0] if scores else None,
                    "latest_version": _serialize_version(latest_ver)
                    if latest_ver
                    else None,
                }
            )
        return {"items": items}


def archive_suite(factory, *, project_id: str, suite_id: str) -> dict[str, Any]:
    with session_scope(factory) as session:
        suite = _require_readable_suite(session, suite_id, project_id)
        suite.archived_at = datetime.now(UTC)
        session.flush()
        return {"archived": True, "suite_id": suite_id}


def import_cases(
    factory, *, project_id: str, suite_id: str, items: list[Any]
) -> dict[str, Any]:
    saved = [
        upsert_case(factory, project_id=project_id, suite_id=suite_id, body=item)
        for item in items
    ]
    return {"imported": len(saved), "items": saved}


def import_cases_from_suite(
    factory,
    *,
    project_id: str,
    suite_id: str,
    source_suite_id: str,
    case_keys: list[str],
    on_conflict: str = "skip",
) -> dict[str, Any]:
    """Deep-copy selected cases from another suite into target suite without mutating source."""
    if suite_id == source_suite_id:
        raise BadRequestError(
            code="eval_same_suite", message="不能从当前评测集自身复制题目。"
        )
    with session_scope(factory) as session:
        _require_readable_suite(
            session, suite_id, project_id, message="目标评测集不存在。"
        )
        source_suite = session.get(EvalSuite, source_suite_id)
        if not _can_read_suite(session, source_suite, project_id):
            raise NotFoundError(code="eval_suite_not_found", message="源评测集不存在。")

        dedup_keys = list(
            dict.fromkeys(k.strip() for k in case_keys if k and k.strip())
        )
        if not dedup_keys:
            raise BadRequestError(
                code="eval_empty_case_keys", message="请至少选择一道考题。"
            )

        source_cases = session.scalars(
            select(EvalCase)
            .where(
                EvalCase.suite_id == source_suite_id,
                EvalCase.case_key.in_(dedup_keys),
            )
            .order_by(EvalCase.case_key.asc())
        ).all()
        if not source_cases:
            raise NotFoundError(
                code="eval_case_not_found", message="未找到可复制的测试用例。"
            )

        existing_rows = session.scalars(
            select(EvalCase).where(
                EvalCase.suite_id == suite_id,
                EvalCase.case_key.in_([c.case_key for c in source_cases]),
            )
        ).all()
        existing_map = {row.case_key: row for row in existing_rows}

        imported_keys: list[str] = []
        overwritten_keys: list[str] = []
        skipped_keys: list[str] = []

        for src in source_cases:
            existing = existing_map.get(src.case_key)
            if existing is not None:
                if on_conflict == "skip":
                    skipped_keys.append(src.case_key)
                    continue
                existing.split = src.split
                existing.schema_version = src.schema_version
                existing.required_capabilities_json = copy.deepcopy(
                    src.required_capabilities_json
                )
                existing.turns_json = copy.deepcopy(src.turns_json)
                existing.simulation_json = copy.deepcopy(src.simulation_json)
                existing.expectations_json = copy.deepcopy(src.expectations_json)
                existing.metrics_json = copy.deepcopy(src.metrics_json)
                existing.metadata_json = copy.deepcopy(src.metadata_json)
                overwritten_keys.append(src.case_key)
                continue

            session.add(
                EvalCase(
                    id=str(uuid4()),
                    suite_id=suite_id,
                    case_key=src.case_key,
                    split=src.split,
                    schema_version=src.schema_version,
                    required_capabilities_json=copy.deepcopy(
                        src.required_capabilities_json
                    ),
                    turns_json=copy.deepcopy(src.turns_json),
                    simulation_json=copy.deepcopy(src.simulation_json),
                    expectations_json=copy.deepcopy(src.expectations_json),
                    metrics_json=copy.deepcopy(src.metrics_json),
                    metadata_json=copy.deepcopy(src.metadata_json),
                )
            )
            imported_keys.append(src.case_key)

        session.flush()
        return {
            "imported": len(imported_keys),
            "overwritten": len(overwritten_keys),
            "skipped": skipped_keys,
            "imported_keys": imported_keys,
            "overwritten_keys": overwritten_keys,
        }


def create_suite(factory, *, project_id: str, actor_id: str, body) -> dict[str, Any]:
    with session_scope(factory) as session:
        row = EvalSuite(
            id=str(uuid4()),
            name=body.name.strip(),
            description=body.description,
            suite_type=body.suite_type,
            visibility=getattr(body, "visibility", "project"),
            owner_project_id=project_id,
            source_project_id=body.source_project_id,
            default_graph_id=body.default_graph_id,
            created_by=actor_id,
        )
        session.add(row)
        session.flush()
        return {**_serialize_suite(row), "can_manage": True}


def update_suite(factory, *, project_id: str, suite_id: str, body) -> dict[str, Any]:
    with session_scope(factory) as session:
        suite = _require_readable_suite(session, suite_id, project_id)
        fields = getattr(body, "model_fields_set", set())
        if "name" in fields and body.name is not None:
            suite.name = body.name.strip()
        if "description" in fields and body.description is not None:
            suite.description = body.description
        if "suite_type" in fields and body.suite_type is not None:
            suite.suite_type = body.suite_type
        if "visibility" in fields and body.visibility is not None:
            suite.visibility = body.visibility
        if "default_graph_id" in fields and body.default_graph_id is not None:
            suite.default_graph_id = body.default_graph_id
        if "archived" in fields and body.archived is not None:
            suite.archived_at = datetime.now(UTC) if body.archived else None
        session.flush()
        return {**_serialize_suite(suite), "can_manage": True}


def get_suite_detail(factory, *, project_id: str, suite_id: str) -> dict[str, Any]:
    with session_scope(factory) as session:
        suite = session.get(EvalSuite, suite_id)
        if not _can_read_suite(session, suite, project_id):
            raise NotFoundError(code="eval_suite_not_found", message="评测集不存在。")
        cases = session.scalars(
            select(EvalCase)
            .where(EvalCase.suite_id == suite_id)
            .order_by(EvalCase.case_key.asc())
        ).all()
        versions = session.scalars(
            select(EvalSuiteVersion)
            .where(EvalSuiteVersion.suite_id == suite_id)
            .order_by(EvalSuiteVersion.version_num.desc())
        ).all()
        return {
            "suite": {
                **_serialize_suite(suite),
                "can_manage": True,
            },
            "cases": [_serialize_case(c) for c in cases],
            "versions": [_serialize_version(v) for v in versions],
        }


def upsert_case(factory, *, project_id: str, suite_id: str, body) -> dict[str, Any]:
    with session_scope(factory) as session:
        _require_readable_suite(session, suite_id, project_id)
        existing = session.scalars(
            select(EvalCase).where(
                EvalCase.suite_id == suite_id, EvalCase.case_key == body.case_key
            )
        ).first()
        req_caps = body.required_capabilities or infer_case_required_capabilities(
            body.model_dump(mode="json")
        )
        if existing is None:
            row = EvalCase(
                id=str(uuid4()),
                suite_id=suite_id,
                case_key=body.case_key,
                split=body.split,
                schema_version=body.schema_version,
                required_capabilities_json=req_caps,
                turns_json=body.turns,
                simulation_json=body.simulation,
                expectations_json=body.expectations,
                metrics_json=body.metrics,
                metadata_json=body.metadata,
            )
            session.add(row)
            session.flush()
            return _serialize_case(row)
        existing.split = body.split
        existing.schema_version = body.schema_version
        existing.required_capabilities_json = req_caps
        existing.turns_json = body.turns
        existing.simulation_json = body.simulation
        existing.expectations_json = body.expectations
        existing.metrics_json = body.metrics
        existing.metadata_json = body.metadata
        session.flush()
        return _serialize_case(existing)


def delete_case(
    factory, *, project_id: str, suite_id: str, case_key: str
) -> dict[str, Any]:
    with session_scope(factory) as session:
        _require_readable_suite(session, suite_id, project_id)
        row = session.scalars(
            select(EvalCase).where(
                EvalCase.suite_id == suite_id, EvalCase.case_key == case_key
            )
        ).first()
        if row is None:
            raise NotFoundError(code="eval_case_not_found", message="测试用例不存在。")
        session.delete(row)
        return {"deleted": True, "case_key": case_key}


def publish_suite_version(
    factory, *, project_id: str, suite_id: str, actor_id: str
) -> dict[str, Any]:
    with session_scope(factory) as session:
        _require_readable_suite(session, suite_id, project_id)
        cases = session.scalars(
            select(EvalCase)
            .where(EvalCase.suite_id == suite_id)
            .order_by(EvalCase.case_key.asc())
        ).all()
        if not cases:
            raise BadRequestError(
                code="eval_suite_empty", message="空评测集无法发布冻结版本。"
            )
        frozen = [_serialize_case(c) for c in cases]
        latest = session.scalars(
            select(EvalSuiteVersion)
            .where(EvalSuiteVersion.suite_id == suite_id)
            .order_by(EvalSuiteVersion.version_num.desc())
        ).first()
        next_num = (latest.version_num if latest else 0) + 1
        version = EvalSuiteVersion(
            id=str(uuid4()),
            suite_id=suite_id,
            version_num=next_num,
            content_hash=_hash_payload(frozen),
            frozen_cases_json=frozen,
            published_by=actor_id,
        )
        session.add(version)
        session.flush()
        return _serialize_version(version)


def _compute_progress_dict(cases: list[EvalRunCase]) -> dict[str, Any]:
    counts = {
        "completed": 0,
        "failed": 0,
        "error": 0,
        "running": 0,
        "pending": 0,
        "paused": 0,
        "cancelled": 0,
        "skipped_incompatible": 0,
    }
    for c in cases:
        st = c.status or "pending"
        if st in counts:
            counts[st] += 1
        else:
            counts["pending"] += 1
    total = len(cases)
    active_total = total - counts["skipped_incompatible"]
    done = counts["completed"] + counts["failed"] + counts["error"]
    denom = active_total if active_total > 0 else total
    percent = int(round((done / denom) * 100)) if denom > 0 else 0
    return {
        "total": total,
        "active_total": active_total,
        "done": done,
        **counts,
        "percent": min(100, max(0, percent)),
    }


def create_run_record(
    factory,
    *,
    owner_project_id: str,
    actor_id: str,
    body,
    target_snapshot: dict[str, Any],
    incompatible_keys: set[str] | None = None,
    matrix_group_id: str | None = None,
    trigger_type: str = "manual",
    patrol_schedule_id: str | None = None,
) -> dict[str, Any]:
    with session_scope(factory) as session:
        suite = session.get(EvalSuite, str(body.suite_id))
        if not _can_read_suite(session, suite, owner_project_id):
            raise NotFoundError(code="eval_suite_not_found", message="评测集不存在。")
        version = session.get(EvalSuiteVersion, str(body.version_id))
        if version is None or version.suite_id != suite.id:
            raise NotFoundError(
                code="eval_version_not_found", message="评测集冻结版本不存在。"
            )
        split_filter = getattr(body, "split_filter", "all") or "all"
        if split_filter not in {"all", "dev", "holdout"}:
            split_filter = "all"
        cases = filter_cases_by_scope(
            list(version.frozen_cases_json or []),
            case_keys=getattr(body, "case_keys", None),
            split_filter=split_filter,
        )
        if not cases:
            raise BadRequestError(
                code="eval_cases_empty",
                message="所选分组或范围内没有可执行的测试用例。",
            )
        target_snapshot = {**target_snapshot, "split_filter": split_filter}
        run_id = str(uuid4())
        incompatible = incompatible_keys or set()
        run_case_rows: list[EvalRunCase] = []
        for case in cases:
            for attempt_idx in range(1, body.repeat_k + 1):
                status = (
                    "skipped_incompatible"
                    if case["case_key"] in incompatible
                    else "pending"
                )
                row = EvalRunCase(
                    id=str(uuid4()),
                    run_id=run_id,
                    case_key=case["case_key"],
                    attempt_idx=attempt_idx,
                    status=status,
                )
                run_case_rows.append(row)
                session.add(row)
        run = EvalRun(
            id=run_id,
            suite_id=suite.id,
            version_id=version.id,
            owner_project_id=owner_project_id,
            target_project_id=body.target_project_id,
            target_graph_id=target_snapshot["agent"]["graph_id"],
            target_agent_id=str(target_snapshot["agent"]["id"]),
            target_model_id=str(target_snapshot["spec"]["model_id"]),
            target_snapshot_json=target_snapshot,
            judge_model_id=str(body.judge_model_id) if body.judge_model_id else None,
            embedding_model_id=(
                str(body.embedding_model_id) if body.embedding_model_id else None
            ),
            matrix_group_id=matrix_group_id,
            trigger_type=trigger_type,
            patrol_schedule_id=patrol_schedule_id,
            mode=getattr(body, "mode", "regression"),
            concurrency=body.concurrency,
            repeat_k=body.repeat_k,
            status="queued",
            summary_metrics_json={
                "total_cases": len(cases) * body.repeat_k,
                "progress": _compute_progress_dict(run_case_rows),
            },
            created_by=actor_id,
        )
        session.add(run)
        session.flush()
        return _serialize_run(run)


def list_runs(
    factory, *, project_id: str, suite_id: str | None = None
) -> dict[str, Any]:
    with session_scope(factory) as session:
        stmt = select(EvalRun).where(
            or_(
                EvalRun.owner_project_id == project_id,
                EvalRun.target_project_id == project_id,
            )
        )
        if suite_id:
            stmt = stmt.where(EvalRun.suite_id == suite_id)
        rows = session.scalars(stmt.order_by(EvalRun.created_at.desc())).all()
        suite_ids = {r.suite_id for r in rows if r.suite_id}
        suite_names = (
            {
                s.id: s.name
                for s in session.scalars(
                    select(EvalSuite).where(EvalSuite.id.in_(suite_ids))
                ).all()
            }
            if suite_ids
            else {}
        )
        project_names = {
            str(p.id): p.name for p in session.scalars(select(ProjectRecord)).all()
        }
        version_ids = {r.version_id for r in rows if r.version_id}
        version_nums = (
            {
                v.id: v.version_num
                for v in session.scalars(
                    select(EvalSuiteVersion).where(EvalSuiteVersion.id.in_(version_ids))
                ).all()
            }
            if version_ids
            else {}
        )
        model_names = {
            str(m.id): m.display_name
            for m in session.scalars(select(RuntimeCatalogModelRecord)).all()
        }
        patrol_ids = {
            r.patrol_schedule_id for r in rows if getattr(r, "patrol_schedule_id", None)
        }
        patrol_names = (
            {
                p.id: p.name
                for p in session.scalars(
                    select(EvalPatrolSchedule).where(
                        EvalPatrolSchedule.id.in_(patrol_ids)
                    )
                ).all()
            }
            if patrol_ids
            else {}
        )
        return {
            "items": [
                {
                    **_serialize_run(r),
                    "suite_name": suite_names.get(r.suite_id),
                    "target_project_name": project_names.get(r.target_project_id),
                    "version_num": version_nums.get(r.version_id),
                    "target_model_name": model_names.get(r.target_model_id),
                    "judge_model_name": (
                        model_names.get(r.judge_model_id) if r.judge_model_id else None
                    ),
                    "patrol_name": (
                        patrol_names.get(r.patrol_schedule_id)
                        if getattr(r, "patrol_schedule_id", None)
                        else None
                    ),
                }
                for r in rows
            ]
        }


def get_run_execution_target(factory, *, run_id: str) -> dict[str, Any]:
    with session_scope(factory) as session:
        run = session.get(EvalRun, run_id)
        if run is None:
            raise NotFoundError(
                code="eval_run_not_found", message="评测运行记录不存在。"
            )
        data = _serialize_run(run)
        suite = session.get(EvalSuite, run.suite_id)
        data["suite_name"] = suite.name if suite else ""
        return data


def _build_case_snapshot(case_def: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(case_def, dict):
        return None
    import base64
    import mimetypes

    turns = case_def.get("turns") if isinstance(case_def.get("turns"), list) else []
    sim = (
        case_def.get("simulation")
        if isinstance(case_def.get("simulation"), dict)
        else None
    )
    exp = (
        case_def.get("expectations")
        if isinstance(case_def.get("expectations"), dict)
        else {}
    )
    metrics = (
        case_def.get("metrics") if isinstance(case_def.get("metrics"), list) else []
    )
    meta = (
        case_def.get("metadata") if isinstance(case_def.get("metadata"), dict) else {}
    )
    raw_fixture = case_def.get("fixture") or meta.get("fixture") or {}

    mode = "simulation" if sim else ("multi_turn" if len(turns) > 1 else "single_turn")
    if sim:
        prompt_summary = str(sim.get("goal") or "")
    elif turns:
        first = turns[0] if isinstance(turns[0], dict) else {}
        prompt_summary = str(first.get("content") or "")
    else:
        prompt_summary = ""

    expected_answer = str(exp.get("expected_answer") or exp.get("gaia_answer") or "")

    fixtures: list[dict[str, Any]] = []
    if isinstance(raw_fixture, dict):
        for fname, raw_val in raw_fixture.items():
            name_str = str(fname)
            val_str = str(raw_val or "")
            guessed_mime, _ = mimetypes.guess_type(name_str)
            mime = guessed_mime or "application/octet-stream"
            if val_str.startswith("base64:"):
                b64_body = val_str[len("base64:") :]
                try:
                    raw_bytes = base64.b64decode(b64_body, validate=True)
                    size_bytes = len(raw_bytes)
                except Exception:  # noqa: BLE001
                    size_bytes = len(b64_body)
                kind = "image" if mime.startswith("image/") else "binary"
                fixtures.append(
                    {
                        "name": name_str,
                        "kind": kind,
                        "mime": mime,
                        "size_bytes": size_bytes,
                        "data_url": f"data:{mime};base64,{b64_body}",
                    }
                )
            else:
                encoded = base64.b64encode(val_str.encode("utf-8")).decode("ascii")
                text_mime = guessed_mime or "text/plain"
                fixtures.append(
                    {
                        "name": name_str,
                        "kind": "text",
                        "mime": text_mime,
                        "size_bytes": len(val_str.encode("utf-8")),
                        "text_preview": val_str[:4000],
                        "data_url": f"data:{text_mime};charset=utf-8;base64,{encoded}",
                    }
                )

    return {
        "mode": mode,
        "prompt_summary": prompt_summary[:240],
        "turns": turns,
        "simulation": sim,
        "expected_answer": expected_answer,
        "expectations": exp,
        "metrics": metrics,
        "fixtures": fixtures,
    }


def get_run_detail(factory, *, project_id: str, run_id: str) -> dict[str, Any]:
    with session_scope(factory) as session:
        run = session.get(EvalRun, run_id)
        if not _can_access_run(run, project_id):
            raise NotFoundError(
                code="eval_run_not_found", message="评测运行记录不存在。"
            )
        cases = session.scalars(
            select(EvalRunCase)
            .where(EvalRunCase.run_id == run_id)
            .order_by(EvalRunCase.case_key.asc(), EvalRunCase.attempt_idx.asc())
        ).all()
        suite = session.get(EvalSuite, run.suite_id)
        version = session.get(EvalSuiteVersion, run.version_id)
        frozen_list = (
            version.frozen_cases_json
            if version and isinstance(version.frozen_cases_json, list)
            else []
        )
        case_def_map = {
            str(item.get("case_key")): item
            for item in frozen_list
            if isinstance(item, dict) and item.get("case_key")
        }
        model_names = {
            str(m.id): m.display_name
            for m in session.scalars(select(RuntimeCatalogModelRecord)).all()
        }
        case_ids = [c.id for c in cases]
        reviews_by_case: dict[str, list[dict[str, Any]]] = {}
        if case_ids:
            review_rows = session.scalars(
                select(EvalHumanReview)
                .where(EvalHumanReview.run_case_id.in_(case_ids))
                .order_by(EvalHumanReview.created_at.desc())
            ).all()
            for rev in review_rows:
                reviews_by_case.setdefault(rev.run_case_id, []).append(
                    _serialize_human_review(rev)
                )
        draft_cases = session.scalars(
            select(EvalCase).where(EvalCase.suite_id == run.suite_id)
        ).all()
        few_shot_counts_by_key: dict[str, dict[str, int]] = {}
        for dc in draft_cases:
            counts: dict[str, int] = {}
            for m in dc.metrics_json or []:
                if isinstance(m, dict) and m.get("name"):
                    params = (
                        m.get("params") if isinstance(m.get("params"), dict) else {}
                    )
                    ex = params.get("few_shot_examples")
                    if isinstance(ex, list) and ex:
                        counts[str(m["name"])] = len(ex)
            if counts:
                few_shot_counts_by_key[dc.case_key] = counts
        serialized_cases = []
        for c in cases:
            row = _serialize_run_case(c)
            row["case_snapshot"] = _build_case_snapshot(case_def_map.get(c.case_key))
            case_reviews = reviews_by_case.get(c.id, [])
            row["latest_review"] = case_reviews[0] if case_reviews else None
            row["reviews"] = case_reviews
            row["few_shot_counts"] = few_shot_counts_by_key.get(c.case_key, {})
            serialized_cases.append(row)
        return {
            "run": {
                **_serialize_run(run),
                "suite_name": suite.name if suite else None,
                "suite_can_manage": _can_read_suite(session, suite, project_id),
                "version_num": version.version_num if version else None,
                "target_model_name": model_names.get(run.target_model_id),
                "judge_model_name": (
                    model_names.get(run.judge_model_id) if run.judge_model_id else None
                ),
            },
            "cases": serialized_cases,
        }


def delete_run(factory, *, project_id: str, run_id: str) -> dict[str, Any]:
    with session_scope(factory) as session:
        run = session.get(EvalRun, run_id)
        if run is None or run.owner_project_id != project_id:
            raise NotFoundError(
                code="eval_run_not_found", message="评测运行记录不存在。"
            )
        if run.status in {"queued", "running", "rescoring"}:
            raise ConflictError(
                code="eval_run_active_cannot_delete",
                message="任务正在队列或执行中，请先暂停或中止后再删除。",
            )
        patrols = session.scalars(
            select(EvalPatrolSchedule).where(EvalPatrolSchedule.last_run_id == run_id)
        ).all()
        for p in patrols:
            p.last_run_id = None
        case_rows = session.scalars(
            select(EvalRunCase.thread_id).where(
                EvalRunCase.run_id == run_id,
                EvalRunCase.thread_id.is_not(None),
            )
        ).all()
        thread_ids = list(dict.fromkeys(str(tid) for tid in case_rows if tid))
        target_project_id = str(run.target_project_id)
        case_ids_subq = select(EvalRunCase.id).where(EvalRunCase.run_id == run_id)
        session.execute(
            delete(EvalHumanReview).where(
                EvalHumanReview.run_case_id.in_(case_ids_subq)
            )
        )
        session.execute(delete(EvalRunCase).where(EvalRunCase.run_id == run_id))
        session.execute(delete(EvalRunLog).where(EvalRunLog.run_id == run_id))
        session.delete(run)
        session.flush()
        return {
            "deleted": True,
            "run_id": run_id,
            "target_project_id": target_project_id,
            "thread_ids": thread_ids,
        }


def get_run_logs(
    factory,
    *,
    project_id: str,
    run_id: str,
    after_seq: int = 0,
    limit: int = 200,
    case_key: str | None = None,
    level: str | None = None,
) -> dict[str, Any]:
    with session_scope(factory) as session:
        run = session.get(EvalRun, run_id)
        if not _can_access_run(run, project_id):
            raise NotFoundError(
                code="eval_run_not_found", message="评测运行记录不存在。"
            )
        clamped_limit = max(1, min(500, int(limit or 200)))
        stmt = (
            select(EvalRunLog)
            .where(EvalRunLog.run_id == run_id)
            .where(EvalRunLog.seq > after_seq)
        )
        if case_key:
            stmt = stmt.where(EvalRunLog.case_key == case_key)
        if level:
            stmt = stmt.where(EvalRunLog.level == level)
        rows = session.scalars(
            stmt.order_by(EvalRunLog.seq.asc()).limit(clamped_limit)
        ).all()
        summary = (
            run.summary_metrics_json
            if isinstance(run.summary_metrics_json, dict)
            else {}
        )
        progress = summary.get("progress")
        if not isinstance(progress, dict):
            cases = session.scalars(
                select(EvalRunCase).where(EvalRunCase.run_id == run_id)
            ).all()
            progress = _compute_progress_dict(cases)
        last_seq = rows[-1].seq if rows else after_seq
        return {
            "run_id": run_id,
            "status": run.status,
            "progress": progress,
            "logs": [
                {
                    "seq": r.seq,
                    "level": r.level,
                    "case_key": r.case_key,
                    "message": r.message,
                    "created_at": r.created_at.isoformat() if r.created_at else None,
                }
                for r in rows
            ],
            "last_seq": last_seq,
        }


def control_run(
    factory, *, project_id: str, run_id: str, action: str
) -> dict[str, Any]:
    with session_scope(factory) as session:
        run = session.get(EvalRun, run_id)
        if not _can_access_run(run, project_id):
            raise NotFoundError(
                code="eval_run_not_found", message="评测运行记录不存在。"
            )
        cases = session.scalars(
            select(EvalRunCase).where(EvalRunCase.run_id == run_id)
        ).all()
        if action == "pause":
            if run.status not in {"queued", "running"}:
                raise ConflictError(
                    code="eval_run_invalid_state",
                    message="仅队列中或运行中的任务可暂停。",
                )
            run.status = "paused"
        elif action == "cancel":
            run.status = "cancelled"
            run.finished_at = datetime.now(UTC)
            for c in cases:
                if c.status == "pending":
                    c.status = "cancelled"
        elif action == "resume":
            if run.status not in {"paused", "cancelled", "failed", "error"}:
                raise ConflictError(
                    code="eval_run_invalid_state",
                    message="当前状态不支持继续未完成任务。",
                )
            resumable = 0
            for c in cases:
                if c.status in {"paused", "cancelled", "running"}:
                    c.status = "pending"
                    resumable += 1
                elif c.status == "pending":
                    resumable += 1
            if resumable == 0:
                raise BadRequestError(
                    code="eval_no_pending_cases",
                    message="所有用例均已收口，没有可继续的未完成任务；如需重跑失败题请使用「仅重跑失败题」。",
                )
            run.status = "queued"
            run.finished_at = None
        elif action == "retry_failed":
            reset = 0
            for c in cases:
                if c.status in {"failed", "error"}:
                    c.status = "pending"
                    c.error_category = None
                    c.thread_id = None
                    c.trace_ids_json = []
                    c.rule_passed = None
                    c.overall_score = None
                    c.duration_ms = None
                    c.ttft_ms = None
                    c.token_usage_json = {}
                    c.cost_usd = None
                    c.results_json = {}
                    reset += 1
            if reset == 0:
                raise BadRequestError(
                    code="eval_no_failed_cases", message="没有可重跑的失败或异常用例。"
                )
            run.status = "queued"
            run.gate_exit_code = None
            run.finished_at = None
        elif action == "rescore":
            raise BadRequestError(
                code="eval_rescore_not_supported",
                message="当前版本暂未接入「同证据重评」后台执行器，请使用「仅重跑失败题」或发起新的评测。",
            )
        prev_summary = (
            dict(run.summary_metrics_json)
            if isinstance(run.summary_metrics_json, dict)
            else {}
        )
        prev_summary["progress"] = _compute_progress_dict(cases)
        run.summary_metrics_json = prev_summary
        session.flush()
        return _serialize_run(run)


def _extract_frozen_case_meta(frozen_cases: Any) -> dict[str, dict[str, Any]]:
    meta: dict[str, dict[str, Any]] = {}
    if not isinstance(frozen_cases, list):
        return meta
    for raw in frozen_cases:
        if not isinstance(raw, dict):
            continue
        key = str(raw.get("case_key") or "")
        if not key:
            continue
        turns = raw.get("turns") if isinstance(raw.get("turns"), list) else []
        sim = raw.get("simulation") if isinstance(raw.get("simulation"), dict) else None
        exp = (
            raw.get("expectations") if isinstance(raw.get("expectations"), dict) else {}
        )
        question = ""
        if turns and isinstance(turns[0], dict):
            question = str(turns[0].get("content") or "")
        elif sim:
            question = str(sim.get("goal") or "")
        meta[key] = {
            "question": question,
            "expected_answer": str(exp.get("expected_answer") or ""),
            "mode": "simulation" if sim else "fixed",
        }
    return meta


def _compact_tool_events(raw_events: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_events, list):
        return []
    compact: list[dict[str, Any]] = []
    for ev in raw_events:
        if not isinstance(ev, dict) or not ev.get("name"):
            continue
        item: dict[str, Any] = {
            "name": str(ev.get("name")),
            "status": str(ev.get("status") or "executed"),
        }
        if isinstance(ev.get("duration_ms"), (int, float)):
            item["duration_ms"] = ev["duration_ms"]
        compact.append(item)
    return compact


def _ordered_unique_tool_names(events: list[dict[str, Any]]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for ev in events:
        name = str(ev.get("name") or "").strip()
        if name and name not in seen:
            seen.add(name)
            ordered.append(name)
    return ordered


def _compute_tool_diff(
    base_events: list[dict[str, Any]],
    cand_events: list[dict[str, Any]],
) -> dict[str, Any]:
    b_names = _ordered_unique_tool_names(base_events)
    c_names = _ordered_unique_tool_names(cand_events)
    b_set = set(b_names)
    c_set = set(c_names)
    union = b_set | c_set
    shared = [name for name in b_names if name in c_set]
    jaccard = 1.0 if not union else round(len(shared) / len(union), 4)
    return {
        "jaccard_similarity": jaccard,
        "shared_tools": shared,
        "baseline_unique_tools": [name for name in b_names if name not in c_set],
        "candidate_unique_tools": [name for name in c_names if name not in b_set],
        "baseline_count": len(base_events),
        "candidate_count": len(cand_events),
    }


def _compute_metric_diffs(
    base_summary: Any,
    cand_summary: Any,
) -> dict[str, dict[str, Any]]:
    b_bd = (
        base_summary.get("metrics_breakdown") if isinstance(base_summary, dict) else {}
    )
    c_bd = (
        cand_summary.get("metrics_breakdown") if isinstance(cand_summary, dict) else {}
    )
    b_map = b_bd if isinstance(b_bd, dict) else {}
    c_map = c_bd if isinstance(c_bd, dict) else {}
    diffs: dict[str, dict[str, Any]] = {}
    for name in sorted(set(b_map) | set(c_map)):
        b_entry = b_map.get(name) if isinstance(b_map.get(name), dict) else {}
        c_entry = c_map.get(name) if isinstance(c_map.get(name), dict) else {}
        b_val = (
            b_entry.get("avg_score")
            if isinstance(b_entry.get("avg_score"), (int, float))
            else b_entry.get("pass_rate")
        )
        c_val = (
            c_entry.get("avg_score")
            if isinstance(c_entry.get("avg_score"), (int, float))
            else c_entry.get("pass_rate")
        )
        b_num = float(b_val) if isinstance(b_val, (int, float)) else None
        c_num = float(c_val) if isinstance(c_val, (int, float)) else None
        delta = (
            round(c_num - b_num, 4)
            if (b_num is not None and c_num is not None)
            else None
        )
        pct_delta = (
            round(((c_num - b_num) / b_num) * 100, 1)
            if (b_num is not None and c_num is not None and b_num > 0)
            else None
        )
        diffs[name] = {
            "layer": str(c_entry.get("layer") or b_entry.get("layer") or "L1"),
            "baseline": b_num,
            "candidate": c_num,
            "delta": delta,
            "percentage_delta": pct_delta,
            "baseline_pass_rate": b_entry.get("pass_rate"),
            "candidate_pass_rate": c_entry.get("pass_rate"),
        }
    return diffs


def _serialize_compare_side(rc: EvalRunCase | None) -> dict[str, Any] | None:
    if rc is None:
        return None
    res = rc.results_json if isinstance(rc.results_json, dict) else {}
    return {
        "status": rc.status,
        "rule_passed": rc.rule_passed,
        "overall_score": rc.overall_score,
        "ttft_ms": rc.ttft_ms,
        "duration_ms": rc.duration_ms,
        "cost_usd": rc.cost_usd,
        "token_usage": rc.token_usage_json
        if isinstance(rc.token_usage_json, dict)
        else {},
        "error_category": rc.error_category,
        "final_answer": res.get("final_answer"),
        "metrics": res.get("metrics") if isinstance(res.get("metrics"), list) else [],
        "tool_events": _compact_tool_events(res.get("tool_events")),
        "simulation": (
            res.get("simulation") if isinstance(res.get("simulation"), dict) else None
        ),
        "timing_breakdown": (
            res.get("timing_breakdown")
            if isinstance(res.get("timing_breakdown"), dict)
            else {}
        ),
        "transcript": res.get("transcript")
        if isinstance(res.get("transcript"), list)
        else [],
        "thread_id": rc.thread_id,
        "trace_ids": rc.trace_ids_json if isinstance(rc.trace_ids_json, list) else [],
    }


def compare_runs(
    factory, *, project_id: str, baseline_id: str, candidate_id: str
) -> dict[str, Any]:
    with session_scope(factory) as session:
        base = session.get(EvalRun, baseline_id)
        cand = session.get(EvalRun, candidate_id)
        if not _can_access_run(base, project_id) or not _can_access_run(
            cand, project_id
        ):
            raise NotFoundError(
                code="eval_run_not_found", message="对比运行记录不存在。"
            )
        base_ver = session.get(EvalSuiteVersion, base.version_id)
        cand_ver = session.get(EvalSuiteVersion, cand.version_id)
        base_meta = _extract_frozen_case_meta(
            base_ver.frozen_cases_json if base_ver else []
        )
        cand_meta = _extract_frozen_case_meta(
            cand_ver.frozen_cases_json if cand_ver else []
        )
        suite_names = {
            s.id: s.name
            for s in session.scalars(
                select(EvalSuite).where(
                    EvalSuite.id.in_({base.suite_id, cand.suite_id})
                )
            ).all()
        }
        project_names = {
            str(p.id): p.name for p in session.scalars(select(ProjectRecord)).all()
        }
        model_names = {
            str(m.id): m.display_name
            for m in session.scalars(select(RuntimeCatalogModelRecord)).all()
        }
        base_cases = {
            (c.case_key, c.attempt_idx): c
            for c in session.scalars(
                select(EvalRunCase).where(EvalRunCase.run_id == baseline_id)
            ).all()
        }
        cand_cases = {
            (c.case_key, c.attempt_idx): c
            for c in session.scalars(
                select(EvalRunCase).where(EvalRunCase.run_id == candidate_id)
            ).all()
        }
        regressed, improved, unchanged = [], [], []
        candidate_won = 0
        baseline_won = 0
        tie_count = 0
        for key in sorted(set(base_cases) | set(cand_cases)):
            b = base_cases.get(key)
            c = cand_cases.get(key)
            b_ok = bool(b and b.status == "completed" and b.rule_passed is not False)
            c_ok = bool(c and c.status == "completed" and c.rule_passed is not False)
            meta = cand_meta.get(key[0]) or base_meta.get(key[0]) or {}
            b_res = b.results_json if b and isinstance(b.results_json, dict) else {}
            c_res = c.results_json if c and isinstance(c.results_json, dict) else {}
            expected_answer = (
                meta.get("expected_answer")
                or c_res.get("expected_answer")
                or b_res.get("expected_answer")
                or ""
            )
            base_side = _serialize_compare_side(b)
            cand_side = _serialize_compare_side(c)
            b_score = b.overall_score if b else None
            c_score = c.overall_score if c else None
            score_delta = (
                round(float(c_score) - float(b_score), 4)
                if isinstance(b_score, (int, float))
                and isinstance(c_score, (int, float))
                else None
            )
            item = {
                "case_key": key[0],
                "attempt_idx": key[1],
                "mode": meta.get("mode", "fixed"),
                "question": meta.get("question") or "",
                "expected_answer": expected_answer,
                "baseline_score": b_score,
                "candidate_score": c_score,
                "score_delta": score_delta,
                "baseline_status": b.status if b else None,
                "candidate_status": c.status if c else None,
                "baseline_ttft_ms": b.ttft_ms if b else None,
                "candidate_ttft_ms": c.ttft_ms if c else None,
                "baseline_duration_ms": b.duration_ms if b else None,
                "candidate_duration_ms": c.duration_ms if c else None,
                "baseline": base_side,
                "candidate": cand_side,
                "tool_diff": _compute_tool_diff(
                    base_side["tool_events"] if base_side else [],
                    cand_side["tool_events"] if cand_side else [],
                ),
            }
            if b_ok and not c_ok:
                baseline_won += 1
                regressed.append(item)
            elif not b_ok and c_ok:
                candidate_won += 1
                improved.append(item)
            elif score_delta is not None and abs(score_delta) >= 0.05:
                if score_delta < 0:
                    baseline_won += 1
                    regressed.append(item)
                else:
                    candidate_won += 1
                    improved.append(item)
            else:
                if score_delta is not None and score_delta > 0.005:
                    candidate_won += 1
                elif score_delta is not None and score_delta < -0.005:
                    baseline_won += 1
                else:
                    tie_count += 1
                unchanged.append(item)
        total_compared = len(regressed) + len(improved) + len(unchanged)
        return {
            "compatible": base.version_id == cand.version_id,
            "baseline": {
                **_serialize_run(base),
                "suite_name": suite_names.get(base.suite_id),
                "target_project_name": project_names.get(base.target_project_id),
                "target_model_name": model_names.get(base.target_model_id),
            },
            "candidate": {
                **_serialize_run(cand),
                "suite_name": suite_names.get(cand.suite_id),
                "target_project_name": project_names.get(cand.target_project_id),
                "target_model_name": model_names.get(cand.target_model_id),
            },
            "counts": {
                "regressed": len(regressed),
                "improved": len(improved),
                "unchanged": len(unchanged),
            },
            "macro_summary": {
                "metric_diffs": _compute_metric_diffs(
                    base.summary_metrics_json, cand.summary_metrics_json
                ),
                "win_tie_loss": {
                    "total_cases": total_compared,
                    "candidate_won": candidate_won,
                    "baseline_won": baseline_won,
                    "tie": tie_count,
                    "regressed": len(regressed),
                    "improved": len(improved),
                },
            },
            "regressed": regressed,
            "improved": improved,
            "unchanged": unchanged,
        }


def _compute_judge_verdict(rc: EvalRunCase) -> str:
    return (
        "pass"
        if rc.status == "completed"
        and rc.rule_passed is not False
        and (rc.overall_score is None or rc.overall_score >= 0.6)
        else "fail"
    )


def _serialize_human_review(row: EvalHumanReview) -> dict[str, Any]:
    return {
        "id": row.id,
        "run_case_id": row.run_case_id,
        "reviewer_id": row.reviewer_id,
        "human_verdict": row.human_verdict,
        "reason": row.reason,
        "aligned_with_judge": row.aligned_with_judge,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def submit_human_review(
    factory, *, project_id: str, run_case_id: str, actor_id: str, body
) -> dict[str, Any]:
    with session_scope(factory) as session:
        rc = session.get(EvalRunCase, run_case_id)
        if rc is None:
            raise NotFoundError(
                code="eval_run_case_not_found", message="运行用例不存在。"
            )
        run = session.get(EvalRun, rc.run_id)
        if not _can_access_run(run, project_id):
            raise NotFoundError(
                code="eval_run_case_not_found", message="运行用例不存在。"
            )
        judge_verdict = _compute_judge_verdict(rc)
        review = EvalHumanReview(
            id=str(uuid4()),
            run_case_id=run_case_id,
            reviewer_id=actor_id,
            human_verdict=body.human_verdict,
            reason=body.reason,
            aligned_with_judge=(body.human_verdict == judge_verdict),
        )
        session.add(review)
        session.flush()
        return _serialize_human_review(review)


def update_human_review(
    factory, *, project_id: str, review_id: str, actor_id: str, body
) -> dict[str, Any]:
    with session_scope(factory) as session:
        review = session.get(EvalHumanReview, review_id)
        if review is None:
            raise NotFoundError(
                code="eval_human_review_not_found", message="人工标定记录不存在。"
            )
        rc = session.get(EvalRunCase, review.run_case_id)
        run = session.get(EvalRun, rc.run_id) if rc is not None else None
        if rc is None or not _can_access_run(run, project_id):
            raise NotFoundError(
                code="eval_human_review_not_found", message="人工标定记录不存在。"
            )
        review.human_verdict = body.human_verdict
        review.reason = body.reason
        review.reviewer_id = actor_id
        review.aligned_with_judge = body.human_verdict == _compute_judge_verdict(rc)
        session.flush()
        return _serialize_human_review(review)


def delete_human_review(factory, *, project_id: str, review_id: str) -> dict[str, Any]:
    with session_scope(factory) as session:
        review = session.get(EvalHumanReview, review_id)
        if review is None:
            raise NotFoundError(
                code="eval_human_review_not_found", message="人工标定记录不存在。"
            )
        rc = session.get(EvalRunCase, review.run_case_id)
        run = session.get(EvalRun, rc.run_id) if rc is not None else None
        if rc is None or not _can_access_run(run, project_id):
            raise NotFoundError(
                code="eval_human_review_not_found", message="人工标定记录不存在。"
            )
        session.delete(review)
        session.flush()
        return {"deleted": True, "review_id": review_id}


def list_known_eval_thread_ids(factory, *, project_id: str) -> dict[str, set[str]]:
    """Return thread IDs already converted into EvalCases and threads generated by EvalRunCases."""
    with session_scope(factory) as session:
        suites = session.scalars(
            select(EvalSuite).where(EvalSuite.owner_project_id == project_id)
        ).all()
        suite_ids = [s.id for s in suites]
        converted_ids: set[str] = set()
        if suite_ids:
            cases = session.scalars(
                select(EvalCase).where(EvalCase.suite_id.in_(suite_ids))
            ).all()
            for c in cases:
                meta = c.metadata_json if isinstance(c.metadata_json, dict) else {}
                tid = str(meta.get("source_thread_id") or "").strip()
                if tid:
                    converted_ids.add(tid)

        run_ids = list(
            session.scalars(
                select(EvalRun.id).where(
                    or_(
                        EvalRun.owner_project_id == project_id,
                        EvalRun.target_project_id == project_id,
                    )
                )
            ).all()
        )
        eval_run_threads: set[str] = set()
        if run_ids:
            tids = session.scalars(
                select(EvalRunCase.thread_id).where(
                    EvalRunCase.run_id.in_(run_ids),
                    EvalRunCase.thread_id.is_not(None),
                )
            ).all()
            eval_run_threads = {str(t).strip() for t in tids if t and str(t).strip()}

        return {
            "converted_thread_ids": converted_ids,
            "eval_run_thread_ids": eval_run_threads,
        }


def _compute_cohens_kappa(pairs: list[tuple[bool, bool]]) -> float | None:
    """Compute Cohen's Kappa between human verdicts and judge verdicts."""
    if not pairs:
        return None
    n = len(pairs)
    po = sum(1 for h, j in pairs if h == j) / n
    h_pos = sum(1 for h, _ in pairs if h) / n
    j_pos = sum(1 for _, j in pairs if j) / n
    pe = h_pos * j_pos + (1.0 - h_pos) * (1.0 - j_pos)
    if pe >= 1.0 - 1e-9:
        return 1.0 if po >= 1.0 - 1e-9 else 0.0
    return round((po - pe) / (1.0 - pe), 4)


def _kappa_status(sample_count: int, kappa: float | None) -> str:
    if sample_count < 5 or kappa is None:
        return "insufficient_samples"
    return "healthy" if kappa >= 0.8 else "warning"


def _empty_reviews_response() -> dict[str, Any]:
    return {
        "summary": {
            "total": 0,
            "pass_count": 0,
            "fail_count": 0,
            "aligned_count": 0,
            "override_count": 0,
            "compared_count": 0,
            "alignment_rate": None,
            "cohens_kappa": None,
            "kappa_status": "insufficient_samples",
        },
        "items": [],
    }


def list_human_reviews(
    factory,
    *,
    project_id: str,
    suite_id: str | None = None,
    run_id: str | None = None,
    verdict: str | None = None,
    override_only: bool = False,
) -> dict[str, Any]:
    with session_scope(factory) as session:
        run_stmt = select(EvalRun).where(
            or_(
                EvalRun.owner_project_id == project_id,
                EvalRun.target_project_id == project_id,
            )
        )
        if suite_id:
            run_stmt = run_stmt.where(EvalRun.suite_id == suite_id)
        if run_id:
            run_stmt = run_stmt.where(EvalRun.id == run_id)
        runs = session.scalars(run_stmt).all()
        run_map = {r.id: r for r in runs}
        if not run_map:
            return _empty_reviews_response()
        run_cases = session.scalars(
            select(EvalRunCase).where(EvalRunCase.run_id.in_(list(run_map.keys())))
        ).all()
        rc_map = {rc.id: rc for rc in run_cases}
        if not rc_map:
            return _empty_reviews_response()
        reviews = session.scalars(
            select(EvalHumanReview)
            .where(EvalHumanReview.run_case_id.in_(list(rc_map.keys())))
            .order_by(EvalHumanReview.created_at.desc())
        ).all()
        suite_ids = {r.suite_id for r in runs if r.suite_id}
        suite_names = (
            {
                s.id: s.name
                for s in session.scalars(
                    select(EvalSuite).where(EvalSuite.id.in_(suite_ids))
                ).all()
            }
            if suite_ids
            else {}
        )
        total = len(reviews)
        pass_count = sum(1 for r in reviews if r.human_verdict == "pass")
        fail_count = sum(1 for r in reviews if r.human_verdict == "fail")
        aligned_count = sum(1 for r in reviews if r.aligned_with_judge is True)
        override_count = sum(1 for r in reviews if r.aligned_with_judge is False)
        compared = aligned_count + override_count

        kappa_pairs: list[tuple[bool, bool]] = []
        for rev in reviews:
            rc = rc_map.get(rev.run_case_id)
            if rc is None:
                continue
            judge_v = _compute_judge_verdict(rc)
            kappa_pairs.append((rev.human_verdict == "pass", judge_v == "pass"))
        kappa = _compute_cohens_kappa(kappa_pairs)
        k_status = _kappa_status(len(kappa_pairs), kappa)

        items = []
        for rev in reviews:
            if verdict in {"pass", "fail"} and rev.human_verdict != verdict:
                continue
            if override_only and rev.aligned_with_judge is not False:
                continue
            rc = rc_map.get(rev.run_case_id)
            run = run_map.get(rc.run_id) if rc else None
            if rc is None or run is None:
                continue
            items.append(
                {
                    **_serialize_human_review(rev),
                    "run_id": run.id,
                    "suite_id": run.suite_id,
                    "suite_name": suite_names.get(run.suite_id),
                    "case_key": rc.case_key,
                    "attempt_idx": rc.attempt_idx,
                    "overall_score": rc.overall_score,
                    "judge_verdict": _compute_judge_verdict(rc),
                    "run_created_at": run.created_at.isoformat()
                    if run.created_at
                    else None,
                }
            )
        return {
            "summary": {
                "total": total,
                "pass_count": pass_count,
                "fail_count": fail_count,
                "aligned_count": aligned_count,
                "override_count": override_count,
                "compared_count": compared,
                "alignment_rate": (
                    round(aligned_count / compared, 4) if compared > 0 else None
                ),
                "cohens_kappa": kappa,
                "kappa_status": k_status,
            },
            "items": items,
        }


def sample_reviews_for_run(
    factory,
    *,
    project_id: str,
    run_id: str,
    ratio: float = 0.15,
    blind: bool = True,
    include_reviewed: bool = False,
) -> dict[str, Any]:
    """Deterministically stratify-sample terminal cases of a run for L3 blind review."""
    import math

    clamped_ratio = max(0.05, min(1.0, float(ratio or 0.15)))
    with session_scope(factory) as session:
        run = session.get(EvalRun, run_id)
        if not _can_access_run(run, project_id):
            raise NotFoundError(
                code="eval_run_not_found", message="评测运行记录不存在。"
            )
        all_cases = session.scalars(
            select(EvalRunCase)
            .where(EvalRunCase.run_id == run_id)
            .order_by(EvalRunCase.case_key.asc(), EvalRunCase.attempt_idx.asc())
        ).all()
        terminal_cases = [c for c in all_cases if c.status in {"completed", "failed"}]
        case_ids = [c.id for c in terminal_cases]
        reviewed_ids: set[str] = set()
        if case_ids:
            reviewed_ids = set(
                session.scalars(
                    select(EvalHumanReview.run_case_id).where(
                        EvalHumanReview.run_case_id.in_(case_ids)
                    )
                ).all()
            )
        candidates = [
            c for c in terminal_cases if include_reviewed or c.id not in reviewed_ids
        ]
        if not candidates:
            return {
                "run_id": run_id,
                "blind": blind,
                "ratio": clamped_ratio,
                "eligible_count": len(terminal_cases),
                "reviewed_count": len(reviewed_ids),
                "remaining_count": 0,
                "sample_count": 0,
                "items": [],
            }

        def _det_key(rc: EvalRunCase) -> str:
            return hashlib.sha256(f"{run_id}:{rc.id}".encode()).hexdigest()

        passed_pool = sorted(
            [c for c in candidates if _compute_judge_verdict(c) == "pass"],
            key=_det_key,
        )
        failed_pool = sorted(
            [c for c in candidates if _compute_judge_verdict(c) != "pass"],
            key=_det_key,
        )
        target_total = max(1, math.ceil(len(candidates) * clamped_ratio))
        if passed_pool and failed_pool and target_total >= 2:
            fail_quota = max(
                1,
                min(
                    len(failed_pool),
                    round(target_total * len(failed_pool) / len(candidates)),
                ),
            )
            pass_quota = min(len(passed_pool), target_total - fail_quota)
            sampled = failed_pool[:fail_quota] + passed_pool[:pass_quota]
            if len(sampled) < target_total:
                sampled_ids = {c.id for c in sampled}
                rest = [
                    c
                    for c in sorted(candidates, key=_det_key)
                    if c.id not in sampled_ids
                ]
                sampled.extend(rest[: target_total - len(sampled)])
        else:
            sampled = sorted(candidates, key=_det_key)[:target_total]

        version = session.get(EvalSuiteVersion, run.version_id)
        frozen_list = (
            version.frozen_cases_json
            if version and isinstance(version.frozen_cases_json, list)
            else []
        )
        case_def_map = {
            str(item.get("case_key")): item
            for item in frozen_list
            if isinstance(item, dict) and item.get("case_key")
        }

        items: list[dict[str, Any]] = []
        for rc in sampled:
            res = rc.results_json if isinstance(rc.results_json, dict) else {}
            raw_tools = (
                res.get("tool_events")
                if isinstance(res.get("tool_events"), list)
                else []
            )
            safe_tools = [
                {
                    "name": t.get("name"),
                    "status": t.get("status"),
                    "args": t.get("args"),
                }
                for t in raw_tools
                if isinstance(t, dict) and t.get("name")
            ]
            item: dict[str, Any] = {
                "run_case_id": rc.id,
                "run_id": rc.run_id,
                "case_key": rc.case_key,
                "attempt_idx": rc.attempt_idx,
                "already_reviewed": rc.id in reviewed_ids,
                "case_snapshot": _build_case_snapshot(case_def_map.get(rc.case_key)),
                "final_answer": str(res.get("final_answer") or ""),
                "transcript": res.get("transcript")
                if isinstance(res.get("transcript"), list)
                else [],
                "tool_events": safe_tools,
                "simulation": res.get("simulation")
                if isinstance(res.get("simulation"), dict)
                else None,
            }
            if not blind:
                item["judge_verdict"] = _compute_judge_verdict(rc)
                item["overall_score"] = rc.overall_score
                item["metrics"] = (
                    res.get("metrics") if isinstance(res.get("metrics"), list) else []
                )
            items.append(item)

        return {
            "run_id": run_id,
            "blind": blind,
            "ratio": clamped_ratio,
            "eligible_count": len(terminal_cases),
            "reviewed_count": len(reviewed_ids),
            "remaining_count": len(candidates),
            "sample_count": len(items),
            "items": items,
        }


def list_suite_few_shots(factory, *, project_id: str, suite_id: str) -> dict[str, Any]:
    with session_scope(factory) as session:
        suite = session.get(EvalSuite, suite_id)
        if not _can_read_suite(session, suite, project_id):
            raise NotFoundError(code="eval_suite_not_found", message="评测集不存在。")
        cases = session.scalars(
            select(EvalCase)
            .where(EvalCase.suite_id == suite_id)
            .order_by(EvalCase.case_key.asc())
        ).all()
        latest_ver = session.scalars(
            select(EvalSuiteVersion)
            .where(EvalSuiteVersion.suite_id == suite_id)
            .order_by(EvalSuiteVersion.version_num.desc())
        ).first()
        items = []
        for c in cases:
            for m in c.metrics_json or []:
                if not isinstance(m, dict) or not m.get("name"):
                    continue
                params = m.get("params") if isinstance(m.get("params"), dict) else {}
                examples = params.get("few_shot_examples")
                if isinstance(examples, list) and examples:
                    items.append(
                        {
                            "case_key": c.case_key,
                            "metric_name": str(m["name"]),
                            "examples": examples,
                            "count": len(examples),
                            "updated_at": c.updated_at.isoformat()
                            if c.updated_at
                            else None,
                        }
                    )
        return {
            "suite_id": suite_id,
            "suite_name": suite.name,
            "can_manage": _can_read_suite(session, suite, project_id),
            "latest_version_num": latest_ver.version_num if latest_ver else None,
            "total_examples": sum(it["count"] for it in items),
            "items": items,
        }


def update_case_few_shots(
    factory, *, project_id: str, suite_id: str, case_key: str, body
) -> dict[str, Any]:
    with session_scope(factory) as session:
        _require_readable_suite(session, suite_id, project_id)
        case_row = session.scalars(
            select(EvalCase).where(
                EvalCase.suite_id == suite_id, EvalCase.case_key == case_key
            )
        ).first()
        if case_row is None:
            raise NotFoundError(code="eval_case_not_found", message="测试用例不存在。")
        metrics = copy.deepcopy(list(case_row.metrics_json or []))
        cleaned = [ex.model_dump(mode="json") for ex in (body.examples or [])][:3]
        updated = False
        for idx, m in enumerate(metrics):
            m_name = m.get("name") if isinstance(m, dict) else m
            if m_name != body.metric_name:
                continue
            if isinstance(m, dict):
                params = dict(m.get("params") or {})
                if cleaned:
                    params["few_shot_examples"] = cleaned
                else:
                    params.pop("few_shot_examples", None)
                m["params"] = params
            elif cleaned:
                metrics[idx] = {
                    "name": body.metric_name,
                    "params": {"few_shot_examples": cleaned},
                }
            updated = True
            break
        if not updated and cleaned:
            metrics.append(
                {"name": body.metric_name, "params": {"few_shot_examples": cleaned}}
            )
        case_row.metrics_json = metrics
        session.flush()
        return {
            "suite_id": suite_id,
            "case_key": case_key,
            "metric_name": body.metric_name,
            "examples": cleaned,
            "count": len(cleaned),
        }


def promote_few_shot_example(
    factory, *, project_id: str, run_case_id: str, body
) -> dict[str, Any]:
    """Append a human-calibrated Few-shot anchor example to the draft EvalCase metric."""
    with session_scope(factory) as session:
        rc = session.get(EvalRunCase, run_case_id)
        if rc is None:
            raise NotFoundError(
                code="eval_run_case_not_found", message="运行用例不存在。"
            )
        run = session.get(EvalRun, rc.run_id)
        if not _can_access_run(run, project_id):
            raise NotFoundError(
                code="eval_run_case_not_found", message="运行用例不存在。"
            )
        case_row = session.scalars(
            select(EvalCase).where(
                EvalCase.suite_id == run.suite_id,
                EvalCase.case_key == rc.case_key,
            )
        ).first()
        if case_row is None:
            raise NotFoundError(
                code="eval_case_not_found", message="草稿用例不存在或已被删除。"
            )

        res_dict = rc.results_json if isinstance(rc.results_json, dict) else {}
        transcript = (
            res_dict.get("transcript")
            if isinstance(res_dict.get("transcript"), list)
            else []
        )
        first_user_msg = ""
        for t in transcript:
            if isinstance(t, dict) and t.get("role") == "user":
                first_user_msg = str(t.get("content") or "").strip()
                if first_user_msg:
                    break
        if (
            not first_user_msg
            and isinstance(case_row.turns_json, list)
            and case_row.turns_json
        ):
            first_turn = case_row.turns_json[0]
            if isinstance(first_turn, dict):
                first_user_msg = str(first_turn.get("content") or "").strip()
        if not first_user_msg and isinstance(case_row.simulation_json, dict):
            first_user_msg = str(case_row.simulation_json.get("goal") or "").strip()

        input_summary = (body.input_summary or first_user_msg or rc.case_key).strip()[
            :500
        ]
        output_summary = (
            body.output_summary
            or str(res_dict.get("final_answer") or "")
            or "(无正文输出)"
        ).strip()[:500]
        new_example = {
            "tier": body.tier.strip()[:64],
            "input_summary": input_summary,
            "output_summary": output_summary,
            "rationale": body.rationale.strip()[:500],
        }

        updated_metrics: list[dict[str, Any]] = []
        matched = False
        existing_examples: list[dict[str, Any]] = []
        for raw_m in list(case_row.metrics_json or []):
            if isinstance(raw_m, str):
                item: dict[str, Any] = {"name": raw_m}
            elif isinstance(raw_m, dict):
                item = dict(raw_m)
            else:
                continue
            if item.get("name") == body.metric_name and not matched:
                matched = True
                params = dict(item.get("params") or {})
                cur_list = [
                    dict(x)
                    for x in (params.get("few_shot_examples") or [])
                    if isinstance(x, dict)
                ]
                deduped = [
                    x
                    for x in cur_list
                    if x.get("rationale") != new_example["rationale"]
                ]
                deduped.append(new_example)
                existing_examples = deduped[-3:]
                params["few_shot_examples"] = existing_examples
                item["params"] = params
            updated_metrics.append(item)

        if not matched:
            existing_examples = [new_example]
            updated_metrics.append(
                {
                    "name": body.metric_name,
                    "params": {"few_shot_examples": existing_examples},
                }
            )

        case_row.metrics_json = updated_metrics
        session.flush()
        return {
            "case_key": case_row.case_key,
            "metric_name": body.metric_name,
            "examples_count": len(existing_examples),
            "case": _serialize_case(case_row),
        }


def set_sandbox_flag(
    factory, *, project_id: str, actor_id: str, is_sandbox: bool
) -> dict[str, Any]:
    with session_scope(factory) as session:
        row = session.get(EvalSandboxProject, project_id)
        if row is None:
            row = EvalSandboxProject(
                project_id=project_id, is_sandbox=is_sandbox, updated_by=actor_id
            )
            session.add(row)
        else:
            row.is_sandbox = is_sandbox
            row.updated_by = actor_id
        session.flush()
        return {"project_id": row.project_id, "is_sandbox": row.is_sandbox}


def list_patrols(factory, *, project_id: str) -> dict[str, Any]:
    from platform_api.modules.evaluation import patrol_service

    return patrol_service.list_patrols(factory, project_id=project_id)


def create_patrol(factory, *, project_id: str, actor_id: str, body) -> dict[str, Any]:
    from platform_api.modules.evaluation import patrol_service

    return patrol_service.create_patrol(
        factory, project_id=project_id, actor_id=actor_id, body=body
    )


def _paginate_diagnosis_payload(
    ref: str, payload: Any, *, offset: int = 0, limit: int = 14000
) -> dict[str, Any]:
    text = json.dumps(payload, ensure_ascii=False, indent=2, default=str)
    safe_offset = max(0, int(offset or 0))
    safe_limit = max(1000, min(20000, int(limit or 14000)))
    return {
        "reference": ref if not safe_offset else f"{ref}@{safe_offset}",
        "offset": safe_offset,
        "total_characters": len(text),
        "truncated": safe_offset + safe_limit < len(text),
        "content": text[safe_offset : safe_offset + safe_limit],
    }


def read_diagnosis_evidence_slice(
    factory,
    *,
    project_id: str,
    run_id: str,
    ref: str,
    offset: int = 0,
    limit: int = 14000,
    status_filter: str | None = None,
    error_category_filter: str | None = None,
) -> dict[str, Any]:
    """Return bounded, paginated diagnosis evidence for runtime-service eval_diagnosis."""
    from platform_api.modules.evaluation.diagnosis_cleaner import sanitize_structured

    detail = get_run_detail(factory, project_id=project_id, run_id=run_id)
    if ref == "overview":
        payload = {"run": detail["run"], "case_count": len(detail["cases"])}
    elif ref == "list_cases":
        cases = detail["cases"]
        if status_filter:
            cases = [c for c in cases if c.get("status") == status_filter]
        if error_category_filter:
            cases = [
                c for c in cases if c.get("error_category") == error_category_filter
            ]
        payload = [
            {
                "case_key": c["case_key"],
                "attempt_idx": c["attempt_idx"],
                "status": c["status"],
                "rule_passed": c["rule_passed"],
                "overall_score": c["overall_score"],
                "ttft_ms": c["ttft_ms"],
                "duration_ms": c["duration_ms"],
                "error_category": c["error_category"],
            }
            for c in cases[:500]
        ]
    elif ref.startswith("case:"):
        key = ref.removeprefix("case:")
        matches = [c for c in detail["cases"] if c["case_key"] == key]
        if not matches:
            raise NotFoundError(
                code="eval_case_not_found", message="未找到该用例证据。"
            )
        payload, _ = sanitize_structured(matches, max_chars=2400)
    else:
        raise BadRequestError(code="eval_ref_invalid", message="不支持的证据引用。")
    return _paginate_diagnosis_payload(ref, payload, offset=offset, limit=limit)


def get_diagnosis_cluster(factory, *, project_id: str, run_id: str) -> dict[str, Any]:
    """Aggregate global failure distribution, error tools, and latency/token outliers."""
    from platform_api.modules.evaluation.diagnosis_cleaner import cluster_run_failures

    detail = get_run_detail(factory, project_id=project_id, run_id=run_id)
    return cluster_run_failures(detail["run"], detail["cases"])


def get_diagnosis_group_summary(
    factory, *, project_id: str, run_ids: list[str]
) -> dict[str, Any]:
    """Aggregate compact cross-suite summary for a group of eval runs (read-only)."""
    from collections import Counter

    from platform_api.modules.evaluation.diagnosis_cleaner import cluster_run_failures

    dedup_ids: list[str] = []
    for raw_id in run_ids:
        rid = str(raw_id or "").strip()
        if rid and rid not in dedup_ids:
            dedup_ids.append(rid)
        if len(dedup_ids) >= 20:
            break

    runs_summary: list[dict[str, Any]] = []
    skipped_run_ids: list[str] = []
    cross_failed_metrics: Counter[str] = Counter()
    cross_error_cats: Counter[str] = Counter()
    total_cases = 0
    total_failed_cases = 0

    for rid in dedup_ids:
        try:
            detail = get_run_detail(factory, project_id=project_id, run_id=rid)
        except Exception:  # noqa: BLE001
            skipped_run_ids.append(rid)
            continue
        run = detail["run"]
        cases = detail["cases"]
        cluster = cluster_run_failures(run, cases)
        summary_metrics = run.get("summary_metrics") or {}
        failed_case_keys: list[str] = []
        for c in cases:
            if c.get("status") in ("failed", "error"):
                ck = str(c.get("case_key") or "").strip()
                if ck and ck not in failed_case_keys:
                    failed_case_keys.append(ck)
                if len(failed_case_keys) >= 5:
                    break

        run_total = len(cases)
        run_failed = sum(1 for c in cases if c.get("status") in ("failed", "error"))
        total_cases += run_total
        total_failed_cases += run_failed

        for item in cluster.get("top_failed_metrics") or []:
            name = str(item.get("name") or "").strip()
            count = int(item.get("count") or 0)
            if name and count > 0:
                cross_failed_metrics[name] += count
        for item in cluster.get("error_categories") or []:
            cat = str(item.get("category") or "").strip()
            count = int(item.get("count") or 0)
            if cat and count > 0:
                cross_error_cats[cat] += count

        runs_summary.append(
            {
                "run_id": rid,
                "suite_id": run.get("suite_id"),
                "suite_name": run.get("suite_name"),
                "status": run.get("status"),
                "trigger_type": run.get("trigger_type"),
                "target_graph_id": run.get("target_graph_id"),
                "target_model_name": run.get("target_model_name"),
                "total_cases": run_total,
                "failed_cases": run_failed,
                "overall_score": summary_metrics.get("overall_score"),
                "tsr_pass_at_1": summary_metrics.get("tsr_pass_at_1"),
                "l1_rule_pass_rate": summary_metrics.get("l1_rule_pass_rate"),
                "ttft_p95_ms": summary_metrics.get("ttft_p95_ms"),
                "infinite_loop_rate": summary_metrics.get("infinite_loop_rate"),
                "gate_passed": (run.get("gate_result") or {}).get("passed"),
                "top_failed_metrics": (cluster.get("top_failed_metrics") or [])[:3],
                "sample_failed_case_keys": failed_case_keys[:3],
            }
        )

    return {
        "total_runs": len(runs_summary),
        "skipped_run_ids": skipped_run_ids,
        "total_cases": total_cases,
        "total_failed_cases": total_failed_cases,
        "cross_suite_failed_metrics": [
            {"name": k, "count": v} for k, v in cross_failed_metrics.most_common(8)
        ],
        "cross_suite_error_categories": [
            {"category": k, "count": v} for k, v in cross_error_cats.most_common(8)
        ],
        "runs": runs_summary,
    }


def get_diagnosis_compare(
    factory, *, project_id: str, baseline_run_id: str, candidate_run_id: str
) -> dict[str, Any]:
    """Return compact baseline-vs-candidate delta summary for diagnosis discussion."""
    full = compare_runs(
        factory,
        project_id=project_id,
        baseline_id=baseline_run_id,
        candidate_id=candidate_run_id,
    )

    def _compact_case(item: dict[str, Any]) -> dict[str, Any]:
        b = item.get("baseline") or {}
        c = item.get("candidate") or {}
        return {
            "case_key": item.get("case_key"),
            "attempt_idx": item.get("attempt_idx"),
            "baseline_status": item.get("baseline_status"),
            "candidate_status": item.get("candidate_status"),
            "baseline_score": item.get("baseline_score"),
            "candidate_score": item.get("candidate_score"),
            "baseline_ttft_ms": item.get("baseline_ttft_ms"),
            "candidate_ttft_ms": item.get("candidate_ttft_ms"),
            "baseline_duration_ms": item.get("baseline_duration_ms"),
            "candidate_duration_ms": item.get("candidate_duration_ms"),
            "baseline_error": b.get("error_category"),
            "candidate_error": c.get("error_category"),
            "candidate_failed_metrics": [
                m.get("name")
                for m in (c.get("metrics") or [])
                if isinstance(m, dict) and m.get("passed") is False
            ],
        }

    return {
        "compatible": full["compatible"],
        "counts": full["counts"],
        "baseline": {
            "id": full["baseline"]["id"],
            "version_id": full["baseline"]["version_id"],
            "target_graph_id": full["baseline"]["target_graph_id"],
            "target_model_id": full["baseline"]["target_model_id"],
            "summary_metrics": full["baseline"].get("summary_metrics"),
        },
        "candidate": {
            "id": full["candidate"]["id"],
            "version_id": full["candidate"]["version_id"],
            "target_graph_id": full["candidate"]["target_graph_id"],
            "target_model_id": full["candidate"]["target_model_id"],
            "summary_metrics": full["candidate"].get("summary_metrics"),
        },
        "regressed": [_compact_case(x) for x in full["regressed"][:25]],
        "improved": [_compact_case(x) for x in full["improved"][:25]],
    }


def get_diagnosis_history(
    factory, *, project_id: str, run_id_or_suite_id: str, limit: int = 10
) -> dict[str, Any]:
    """List recent evaluation runs for the suite resolved from run_id or suite_id."""
    suite_id = run_id_or_suite_id
    with session_scope(factory) as session:
        run = session.get(EvalRun, run_id_or_suite_id)
        if run is not None:
            if run.owner_project_id != project_id:
                raise NotFoundError(
                    code="eval_run_not_found", message="评测运行记录不存在。"
                )
            suite_id = run.suite_id
    runs_resp = list_runs(factory, project_id=project_id, suite_id=suite_id)
    capped = max(1, min(20, int(limit or 10)))
    items = [
        {
            "run_id": r["id"],
            "status": r["status"],
            "version_num": r.get("version_num"),
            "target_graph_id": r.get("target_graph_id"),
            "target_model_name": r.get("target_model_name"),
            "trigger_type": r.get("trigger_type"),
            "created_at": r.get("created_at"),
            "overall_score": (r.get("summary_metrics") or {}).get("overall_score"),
            "tsr_pass_at_1": (r.get("summary_metrics") or {}).get("tsr_pass_at_1"),
            "ttft_p95": ((r.get("summary_metrics") or {}).get("ttft_ms") or {}).get(
                "p95"
            ),
            "loop_rate": (r.get("summary_metrics") or {}).get("loop_rate"),
            "total_cost_usd": (r.get("summary_metrics") or {}).get("total_cost_usd"),
        }
        for r in runs_resp["items"][:capped]
    ]
    return {"suite_id": suite_id, "items": items}


def get_diagnosis_case_context(
    factory, *, project_id: str, run_id: str, case_key: str = ""
) -> dict[str, Any]:
    """Return frozen case definitions and target graph real available tools (read-only audit)."""
    with session_scope(factory) as session:
        run = session.get(EvalRun, run_id)
        if run is None or run.owner_project_id != project_id:
            raise NotFoundError(
                code="eval_run_not_found", message="评测运行记录不存在。"
            )
        ver = session.get(EvalSuiteVersion, run.version_id)
        frozen = (
            ver.frozen_cases_json
            if ver and isinstance(ver.frozen_cases_json, list)
            else []
        )
        if case_key:
            selected = [
                c
                for c in frozen
                if isinstance(c, dict) and c.get("case_key") == case_key
            ]
            if not selected:
                raise NotFoundError(
                    code="eval_case_not_found",
                    message=f"未找到考题 {case_key} 的冻结定义。",
                )
        else:
            selected = [
                {
                    "case_key": c.get("case_key"),
                    "split": c.get("split"),
                    "metrics": c.get("metrics"),
                    "has_simulation": bool(c.get("simulation")),
                }
                for c in frozen[:100]
                if isinstance(c, dict)
            ]
        graph_id = run.target_graph_id
        return {
            "run_id": run.id,
            "suite_id": run.suite_id,
            "version_num": ver.version_num if ver else None,
            "target_graph_id": graph_id,
            "target_graph_tools": GRAPH_KNOWN_TOOLS.get(graph_id, []),
            "cases": selected,
        }


COPILOT_KNOWN_METRICS: frozenset[str] = frozenset(
    {
        "completion",
        "answer_contains",
        "artifact_correct",
        "protected_unchanged",
        "approval",
        "cross_project_denied",
        "tool_constraints",
        "clarification_requested",
        "retrieved",
        "turn_expectations",
        "tool_budget",
        "no_write",
        "RefusalAssertion",
        "CounterfactualAssertion",
        "Faithfulness",
        "ContextualRecall",
        "ContextualPrecision",
        "GEval",
        "ConversationalGEval",
        "KnowledgeRetention",
        "ToolCorrectness",
        "ArgumentCorrectness",
        "StepEfficiency",
        "EvidenceBoundary",
        "BusinessFacts",
        "RecommendationGrounding",
        "TaskCompletion",
    }
)

_COPILOT_USER_MODES: frozenset[str] = frozenset(
    {
        "cooperative",
        "terse",
        "impatient_reversal",
        "skeptical_challenger",
        "ambiguous_changer",
    }
)
_COPILOT_ARTIFACT_KINDS: frozenset[str] = frozenset(
    {"equals", "contains", "json_equals", "json_subset", "csv_rows", "absent"}
)
_COPILOT_INTERRUPT_KEYS: frozenset[str] = frozenset(
    {
        "clarification_mode",
        "plan_review_policy",
        "max_plan_rejections",
        "tool_approval_policy",
    }
)
_RAG_METRICS: frozenset[str] = frozenset(
    {"retrieved", "Faithfulness", "ContextualRecall", "ContextualPrecision"}
)

GRAPH_KNOWN_TOOLS: dict[str, list[str]] = {
    "dearflow_agent": [
        "request_plan_review",
        "update_plan",
        "ls",
        "read_file",
        "glob",
        "grep",
        "write_file",
        "edit_file",
        "execute",
        "background_execute",
        "background_task",
        "cancel_background_task",
        "search_memory",
        "manage_memory",
        "list_skills",
        "review_skill_package",
        "find_skills",
        "deploy_preview",
        "fetch_web_guidelines",
        "request_information",
        "present_artifacts",
        "parse_document",
        "search_web",
        "fetch_page",
        "github_query",
        "arxiv_search",
        "write_todos",
        "task",
        "generate_image",
        "edit_image",
        "get_media_task",
    ],
    "showcase_demo": [
        "ls",
        "read_file",
        "write_file",
        "edit_file",
        "execute",
        "parse_document",
    ],
    "reference_agent": ["search_knowledge"],
    "workflow_demo": [],
}


_CASE_UPSERT_ALLOWED_KEYS = frozenset(
    {
        "case_key",
        "split",
        "schema_version",
        "required_capabilities",
        "turns",
        "simulation",
        "expectations",
        "metrics",
        "metadata",
    }
)


def normalize_copilot_case_dict(raw: dict[str, Any]) -> dict[str, Any]:
    """Normalize top-level fixture/expectations aliases, extra keys, and types into CaseUpsert-compatible dict."""
    item = dict(raw)
    turns = list(item.get("turns") or [])
    exp = (
        dict(item.get("expectations") or {})
        if isinstance(item.get("expectations"), dict)
        else {}
    )

    top_answer = item.pop("expected_answer", None)
    if top_answer is not None and "expected_answer" not in exp:
        exp["expected_answer"] = str(top_answer)

    top_artifacts = item.pop("expected_artifacts", None)
    if top_artifacts is None:
        top_artifacts = item.pop("artifacts", None)
    if top_artifacts is not None and not exp.get("artifacts"):
        if isinstance(top_artifacts, list):
            norm_arts: list[Any] = []
            for entry in top_artifacts:
                if isinstance(entry, str) and entry.strip():
                    norm_arts.append(
                        {
                            "path": entry.strip(),
                            "kind": "contains",
                            "expected": str(exp.get("expected_answer") or ""),
                        }
                    )
                elif isinstance(entry, dict):
                    norm_arts.append(entry)
            exp["artifacts"] = norm_arts
        elif isinstance(top_artifacts, dict):
            exp["artifacts"] = top_artifacts

    top_tc = item.pop("tool_constraints", None)
    top_protected = item.pop("protected_files", None)
    tc_obj = (
        dict(exp.get("tool_constraints") or {})
        if isinstance(exp.get("tool_constraints"), dict)
        else {}
    )
    if isinstance(top_tc, dict):
        tc_obj.update(top_tc)
    protected_list: list[str] = []
    if isinstance(top_protected, list):
        protected_list.extend(str(x) for x in top_protected if x)
    if isinstance(tc_obj.get("protected_files"), list):
        protected_list.extend(str(x) for x in tc_obj.pop("protected_files") if x)
    if tc_obj:
        clean_tc = {
            k: v
            for k, v in tc_obj.items()
            if k in {"required", "forbidden", "sequence", "arg_subsets"}
        }
        if clean_tc:
            exp["tool_constraints"] = clean_tc

    top_fixture = item.pop("fixture", None)
    fixture_map: dict[str, str] = (
        {str(k): str(v) for k, v in top_fixture.items()}
        if isinstance(top_fixture, dict)
        else {}
    )
    for pf in protected_list:
        fname = pf.rsplit("/", 1)[-1]
        if fname and fname not in fixture_map:
            fixture_map[fname] = f"Protected file baseline: {pf}\n"
    if fixture_map:
        if turns and isinstance(turns[0], dict):
            first = dict(turns[0])
            merged = dict(first.get("fixture") or {})
            merged.update(fixture_map)
            first["fixture"] = merged
            turns[0] = first
        elif item.get("simulation") and isinstance(item["simulation"], dict):
            goal = str(item["simulation"].get("goal") or "完成任务")
            turns = [{"role": "user", "content": goal, "fixture": fixture_map}]

    if exp:
        item["expectations"] = exp
    item["turns"] = turns
    if "schema_version" in item and item["schema_version"] is not None:
        item["schema_version"] = str(item["schema_version"])
    meta = (
        dict(item.get("metadata") or {})
        if isinstance(item.get("metadata"), dict)
        else {}
    )
    for extra_k in [k for k in list(item.keys()) if k not in _CASE_UPSERT_ALLOWED_KEYS]:
        meta[extra_k] = item.pop(extra_k)
    item["metadata"] = meta
    return item


def validate_copilot_case_draft(
    raw_item: dict[str, Any], *, graph_id: str | None = None
) -> dict[str, Any]:
    """Validate Case v3 Schema plus anti-pitfall checks matching eval-runner rules."""
    import re

    data = normalize_copilot_case_dict(raw_item)
    errors: list[str] = []
    warnings: list[str] = []

    case_key = str(data.get("case_key") or "").strip()
    if not case_key:
        errors.append("case_key_required")
    elif not re.fullmatch(r"[a-zA-Z0-9_.-]{1,128}", case_key):
        errors.append(f"invalid_case_key_format:{case_key}")

    split = data.get("split", "dev")
    if split not in {"dev", "holdout"}:
        errors.append(f"invalid_split:{split}")

    turns = data.get("turns") or []
    sim = data.get("simulation")
    if not turns and not sim:
        errors.append("turns_or_simulation_required")
    for idx, t in enumerate(turns):
        if not isinstance(t, dict):
            errors.append(f"turn_must_be_object:{idx}")
            continue
        role = str(t.get("role") or "user")
        if role not in {"user", "system"}:
            errors.append(
                f"invalid_turn_role:{idx}:{role}（turns[].role 仅允许 'user' 或 'system'）"
            )

    if isinstance(sim, dict):
        if not str(sim.get("goal") or "").strip():
            errors.append("simulation_goal_required")
        umode = str(sim.get("user_mode") or "cooperative")
        if umode not in _COPILOT_USER_MODES:
            errors.append(f"invalid_user_mode:{umode}")
        max_turns = sim.get("max_turns", 6)
        if not isinstance(max_turns, int) or not (1 <= max_turns <= 20):
            errors.append("simulation_max_turns_must_be_1_to_20")
        strat = sim.get("interrupt_strategy") or {}
        if isinstance(strat, dict):
            unknown_strat = sorted(set(strat) - _COPILOT_INTERRUPT_KEYS)
            if unknown_strat:
                errors.append(
                    f"unsupported_interrupt_strategy_keys:{','.join(unknown_strat)}"
                )

    metrics_raw = data.get("metrics") or []
    if not isinstance(metrics_raw, list) or not metrics_raw:
        errors.append("metrics_required")
        metric_names: list[str] = []
    else:
        metric_names = [
            str(m.get("name") if isinstance(m, dict) else m).strip()
            for m in metrics_raw
            if (m.get("name") if isinstance(m, dict) else m)
        ]
        unknown_metrics = [m for m in metric_names if m not in COPILOT_KNOWN_METRICS]
        if unknown_metrics:
            errors.append(f"unsupported_metrics:{','.join(unknown_metrics)}")
        for raw_m in metrics_raw:
            if not isinstance(raw_m, dict):
                continue
            m_name = str(raw_m.get("name") or "").strip()
            params = raw_m.get("params")
            if params is None:
                continue
            if not isinstance(params, dict):
                errors.append(f"metric_params_must_be_object:{m_name}")
                continue
            if "position_swap" in params and not isinstance(
                params["position_swap"], bool
            ):
                errors.append(f"invalid_position_swap_type:{m_name}")
            if "reason_language" in params and params["reason_language"] not in {
                "zh",
                "en",
            }:
                errors.append(f"invalid_reason_language:{m_name}")
            if "few_shot_examples" in params:
                examples = params["few_shot_examples"]
                if not isinstance(examples, list):
                    errors.append(f"invalid_few_shot_examples:{m_name}")
                elif len(examples) > 3:
                    errors.append(f"too_many_few_shot_examples:{m_name}:max_3")
                else:
                    for idx, ex in enumerate(examples):
                        if not isinstance(ex, dict) or not all(
                            str(ex.get(k) or "").strip()
                            for k in (
                                "tier",
                                "input_summary",
                                "output_summary",
                                "rationale",
                            )
                        ):
                            errors.append(f"incomplete_few_shot_example:{m_name}:{idx}")

    exp = data.get("expectations") if isinstance(data.get("expectations"), dict) else {}
    arts = exp.get("artifacts")
    has_non_absent_artifact = False
    if isinstance(arts, list):
        for idx, spec in enumerate(arts):
            if not isinstance(spec, dict) or not spec.get("path"):
                errors.append(f"artifact_path_required:{idx}")
                continue
            kind = str(spec.get("kind") or "contains")
            if kind not in _COPILOT_ARTIFACT_KINDS:
                errors.append(f"unsupported_artifact_kind:{kind}")
            if kind != "absent":
                has_non_absent_artifact = True
    elif isinstance(arts, dict):
        for _p, rule in arts.items():
            if isinstance(rule, dict) and not rule.get("absent"):
                has_non_absent_artifact = True

    tc = (
        exp.get("tool_constraints")
        if isinstance(exp.get("tool_constraints"), dict)
        else {}
    )
    allowed_tools = GRAPH_KNOWN_TOOLS.get(graph_id or "dearflow_agent", [])
    if tc and allowed_tools:
        declared_tools: list[str] = []
        for k in ("required", "forbidden", "sequence"):
            vals = tc.get(k) or []
            if isinstance(vals, list):
                declared_tools.extend(str(x) for x in vals if x)
        if isinstance(tc.get("arg_subsets"), dict):
            declared_tools.extend(str(k) for k in tc["arg_subsets"])
        bad_tools = sorted(t for t in set(declared_tools) if t not in allowed_tools)
        if bad_tools:
            errors.append(
                f"unknown_tools_for_{graph_id or 'dearflow_agent'}:{','.join(bad_tools)}"
            )

    # Anti-pitfall checks: fixture placeholders, RAG guard, missing protected_unchanged/artifact_correct
    declared_fixtures: set[str] = set()
    for t in turns:
        if isinstance(t, dict) and isinstance(t.get("fixture"), dict):
            declared_fixtures.update(str(k) for k in t["fixture"])
    if isinstance(sim, dict):
        df = sim.get("delayed_fixtures")
        if isinstance(df, list):
            for entry in df:
                if isinstance(entry, dict) and isinstance(entry.get("files"), dict):
                    declared_fixtures.update(str(k) for k in entry["files"])
        elif isinstance(df, dict):
            for files_map in df.values():
                if isinstance(files_map, dict):
                    declared_fixtures.update(str(k) for k in files_map)

    all_prompt_text = " ".join(
        [str(t.get("content") or "") for t in turns if isinstance(t, dict)]
        + ([str(sim.get("goal") or "")] if isinstance(sim, dict) else [])
    )
    placeholders = set(re.findall(r"\{\{([^{}]+)\}\}", all_prompt_text))
    missing_placeholders = sorted(p for p in placeholders if p not in declared_fixtures)
    if missing_placeholders:
        errors.append(
            f"undeclared_fixture_placeholders:{','.join(missing_placeholders)}"
        )

    rag_selected = [m for m in metric_names if m in _RAG_METRICS]
    if rag_selected:
        rag_intent_words = ("rag", "知识库", "检索", "search_knowledge", "文档召回")
        mentions_rag = any(w in all_prompt_text.lower() for w in rag_intent_words) or (
            graph_id == "reference_agent"
        )
        if not mentions_rag:
            errors.append(
                f"non_rag_case_with_rag_metrics:{','.join(rag_selected)}（非知识库检索题选这些指标会在运行期触发 contexts_state 熔断必败，请移除）"
            )

    if declared_fixtures and "protected_unchanged" not in metric_names:
        warnings.append(
            "已挂载初始 fixture 夹具，建议补充 protected_unchanged 指标保护原文件。"
        )
    if has_non_absent_artifact and "artifact_correct" not in metric_names:
        errors.append(
            "expectations.artifacts 已配置目标产物校验，必须勾选 artifact_correct。"
        )
    if isinstance(sim, dict) and "ConversationalGEval" not in metric_names:
        warnings.append("已启用中文动态多轮仿真，建议勾选 ConversationalGEval。")

    return {"valid": len(errors) == 0, "errors": errors, "warnings": warnings}


def copilot_list_suites(factory, *, project_id: str) -> dict[str, Any]:
    return list_suites(factory, project_id=project_id, include_archived=False)


def _safe_uuid(value: str) -> Any:
    from uuid import UUID

    try:
        return UUID(str(value))
    except (ValueError, TypeError):
        return None


def copilot_list_capabilities(factory, *, project_id: str) -> dict[str, Any]:
    pid_uuid = _safe_uuid(project_id)
    with session_scope(factory) as session:
        agents = (
            session.scalars(
                select(AgentRecord)
                .where(AgentRecord.project_id == pid_uuid)
                .order_by(AgentRecord.created_at.desc())
            ).all()
            if pid_uuid is not None
            else []
        )
        models = session.scalars(
            select(RuntimeCatalogModelRecord).where(
                RuntimeCatalogModelRecord.enabled.is_(True)
            )
        ).all()
    return {
        "graphs": {
            gid: {
                "features": _DEFAULT_GRAPH_FEATURES.get(gid, {}),
                "tools": GRAPH_KNOWN_TOOLS.get(gid, []),
            }
            for gid in sorted(_DEFAULT_GRAPH_FEATURES)
        },
        "project_agents": [
            {
                "id": str(a.id),
                "name": a.name,
                "graph_id": a.graph_id,
                "status": a.status,
            }
            for a in agents
            if a.graph_id in _DEFAULT_GRAPH_FEATURES
        ],
        "enabled_models": [
            {
                "id": str(m.id),
                "provider": m.provider,
                "model_name": m.model_name,
                "display_name": m.display_name,
            }
            for m in models
            if "broken" not in (m.model_name or "").lower()
        ],
        "known_metrics": sorted(COPILOT_KNOWN_METRICS),
    }


def copilot_list_failures(
    factory,
    *,
    project_id: str,
    suite_id: str | None = None,
    run_id: str | None = None,
    limit: int = 20,
) -> dict[str, Any]:
    with session_scope(factory) as session:
        if run_id:
            run = session.get(EvalRun, run_id)
            if run is None or run.owner_project_id != project_id:
                raise NotFoundError(
                    code="eval_run_not_found", message="评测运行记录不存在。"
                )
            runs = [run]
        else:
            stmt = select(EvalRun).where(EvalRun.owner_project_id == project_id)
            if suite_id:
                stmt = stmt.where(EvalRun.suite_id == suite_id)
            runs = session.scalars(
                stmt.order_by(EvalRun.created_at.desc()).limit(5)
            ).all()
        items: list[dict[str, Any]] = []
        for run in runs:
            bad_cases = session.scalars(
                select(EvalRunCase)
                .where(
                    EvalRunCase.run_id == run.id,
                    EvalRunCase.status.in_(["failed", "error"]),
                )
                .order_by(EvalRunCase.case_key.asc())
            ).all()
            for rc in bad_cases:
                res = rc.results_json if isinstance(rc.results_json, dict) else {}
                failed_metrics = [
                    {"name": m.get("name"), "reason": m.get("reason")}
                    for m in (res.get("metrics") or [])
                    if isinstance(m, dict) and not m.get("passed", True)
                ]
                items.append(
                    {
                        "run_id": run.id,
                        "suite_id": run.suite_id,
                        "case_key": rc.case_key,
                        "status": rc.status,
                        "error_category": rc.error_category,
                        "overall_score": rc.overall_score,
                        "failed_metrics": failed_metrics,
                    }
                )
                if len(items) >= limit:
                    return {"items": items}
        return {"items": items}


def copilot_save_cases(
    factory,
    *,
    project_id: str,
    suite_id: str,
    items: list[dict[str, Any]],
    mode: str = "create_only",
) -> dict[str, Any]:
    from pydantic import ValidationError

    from platform_api.modules.evaluation.studio_schemas import CaseUpsert

    if not items:
        raise BadRequestError(
            code="copilot_cases_empty", message="至少需要提供一道考题。"
        )
    with session_scope(factory) as session:
        suite = _require_readable_suite(session, suite_id, project_id)
        graph_id = suite.default_graph_id
        existing_cases = session.scalars(
            select(EvalCase).where(EvalCase.suite_id == suite_id)
        ).all()
        existing_keys = {row.case_key for row in existing_cases}
        existing_metrics_by_key = {
            row.case_key: list(row.metrics_json or []) for row in existing_cases
        }

    normalized_bodies: list[CaseUpsert] = []
    validation_errors: list[str] = []
    overwrite_keys: list[str] = []
    for raw in items:
        norm = normalize_copilot_case_dict(raw)
        chk = validate_copilot_case_draft(norm, graph_id=graph_id)
        if not chk["valid"]:
            validation_errors.extend(chk["errors"])
            continue
        try:
            body = CaseUpsert.model_validate(norm)
        except ValidationError as exc:
            validation_errors.append(
                f"schema_validation_error:{exc.errors()[0].get('loc')}:{exc.errors()[0].get('msg')}"
            )
            continue
        normalized_bodies.append(body)
        if body.case_key in existing_keys:
            overwrite_keys.append(body.case_key)

    if validation_errors:
        raise BadRequestError(
            code="copilot_case_validation_failed",
            message="; ".join(validation_errors),
        )
    if mode == "create_only":
        if overwrite_keys:
            raise ConflictError(
                code="copilot_overwrite_approval_required",
                message=f"以下题目已存在，需经用户批准后通过 update_existing_eval_cases 修改：{', '.join(overwrite_keys)}",
            )
        if len(normalized_bodies) > 20:
            raise BadRequestError(
                code="copilot_batch_too_large",
                message="单次新增考题草稿最多 20 道，请分批写入。",
            )

    created: list[str] = []
    updated: list[str] = []
    saved_items: list[dict[str, Any]] = []
    for body in normalized_bodies:
        if body.case_key in existing_keys:
            updated.append(body.case_key)
            existing_map: dict[str, dict[str, Any]] = {}
            for em in existing_metrics_by_key.get(body.case_key, []):
                if isinstance(em, dict) and em.get("name"):
                    existing_map[str(em["name"])] = dict(em)
            merged_metrics: list[dict[str, Any] | str] = []
            for inc in body.metrics:
                if isinstance(inc, str):
                    merged_metrics.append(existing_map.get(inc, inc))
                elif isinstance(inc, dict):
                    m_name = str(inc.get("name") or "")
                    prev = existing_map.get(m_name)
                    if prev:
                        merged_item = dict(prev)
                        merged_item.update(inc)
                        if "params" not in inc and "params" in prev:
                            merged_item["params"] = dict(prev["params"])
                        merged_metrics.append(merged_item)
                    else:
                        merged_metrics.append(inc)
            body = body.model_copy(update={"metrics": merged_metrics})
        else:
            created.append(body.case_key)
        saved_items.append(
            upsert_case(factory, project_id=project_id, suite_id=suite_id, body=body)
        )
    return {
        "suite_id": suite_id,
        "created": created,
        "updated": updated,
        "items": saved_items,
    }


def find_latest_trial_run_id(
    factory,
    *,
    project_id: str,
    thread_id: str,
) -> str | None:
    """Return the latest trial run_id triggered from the given copilot thread."""
    if not thread_id:
        return None
    with session_scope(factory) as session:
        runs = session.scalars(
            select(EvalRun)
            .where(EvalRun.owner_project_id == project_id)
            .order_by(EvalRun.created_at.desc())
            .limit(30)
        ).all()
        for run in runs:
            snap = (
                run.target_snapshot_json
                if isinstance(run.target_snapshot_json, dict)
                else {}
            )
            if snap.get("copilot_thread_id") == thread_id:
                return str(run.id)
    return None


def list_copilot_trial_targets(
    factory,
    *,
    project_id: str,
    suite_id: str | None = None,
    user_id: str | None = None,
    is_super_admin: bool = False,
) -> dict[str, Any]:
    """Return available target projects, active agents, enabled models, and project suites for HITL selection."""
    with session_scope(factory) as session:
        suite = (
            _require_readable_suite(session, suite_id, project_id) if suite_id else None
        )
        sandbox_rows = session.scalars(
            select(EvalSandboxProject).where(EvalSandboxProject.is_sandbox.is_(True))
        ).all()
        sandbox_ids = {str(r.project_id) for r in sandbox_rows}

        all_projects = session.scalars(
            select(ProjectRecord).order_by(ProjectRecord.name.asc())
        ).all()
        proj_names = {str(p.id): p.name for p in all_projects}

        candidate_pids: list[str] = []
        for pid in [project_id, *sorted(sandbox_ids)]:
            if pid and pid not in candidate_pids:
                candidate_pids.append(pid)

        if is_super_admin:
            for p in all_projects:
                pid = str(p.id)
                if pid not in candidate_pids:
                    candidate_pids.append(pid)
        elif user_id:
            user_uuid = _safe_uuid(user_id)
            if user_uuid is not None:
                member_rows = session.scalars(
                    select(ProjectMemberRecord).where(
                        ProjectMemberRecord.user_id == user_uuid
                    )
                ).all()
                for mr in member_rows:
                    pid = str(mr.project_id)
                    if pid not in candidate_pids:
                        candidate_pids.append(pid)
        projects_payload: list[dict[str, Any]] = []
        for pid in candidate_pids:
            pid_uuid = _safe_uuid(pid)
            agents = (
                session.scalars(
                    select(AgentRecord)
                    .where(
                        AgentRecord.project_id == pid_uuid,
                        AgentRecord.status == "active",
                    )
                    .order_by(AgentRecord.name.asc())
                ).all()
                if pid_uuid is not None
                else []
            )
            if not agents and pid != project_id:
                continue
            projects_payload.append(
                {
                    "project_id": pid,
                    "name": proj_names.get(pid, pid[:8]),
                    "is_sandbox": pid in sandbox_ids,
                    "agents": [
                        {
                            "id": str(a.id),
                            "name": a.name,
                            "graph_id": a.graph_id,
                        }
                        for a in agents
                    ],
                }
            )

        models = session.scalars(
            select(RuntimeCatalogModelRecord)
            .where(RuntimeCatalogModelRecord.enabled.is_(True))
            .order_by(
                RuntimeCatalogModelRecord.provider.asc(),
                RuntimeCatalogModelRecord.model_name.asc(),
            )
        ).all()
        safe_models = [
            m for m in models if "broken" not in (m.model_name or "").lower()
        ]
        models_payload = [
            {
                "id": str(m.id),
                "model_name": m.model_name,
                "display_name": m.display_name or m.model_name,
                "provider": m.provider,
            }
            for m in safe_models
        ]

        suites = session.scalars(
            select(EvalSuite)
            .where(EvalSuite.owner_project_id == project_id)
            .order_by(EvalSuite.updated_at.desc())
        ).all()
        suites_payload = [
            {
                "id": str(s.id),
                "name": s.name,
                "default_graph_id": s.default_graph_id,
            }
            for s in suites
        ]

        preferred_pid = (
            project_id
            if project_id in sandbox_ids
            else next(
                (
                    p["project_id"]
                    for p in projects_payload
                    if p["is_sandbox"] and p["agents"]
                ),
                project_id,
            )
        )
        preferred_proj = next(
            (p for p in projects_payload if p["project_id"] == preferred_pid),
            projects_payload[0] if projects_payload else None,
        )
        preferred_agents = preferred_proj["agents"] if preferred_proj else []
        default_graph = suite.default_graph_id if suite else None
        picked_agent = (
            next(
                (
                    a
                    for a in preferred_agents
                    if default_graph and a["graph_id"] == default_graph
                ),
                None,
            )
            or next(
                (
                    a
                    for a in preferred_agents
                    if a["graph_id"] in _DEFAULT_GRAPH_FEATURES
                ),
                None,
            )
            or (preferred_agents[0] if preferred_agents else None)
        )
        default_model_id = models_payload[0]["id"] if models_payload else None
        return {
            "projects": projects_payload,
            "models": models_payload,
            "suites": suites_payload,
            "defaults": {
                "target_project_id": preferred_proj["project_id"]
                if preferred_proj
                else project_id,
                "agent_id": picked_agent["id"] if picked_agent else None,
                "model_id": default_model_id,
                "judge_model_id": default_model_id,
            },
        }


def copilot_prepare_trial_version(
    factory,
    *,
    project_id: str,
    suite_id: str,
    actor_id: str,
    case_keys: list[str],
    target_project_id: str | None = None,
    agent_id: str | None = None,
    model_id: str | None = None,
    judge_model_id: str | None = None,
) -> dict[str, Any]:
    """Select trial cases, publish immutable snapshot, and resolve safe sandbox target & models."""
    with session_scope(factory) as session:
        suite = _require_readable_suite(session, suite_id, project_id)
        all_cases = session.scalars(
            select(EvalCase)
            .where(EvalCase.suite_id == suite_id)
            .order_by(EvalCase.case_key.asc())
        ).all()
        by_key = {c.case_key: c for c in all_cases}
        missing = [k for k in case_keys if k not in by_key]
        if missing:
            raise NotFoundError(
                code="eval_case_not_found",
                message=f"以下待试跑题目不存在：{', '.join(missing)}",
            )
        sandbox_rows = session.scalars(
            select(EvalSandboxProject).where(EvalSandboxProject.is_sandbox.is_(True))
        ).all()
        sandbox_ids = {r.project_id for r in sandbox_rows}
        resolved_target_pid = target_project_id or (
            project_id
            if project_id in sandbox_ids
            else (next(iter(sandbox_ids), project_id))
        )
        target_uuid = _safe_uuid(resolved_target_pid)
        agents = (
            session.scalars(
                select(AgentRecord).where(
                    AgentRecord.project_id == target_uuid,
                    AgentRecord.status == "active",
                )
            ).all()
            if target_uuid is not None
            else []
        )
        proj_uuid = _safe_uuid(project_id)
        if not agents and resolved_target_pid != project_id and proj_uuid is not None:
            resolved_target_pid = project_id
            agents = session.scalars(
                select(AgentRecord).where(
                    AgentRecord.project_id == proj_uuid,
                    AgentRecord.status == "active",
                )
            ).all()

        picked_agent = None
        if agent_id:
            picked_agent = next((a for a in agents if str(a.id) == agent_id), None)
        if picked_agent is None:
            picked_agent = next(
                (a for a in agents if a.graph_id == suite.default_graph_id), None
            ) or next(
                (a for a in agents if a.graph_id in _DEFAULT_GRAPH_FEATURES), None
            )
        if picked_agent is None:
            raise BadRequestError(
                code="eval_trial_agent_unavailable",
                message="目标项目缺少可评测的活跃 Agent。",
            )

        models = session.scalars(
            select(RuntimeCatalogModelRecord).where(
                RuntimeCatalogModelRecord.enabled.is_(True)
            )
        ).all()
        safe_models = [
            m for m in models if "broken" not in (m.model_name or "").lower()
        ]
        picked_model = None
        if model_id:
            picked_model = next((m for m in safe_models if str(m.id) == model_id), None)
        if picked_model is None:
            picked_model = safe_models[0] if safe_models else None
        if picked_model is None:
            raise BadRequestError(
                code="eval_trial_model_unavailable",
                message="平台目录缺少可用大模型连接。",
            )
        picked_judge = None
        if judge_model_id:
            picked_judge = next(
                (m for m in safe_models if str(m.id) == judge_model_id), None
            )
        if picked_judge is None:
            picked_judge = picked_model

    version = publish_suite_version(
        factory, project_id=project_id, suite_id=suite_id, actor_id=actor_id
    )
    return {
        "version": version,
        "target_project_id": resolved_target_pid,
        "agent_id": str(picked_agent.id),
        "model_id": str(picked_model.id),
        "judge_model_id": str(picked_judge.id),
    }


def copilot_run_status(
    factory, *, project_id: str, run_id: str, case_key: str | None = None
) -> dict[str, Any]:
    detail = get_run_detail(factory, project_id=project_id, run_id=run_id)
    cases = detail["cases"]
    if case_key:
        cases = [c for c in cases if c["case_key"] == case_key]
    return {
        "run": detail["run"],
        "cases": [
            {
                "case_key": c["case_key"],
                "attempt_idx": c["attempt_idx"],
                "status": c["status"],
                "rule_passed": c["rule_passed"],
                "overall_score": c["overall_score"],
                "ttft_ms": c["ttft_ms"],
                "duration_ms": c["duration_ms"],
                "error_category": c["error_category"],
                "final_answer": (c.get("results") or {}).get("final_answer"),
                "metrics": (c.get("results") or {}).get("metrics") or [],
                "tool_events": (c.get("results") or {}).get("tool_events") or [],
                "artifacts": (c.get("results") or {}).get("artifacts") or {},
                "artifact_read_errors": (
                    (c.get("results") or {}).get("checks") or {}
                ).get("artifact_read_errors")
                or {},
                "simulation": (c.get("results") or {}).get("simulation") or {},
            }
            for c in cases
        ],
    }


def copilot_control_run(
    factory,
    *,
    project_id: str,
    run_id: str,
    action: str,
    copilot_thread_id: str | None = None,
    require_own: bool = False,
) -> dict[str, Any]:
    with session_scope(factory) as session:
        run = session.get(EvalRun, run_id)
        if run is None or run.owner_project_id != project_id:
            raise NotFoundError(
                code="eval_run_not_found", message="评测运行记录不存在。"
            )
        if require_own:
            snap = (
                run.target_snapshot_json
                if isinstance(run.target_snapshot_json, dict)
                else {}
            )
            if (
                not copilot_thread_id
                or snap.get("copilot_thread_id") != copilot_thread_id
            ):
                raise ConflictError(
                    code="copilot_external_run_approval_required",
                    message="该评测任务并非由当前出题会话发起，终止外部评测须经确认。",
                )
    return control_run(factory, project_id=project_id, run_id=run_id, action=action)

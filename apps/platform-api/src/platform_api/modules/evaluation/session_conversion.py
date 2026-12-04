"""Native evaluation studio session-to-case collection, sanitization, and AI conversion."""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from platform_api.core.context.models import ActorContext
from platform_api.core.db import session_scope
from platform_api.core.errors import BadRequestError, PlatformApiError
from platform_api.modules.evaluation import materials, studio_service
from platform_api.modules.evaluation.studio_schemas import CaseUpsert
from platform_api.modules.notifications.repository import (
    SqlAlchemyNotificationsRepository,
)
from platform_api.modules.notifications.schemas import (
    NotificationCategory,
    NotificationLevel,
)
from platform_api.modules.notifications.service import NotificationService

logger = logging.getLogger(__name__)

_MAX_MESSAGE_CHARS = 4000
_MAX_TOOL_MSG_CHARS = 1000
_MAX_TOOL_ARGS_CHARS = 400
_MAX_FILE_CHARS = 12000
_MAX_TOTAL_FILES_CHARS = 48000
_TASK_TTL_SECONDS = 24 * 3600
_MAX_TASKS = 500
_AI_BATCH_SIZE = 2


def _message_text(content: Any, *, limit: int = _MAX_MESSAGE_CHARS) -> str:
    if isinstance(content, str):
        text = content
    elif isinstance(content, list):
        parts: list[str] = []
        for blk in content:
            if isinstance(blk, dict) and isinstance(blk.get("text"), str):
                parts.append(blk["text"])
            elif isinstance(blk, str):
                parts.append(blk)
        text = "\n".join(parts) if parts else json.dumps(content, ensure_ascii=False)
    elif content is None:
        text = ""
    else:
        text = json.dumps(content, ensure_ascii=False)
    text = text.strip()
    if len(text) > limit:
        return text[:limit] + "\n...[truncated]"
    return text


def _truncate_files_map(raw_files: Any) -> dict[str, str]:
    if not isinstance(raw_files, dict):
        return {}
    out: dict[str, str] = {}
    used = 0
    for path, content in raw_files.items():
        if not isinstance(path, str) or not path.strip():
            continue
        text = (
            content
            if isinstance(content, str)
            else json.dumps(content, ensure_ascii=False)
        )
        if len(text) > _MAX_FILE_CHARS:
            text = text[:_MAX_FILE_CHARS] + "\n...[truncated]"
        if used + len(text) > _MAX_TOTAL_FILES_CHARS and out:
            break
        out[path] = text
        used += len(text)
    return out


async def search_source_sessions(
    gateway: Any,
    *,
    actor: ActorContext,
    project_id: str,
    agent_id: str | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    status: str = "all",
    offset: int = 0,
) -> dict[str, Any]:
    """Search readable non-expert threads in a project for case conversion."""
    payload: dict[str, Any] = {
        "offset": offset,
        "limit": 100,
        "sort_by": "created_at",
        "sort_order": "desc",
    }
    if agent_id:
        payload["metadata"] = {"agent_id": str(agent_id)}
    if status != "all":
        payload["status"] = status

    rows = await gateway.search_threads(
        actor=actor,
        project_id=project_id,
        payload=payload,
    )
    selected: list[dict[str, Any]] = []
    for row in rows:
        meta = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
        graph_id = str(meta.get("graph_id") or "")
        if meta.get("eval_expert") is True or graph_id in {
            "eval_copilot",
            "eval_diagnosis",
        }:
            continue
        created_raw = row.get("created_at")
        created = datetime.fromisoformat(created_raw) if created_raw else None
        if created and created.tzinfo is None:
            created = created.replace(tzinfo=UTC)
        if (since and (not created or created < since)) or (
            until and (not created or created > until)
        ):
            continue
        selected.append(
            {
                "thread_id": row["thread_id"],
                "title": meta.get("title") or row["thread_id"],
                "agent_id": meta.get("agent_id"),
                "graph_id": graph_id or None,
                "created_at": created_raw,
                "status": row.get("status"),
            }
        )
    return {
        "items": selected,
        "scanned": len(rows),
        "next_offset": offset + 100 if len(rows) == 100 and offset < 10000 else None,
        "limited": offset == 10000 and len(rows) == 100,
        "notice": "已按当前有权限访问的项目与智能体筛选业务会话（自动排除评测专家内部会话）。",
    }


async def find_bad_case_candidates(
    gateway: Any,
    *,
    actor: ActorContext,
    project_id: str,
    days: int = 7,
    converted_thread_ids: set[str] | None = None,
    eval_run_thread_ids: set[str] | None = None,
    include_converted: bool = False,
) -> dict[str, Any]:
    """Scan recent business threads with error/interrupted signals for one-click challenge-set backfill."""
    from datetime import timedelta

    clamped_days = max(1, min(90, int(days or 7)))
    since_dt = datetime.now(UTC) - timedelta(days=clamped_days)
    converted = converted_thread_ids or set()
    eval_threads = eval_run_thread_ids or set()

    candidate_by_tid: dict[str, dict[str, Any]] = {}
    scanned = 0
    for target_status, signal_type, signal_label in (
        ("error", "thread_error", "运行报错/异常终态"),
        ("interrupted", "interrupted_pending", "审批/澄清中断挂起"),
    ):
        res = await search_source_sessions(
            gateway,
            actor=actor,
            project_id=project_id,
            since=since_dt,
            status=target_status,
            offset=0,
        )
        scanned += int(res.get("scanned") or 0)
        for row in res.get("items") or []:
            tid = str(row.get("thread_id") or "").strip()
            if not tid or tid in eval_threads:
                continue
            is_converted = tid in converted
            if is_converted and not include_converted:
                continue
            if tid not in candidate_by_tid:
                candidate_by_tid[tid] = {
                    **row,
                    "signal_type": signal_type,
                    "signal_label": signal_label,
                    "already_converted": is_converted,
                    "recommended_suite_type": "challenge",
                }

    items = sorted(
        candidate_by_tid.values(),
        key=lambda x: str(x.get("created_at") or ""),
        reverse=True,
    )
    return {
        "project_id": project_id,
        "days": clamped_days,
        "scanned": scanned,
        "total_candidates": len(items),
        "items": items,
        "notice": (
            f"已扫描近 {clamped_days} 天线上异常/中断业务会话（自动排除评测靶场与专家内部会话"
            + ("，含已回流项）。" if include_converted else "，已过滤已回流项）。")
        ),
    }


def compact_session_snapshot(raw_snapshot: dict[str, Any]) -> dict[str, Any]:
    """Produce a bounded, privacy-sanitized session summary for quick import or Eval Copilot."""
    env = raw_snapshot.get("environment")
    env_dict = env if isinstance(env, dict) else {}
    compact_messages: list[dict[str, Any]] = []
    observed_tools: list[str] = []
    seen_tools: set[str] = set()

    for msg in raw_snapshot.get("messages") or []:
        if not isinstance(msg, dict):
            continue
        raw_role = str(msg.get("role") or msg.get("type") or "").lower()
        if raw_role in {"human", "user"}:
            role = "user"
        elif raw_role in {"ai", "assistant"}:
            role = "assistant"
        elif raw_role == "tool":
            role = "tool"
        elif raw_role == "system":
            role = "system"
        else:
            continue

        entry: dict[str, Any] = {
            "role": role,
            "content": _message_text(
                msg.get("content"),
                limit=_MAX_TOOL_MSG_CHARS if role == "tool" else _MAX_MESSAGE_CHARS,
            ),
        }
        if msg.get("name"):
            entry["name"] = str(msg["name"])
            if role == "tool" and entry["name"] not in seen_tools:
                seen_tools.add(entry["name"])
                observed_tools.append(entry["name"])
        if isinstance(msg.get("tool_calls"), list) and msg["tool_calls"]:
            tcs: list[dict[str, Any]] = []
            for tc in msg["tool_calls"]:
                if not isinstance(tc, dict):
                    continue
                t_name = str(tc.get("name") or "").strip()
                if t_name and t_name not in seen_tools:
                    seen_tools.add(t_name)
                    observed_tools.append(t_name)
                args_raw = tc.get("args")
                args_str = (
                    args_raw
                    if isinstance(args_raw, str)
                    else json.dumps(args_raw or {}, ensure_ascii=False)
                )
                if len(args_str) > _MAX_TOOL_ARGS_CHARS:
                    args_str = args_str[:_MAX_TOOL_ARGS_CHARS] + "...[truncated]"
                tcs.append({"name": t_name, "args": args_str})
            if tcs:
                entry["tool_calls"] = tcs
        if entry["content"] or entry.get("tool_calls"):
            compact_messages.append(entry)

    later_uploads: list[dict[str, Any]] = []
    for item in env_dict.get("later_uploads") or []:
        if not isinstance(item, dict):
            continue
        files_map = _truncate_files_map(item.get("files"))
        if files_map or item.get("changed_paths"):
            later_uploads.append(
                {
                    "before_run_id": item.get("before_run_id"),
                    "files": files_map,
                    "changed_paths": list(item.get("changed_paths") or []),
                }
            )

    return {
        "thread_id": raw_snapshot.get("thread_id"),
        "agent_id": raw_snapshot.get("agent_id"),
        "title": raw_snapshot.get("title"),
        "content_hash": raw_snapshot.get("content_hash"),
        "history_complete": bool(raw_snapshot.get("history_complete")),
        "runs_complete": bool(raw_snapshot.get("runs_complete")),
        "missing": list(raw_snapshot.get("missing") or []),
        "privacy": dict(raw_snapshot.get("privacy") or {}),
        "environment_status": env_dict.get("status") or "ok",
        "environment_notice": env_dict.get("notice") or "",
        "initial_files": _truncate_files_map(env_dict.get("initial_files")),
        "later_uploads": later_uploads,
        "tool_calls_observed": observed_tools,
        "messages": compact_messages,
    }


async def snapshot_and_sanitize_sessions(
    gateway: Any,
    *,
    actor: ActorContext,
    source_project_id: str,
    thread_ids: list[str],
    data_class: str = "business",
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """Capture full checkpoint history, file fixtures, and enforce local privacy sanitization."""
    snapshots: list[dict[str, Any]] = []
    failures: list[dict[str, str]] = []
    unique_ids = list(
        dict.fromkeys(str(tid).strip() for tid in thread_ids if str(tid).strip())
    )

    for tid in unique_ids:
        try:
            snap = await materials.snapshot(
                gateway,
                actor,
                source_project_id,
                tid,
                data_class=data_class,
            )
            snapshots.append(compact_session_snapshot(snap))
        except BadRequestError as exc:
            # Propagate secret / synthetic validation failures immediately when blocking safety.
            if (
                exc.code in {"evaluation_export_secret", "evaluation_synthetic_invalid"}
                and len(unique_ids) == 1
            ):
                raise
            failures.append({"thread_id": tid, "reason": exc.message})
        except (PlatformApiError, ValueError) as exc:
            failures.append(
                {
                    "thread_id": tid,
                    "reason": getattr(exc, "message", str(exc)),
                }
            )
    if not snapshots and failures:
        reasons = "; ".join(f"{f['thread_id'][:8]}: {f['reason']}" for f in failures)
        raise BadRequestError(
            code="eval_session_snapshot_failed",
            message=f"未能采集到有效的脱敏会话资料：{reasons}",
        )
    return snapshots, failures


def _resolve_case_key(
    base_key: str, *, used_keys: set[str], on_conflict: str
) -> str | None:
    if base_key not in used_keys:
        used_keys.add(base_key)
        return base_key
    if on_conflict == "skip":
        return None
    if on_conflict == "overwrite":
        return base_key
    suffix = 2
    while f"{base_key}_{suffix}" in used_keys:
        suffix += 1
    candidate = f"{base_key}_{suffix}"
    used_keys.add(candidate)
    return candidate


def build_quick_cases_from_snapshots(
    snapshots: list[dict[str, Any]],
    *,
    source_project_id: str,
    existing_keys: set[str] | None = None,
    on_conflict: str = "rename",
) -> tuple[list[CaseUpsert], list[str]]:
    """Convert sanitized session snapshots into multi-turn CaseUpsert drafts without LLM."""
    used_keys = set(existing_keys or set())
    cases: list[CaseUpsert] = []
    skipped_keys: list[str] = []

    for idx, snap in enumerate(snapshots, start=1):
        tid = str(snap.get("thread_id") or f"unknown-{idx}")
        base_key = f"session_{tid.replace('-', '')[:10]}"
        resolved_key = _resolve_case_key(
            base_key, used_keys=used_keys, on_conflict=on_conflict
        )
        if resolved_key is None:
            skipped_keys.append(base_key)
            continue

        turns: list[dict[str, Any]] = []
        assistant_replies: list[str] = []
        current_assistant_parts: list[str] = []

        for msg in snap.get("messages") or []:
            role = msg.get("role")
            text = str(msg.get("content") or "").strip()
            if role == "user" and text:
                if turns and current_assistant_parts:
                    assistant_replies.append("\n".join(current_assistant_parts))
                    current_assistant_parts = []
                elif turns:
                    assistant_replies.append("")
                turns.append({"role": "user", "content": text[:2000]})
            elif role == "assistant" and text and turns:
                current_assistant_parts.append(text)
        if turns:
            assistant_replies.append("\n".join(current_assistant_parts))

        if not turns:
            turns = [{"role": "user", "content": f"基于会话 {tid[:8]} 的回归测试指令"}]
            assistant_replies = [""]

        initial_files = snap.get("initial_files") or {}
        if initial_files:
            turns[0]["fixture"] = dict(initial_files)

        later_uploads = snap.get("later_uploads") or []
        for u_idx, upload in enumerate(later_uploads, start=1):
            files_map = upload.get("files") or {}
            if not files_map:
                continue
            target_turn_idx = min(u_idx, len(turns) - 1)
            existing_fix = dict(turns[target_turn_idx].get("fixture") or {})
            existing_fix.update(files_map)
            turns[target_turn_idx]["fixture"] = existing_fix

        last_expected = next(
            (r.strip()[:4000] for r in reversed(assistant_replies) if r.strip()), ""
        )
        has_fixtures = any(bool(t.get("fixture")) for t in turns)
        metrics: list[dict[str, Any] | str] = [{"name": "completion"}]
        if has_fixtures:
            metrics.append({"name": "protected_unchanged"})
        if len(turns) > 1:
            metrics.append({"name": "ConversationalGEval"})

        cases.append(
            CaseUpsert(
                case_key=resolved_key,
                split="dev",
                schema_version="3",
                turns=turns,
                expectations={"expected_answer": last_expected}
                if last_expected
                else {},
                metrics=metrics,
                metadata={
                    "source_thread_id": tid,
                    "source_project_id": source_project_id,
                    "source_content_hash": snap.get("content_hash"),
                    "source_missing": snap.get("missing") or [],
                    "privacy": snap.get("privacy") or {},
                    "tool_calls_observed": snap.get("tool_calls_observed") or [],
                    "review_status": "imported",
                },
            )
        )
    return cases, skipped_keys


class ConversionTaskStore:
    """In-memory bounded TTL registry for async session-to-case conversion jobs."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._tasks: dict[str, dict[str, Any]] = {}
        self._idempotency: dict[tuple[str, str, str], str] = {}

    def _prune(self, now: float) -> None:
        expired = [
            tid
            for tid, item in self._tasks.items()
            if now - float(item.get("_ts") or 0) > _TASK_TTL_SECONDS
        ]
        for tid in expired:
            self._tasks.pop(tid, None)
        while len(self._tasks) > _MAX_TASKS:
            oldest = next(iter(self._tasks))
            self._tasks.pop(oldest, None)
        valid_ids = set(self._tasks)
        for key in [k for k, v in self._idempotency.items() if v not in valid_ids]:
            self._idempotency.pop(key, None)

    def create_or_get(
        self,
        *,
        project_id: str,
        actor_id: str,
        suite_id: str,
        suite_name: str,
        thread_ids: list[str],
        request_id: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        now = time.time()
        with self._lock:
            self._prune(now)
            idem_key = (project_id, actor_id, request_id) if request_id else None
            if idem_key and idem_key in self._idempotency:
                existing_id = self._idempotency[idem_key]
                existing = self._tasks.get(existing_id)
                if existing is not None:
                    return self._public_view(existing), True

            task_id = str(uuid4())
            record = {
                "task_id": task_id,
                "project_id": project_id,
                "actor_id": actor_id,
                "suite_id": suite_id,
                "suite_name": suite_name,
                "thread_ids": list(thread_ids),
                "status": "queued",
                "total_sessions": len(thread_ids),
                "processed_sessions": 0,
                "created_case_keys": [],
                "failures": [],
                "error": None,
                "created_at": datetime.now(UTC).isoformat(),
                "updated_at": datetime.now(UTC).isoformat(),
                "_ts": now,
            }
            self._tasks[task_id] = record
            if idem_key:
                self._idempotency[idem_key] = task_id
            return self._public_view(record), False

    def update(self, task_id: str, **fields: Any) -> None:
        now = time.time()
        with self._lock:
            record = self._tasks.get(task_id)
            if record is None:
                return
            record.update(fields)
            record["updated_at"] = datetime.now(UTC).isoformat()
            record["_ts"] = now

    def get(self, task_id: str, *, project_id: str) -> dict[str, Any] | None:
        now = time.time()
        with self._lock:
            self._prune(now)
            record = self._tasks.get(task_id)
            if record is None or record.get("project_id") != project_id:
                return None
            return self._public_view(record)

    @staticmethod
    def _public_view(record: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in record.items() if not k.startswith("_")}


_DEFAULT_TASK_STORE = ConversionTaskStore()


def get_conversion_task_store(app_state: Any | None = None) -> ConversionTaskStore:
    if app_state is None:
        return _DEFAULT_TASK_STORE
    store = getattr(app_state, "eval_conversion_store", None)
    if store is None:
        store = ConversionTaskStore()
        app_state.eval_conversion_store = store
    return store


def emit_conversion_notification(
    session_factory: Any,
    *,
    user_id: str,
    project_id: str,
    suite_id: str,
    suite_name: str,
    created_case_keys: list[str] | None = None,
    error_message: str | None = None,
) -> None:
    """Persist completion/failure notification pointing directly to the studio case table."""
    action_url = f"/workspace/projects/{project_id}/evaluation/{suite_id}"
    try:
        with session_scope(session_factory) as session:
            repo = SqlAlchemyNotificationsRepository(session)
            service = NotificationService(repository=repo)
            if error_message:
                clean_err = str(error_message).strip().rstrip("。，, .")
                service.create_notification(
                    title=f"评测集【{suite_name}】会话转化未完成",
                    content=f"AI 会话转评测用例处理异常：{clean_err}。你可进入考题表格手动导入或呼出出题专家重试。",
                    level=NotificationLevel.WARNING,
                    category=NotificationCategory.EVAL,
                    recipient_user_id=UUID(user_id) if user_id else None,
                    project_id=UUID(project_id) if project_id else None,
                    action_url=action_url,
                )
            else:
                count = len(created_case_keys or [])
                service.create_notification(
                    title=f"评测集【{suite_name}】已生成 {count} 道评测用例",
                    content="线上会话已完成脱敏采集并由 AI 出题专家整理为候选草稿。请进入考题表格审阅断言与指标，确认后再冻结发布。",
                    level=NotificationLevel.INFO,
                    category=NotificationCategory.EVAL,
                    recipient_user_id=UUID(user_id) if user_id else None,
                    project_id=UUID(project_id) if project_id else None,
                    action_url=action_url,
                )
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed to emit session conversion notification: %s", exc)


def _build_copilot_batch_prompt(
    *,
    suite_id: str,
    suite_name: str,
    default_graph_id: str,
    source_project_id: str,
    existing_keys: set[str],
    batch_snapshots: list[dict[str, Any]],
    instruction: str,
) -> str:
    extra = f"\n用户补充出题要求：{instruction.strip()}" if instruction.strip() else ""
    existing_list = sorted(existing_keys)[:100]
    return (
        f"请把下面已脱敏的线上会话快照转化为高质量、可独立运行的 Case v3 测试用例，并写入目标评测集草稿。\n"
        f"- 目标评测集 ID: `{suite_id}`（名称：{suite_name}，默认目标 Graph：`{default_graph_id}`）\n"
        f"- 来源项目 ID: `{source_project_id}`\n"
        f"- 当前题库已占用 case_key（严禁重复或覆盖，请生成不冲突的新 case_key）：{json.dumps(existing_list, ensure_ascii=False)}\n"
        f"{extra}\n\n"
        f"高效执行要求（请控制总轮次在 3~4 轮内直接落库完成，避免超时）：\n"
        f"1. 下方已附带完整脱敏会话快照及目标评测集信息，**禁止重复调用 `read_session_snapshot` 或 `fetch_suite_context`**。\n"
        f'2. 首轮先并行调用 `read_authoring_skill(topic="session-to-case")` 与 `list_target_capabilities()`（若本批快照既非复杂多轮仿真也无文件产物，无需额外再读其他 skill）。\n'
        f"3. 针对每段会话设计 1~3 道精选高价值 Case（覆盖 L1 与 L2 指标；单轮问题可设计 1 道基础计算/规则题 + 1 道反事实/边界题 + 1 道动态追问仿真题）；涉及数值或金额调用 `calculate` 一次算清。\n"
        f'4. 对设计好的用例**一次性并行**调用 `validate_case(draft_json, graph_id="{default_graph_id}")` 自检；若全部返回 `valid: true`，**严禁反复微调重测**，立即同一批调用 `create_new_eval_cases(suite_id="{suite_id}", items=[...])` 落库，并在每条 `metadata` 中带上 `{{"source_thread_id": ..., "source_project_id": "{source_project_id}", "review_status": "candidate"}}`。\n'
        f"5. 严禁调用 `update_existing_eval_cases` 覆盖旧题，也不得试跑或发布。\n\n"
        f"本批已脱敏会话快照数据：\n```json\n{json.dumps(batch_snapshots, ensure_ascii=False)}\n```"
    )


async def _wait_copilot_run(
    copilot_gateway: Any,
    *,
    actor: ActorContext,
    project_id: str,
    thread_id: str,
    run_id: str,
    timeout_seconds: float = 240.0,
    gateway_refresher: Any | None = None,
) -> dict[str, Any]:
    """Poll run status in short intervals and refresh delegation JWT before 60s TTL."""
    if not hasattr(copilot_gateway, "get_thread_run"):
        return await copilot_gateway.join_thread_run(
            actor=actor,
            project_id=project_id,
            thread_id=thread_id,
            run_id=run_id,
        )
    deadline = time.monotonic() + timeout_seconds
    last_refresh = time.monotonic()
    active_gw = copilot_gateway
    while time.monotonic() < deadline:
        if gateway_refresher is not None and time.monotonic() - last_refresh >= 35.0:
            active_gw = gateway_refresher()
            last_refresh = time.monotonic()
        try:
            info = await active_gw.get_thread_run(
                actor=actor,
                project_id=project_id,
                thread_id=thread_id,
                run_id=run_id,
            )
        except PlatformApiError as exc:
            if (
                gateway_refresher is not None
                and "auth" in str(exc.code or exc.message).lower()
            ):
                active_gw = gateway_refresher()
                last_refresh = time.monotonic()
                info = await active_gw.get_thread_run(
                    actor=actor,
                    project_id=project_id,
                    thread_id=thread_id,
                    run_id=run_id,
                )
            else:
                raise
        run_status = str((info or {}).get("status") or "").lower()
        if run_status in {"success", "completed"}:
            return info if isinstance(info, dict) else {"status": run_status}
        if run_status in {"error", "failed", "cancelled", "timeout", "interrupted"}:
            raise RuntimeError(f"AI 出题运行状态异常 ({run_status})")
        await asyncio.sleep(2.5)
    raise TimeoutError(f"AI 出题处理超时（>{int(timeout_seconds)}s）")


async def run_ai_copilot_conversion_background(
    *,
    session_factory: Any,
    task_store: ConversionTaskStore,
    task_id: str,
    actor: ActorContext,
    project_id: str,
    source_project_id: str,
    suite_id: str,
    suite_name: str,
    default_graph_id: str,
    thread_ids: list[str],
    source_gateway: Any,
    copilot_gateway: Any,
    gateway_refresher: Any | None = None,
    model_id: str | None = None,
    data_class: str = "business",
    instruction: str = "",
) -> None:
    """Background worker: sanitize source threads, batch-invoke eval_copilot, and notify user."""
    try:
        task_store.update(task_id, status="collecting")
        snapshots, failures = await snapshot_and_sanitize_sessions(
            source_gateway,
            actor=actor,
            source_project_id=source_project_id,
            thread_ids=thread_ids,
            data_class=data_class,
        )
        task_store.update(task_id, failures=failures, status="generating")

        before_detail = studio_service.get_suite_detail(
            session_factory, project_id=project_id, suite_id=suite_id
        )
        known_keys = {c["case_key"] for c in before_detail.get("cases") or []}

        copilot_thread = await copilot_gateway.create_thread(
            actor=actor,
            project_id=project_id,
            payload={
                "graph_id": "eval_copilot",
                "metadata": {
                    "graph_id": "eval_copilot",
                    "eval_expert": True,
                    "auto_conversion": True,
                    "ref_id": suite_id,
                    "title": f"会话转评测集 · {suite_name}"[:120],
                },
            },
        )
        copilot_tid = str(copilot_thread["thread_id"])

        processed = 0
        batch_errors: list[str] = []
        for idx in range(0, len(snapshots), _AI_BATCH_SIZE):
            batch = snapshots[idx : idx + _AI_BATCH_SIZE]
            prompt = _build_copilot_batch_prompt(
                suite_id=suite_id,
                suite_name=suite_name,
                default_graph_id=default_graph_id,
                source_project_id=source_project_id,
                existing_keys=known_keys,
                batch_snapshots=batch,
                instruction=instruction,
            )
            run_payload: dict[str, Any] = {
                "assistant_id": "eval_copilot",
                "input": {"messages": [{"role": "user", "content": prompt}]},
            }
            if model_id:
                run_payload["context"] = {"model_id": model_id}

            batch_err: str | None = None
            for attempt in range(2):
                try:
                    active_gw = (
                        gateway_refresher()
                        if gateway_refresher is not None
                        else copilot_gateway
                    )
                    run_tid = copilot_tid
                    if attempt > 0:
                        retry_thread = await active_gw.create_thread(
                            actor=actor,
                            project_id=project_id,
                            payload={
                                "graph_id": "eval_copilot",
                                "metadata": {
                                    "graph_id": "eval_copilot",
                                    "eval_expert": True,
                                    "auto_conversion": True,
                                    "ref_id": suite_id,
                                    "title": f"会话转评测集 · {suite_name}"[:120],
                                },
                            },
                        )
                        run_tid = str(retry_thread["thread_id"])
                    created_run = await active_gw.create_thread_run(
                        actor=actor,
                        project_id=project_id,
                        thread_id=run_tid,
                        payload=run_payload,
                        idempotency_key=f"session-conv-{task_id}-{idx}-{attempt}",
                    )
                    run_id = str(created_run["run_id"])
                    await _wait_copilot_run(
                        active_gw,
                        actor=actor,
                        project_id=project_id,
                        thread_id=run_tid,
                        run_id=run_id,
                        gateway_refresher=gateway_refresher,
                    )
                    batch_err = None
                    break
                except Exception as exc:  # noqa: BLE001
                    batch_err = getattr(exc, "message", str(exc))
                    logger.warning(
                        "Copilot conversion batch %s attempt %s failed for task %s: %s",
                        idx,
                        attempt + 1,
                        task_id,
                        exc,
                    )
                    mid_detail = studio_service.get_suite_detail(
                        session_factory, project_id=project_id, suite_id=suite_id
                    )
                    mid_keys = {c["case_key"] for c in mid_detail.get("cases") or []}
                    if mid_keys - known_keys:
                        # Cases were already persisted before the failure; skip retry to avoid duplicates.
                        batch_err = None
                        break
                    if attempt == 0:
                        await asyncio.sleep(2.0)
            if batch_err:
                batch_errors.append(batch_err)
            processed += len(batch)
            latest_detail = studio_service.get_suite_detail(
                session_factory, project_id=project_id, suite_id=suite_id
            )
            known_keys = {c["case_key"] for c in latest_detail.get("cases") or []}
            task_store.update(task_id, processed_sessions=processed)

        after_detail = studio_service.get_suite_detail(
            session_factory, project_id=project_id, suite_id=suite_id
        )
        after_keys = [c["case_key"] for c in after_detail.get("cases") or []]
        before_set = {c["case_key"] for c in before_detail.get("cases") or []}
        new_keys = [k for k in after_keys if k not in before_set]

        if not new_keys:
            err_msg = (
                "; ".join(batch_errors)
                if batch_errors
                else "AI 出题专家未能将本次会话成功写入评测用例草稿"
            )
            task_store.update(task_id, status="failed", error=err_msg)
            emit_conversion_notification(
                session_factory,
                user_id=actor.user_id or "",
                project_id=project_id,
                suite_id=suite_id,
                suite_name=suite_name,
                error_message=err_msg,
            )
            return

        task_store.update(
            task_id,
            status="completed",
            created_case_keys=new_keys,
            error="; ".join(batch_errors) if batch_errors else None,
        )
        emit_conversion_notification(
            session_factory,
            user_id=actor.user_id or "",
            project_id=project_id,
            suite_id=suite_id,
            suite_name=suite_name,
            created_case_keys=new_keys,
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("AI copilot conversion task %s failed: %s", task_id, exc)
        err_msg = getattr(exc, "message", str(exc)) or type(exc).__name__
        task_store.update(task_id, status="failed", error=err_msg)
        emit_conversion_notification(
            session_factory,
            user_id=actor.user_id or "",
            project_id=project_id,
            suite_id=suite_id,
            suite_name=suite_name,
            error_message=err_msg,
        )

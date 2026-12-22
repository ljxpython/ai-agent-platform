"""Tools, bundled skills, upload guard, and calculator for eval_copilot."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from langchain.tools import tool
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import ToolException

from runtime_service.services.eval_copilot.schemas import validate_case_draft
from runtime_service.services.eval_experts_common import (
    eval_internal_post as _default_eval_internal_post,
)
from runtime_service.services.eval_experts_common import (
    list_bundled_skills,
    read_bundled_skill,
    safe_calculate,
    safe_calculate_batch,
    safe_eval_internal_post,
)
from runtime_service.tools.documents import build_document_tools
from runtime_service.workspace.scoped import resolve_thread_workspace

_SKILLS_PKG = "runtime_service.services.eval_copilot"


def list_skill_topics() -> list[dict[str, str]]:
    """List bundled authoring skill topics."""

    return list_bundled_skills(_SKILLS_PKG)


def read_skill_content(topic: str) -> str:
    """Read one bundled authoring skill guide safely."""

    return read_bundled_skill(_SKILLS_PKG, topic)


def _normalize_upload_path(file_path: str) -> str:
    raw = str(file_path or "").strip()
    if not raw or ".." in raw or raw.startswith("~"):
        raise ToolException("invalid_material_path")
    if raw.startswith("/workspace/uploads/"):
        return raw
    if raw.startswith("/workspace/"):
        raise ToolException("only_uploads_directory_allowed")
    return f"/workspace/uploads/{raw.lstrip('/')}"


def build_copilot_tools(
    facts: Any,
    config: RunnableConfig | None = None,
    *,
    poster: Callable[
        [str, str, dict[str, Any]], dict[str, Any]
    ] = _default_eval_internal_post,
):
    """Build eval_copilot tools bound to the active project principal and thread workspace."""

    configurable = (config or {}).get("configurable") or {}
    thread_id = str(configurable.get("thread_id") or "")
    workspace_root: Path | None = None
    doc_parser = None
    if thread_id and facts is not None:
        try:
            workspace_root = resolve_thread_workspace(
                facts.principal.tenant_id,
                facts.principal.project_id,
                thread_id,
                "eval_copilot",
            )
            doc_tools = build_document_tools(workspace_root)
            doc_parser = doc_tools[0] if doc_tools else None
        except Exception:  # noqa: BLE001
            workspace_root = None
            doc_parser = None

    def _safe_post(purpose: str, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        return safe_eval_internal_post(purpose, path, payload, poster=poster)

    @tool
    def list_authoring_skills() -> list[dict[str, str]]:
        """列出评测出题专用内置 Skill 指南目录，编写复杂多轮/工具/代码/安全题前可按需查看。"""
        return list_skill_topics()

    @tool
    def read_authoring_skill(topic: str) -> str:
        """按主题名读取内置出题 Skill 详细规范（如 case-v3-schema, multi-turn-simulation, metrics-and-anti-pitfalls, code-and-tool-scenarios）。"""
        try:
            return read_skill_content(topic)
        except ToolException as exc:
            return f"error: {exc}"

    @tool
    def list_uploaded_materials() -> dict[str, Any]:
        """列出当前出题会话上传至 /workspace/uploads/ 的所有参考资料文件名。"""
        if workspace_root is None:
            return {"files": [], "note": "当前会话无关联工作区"}
        uploads = workspace_root / "uploads"
        if not uploads.is_dir():
            return {"files": []}
        items = [
            f"/workspace/uploads/{p.name}"
            for p in sorted(uploads.iterdir())
            if p.is_file() and not p.name.startswith(".")
        ]
        return {"files": items}

    @tool
    async def read_material_file(
        file_path: str, query: str | None = None
    ) -> dict[str, Any]:
        """受控只读当前会话上传的参考资料（支持纯文本/代码/配置/日志如 .txt/.md/.csv/.json/.jsonl/.py/.ts/.tsx/.js/.jsx/.vue/.sql/.sh/.html/.css/.yaml/.yml/.xml/.toml/.ini/.log 以及 .pdf/.zip），支持传纯文件名或 /workspace/uploads/ 路径。"""
        if doc_parser is None:
            return {"ok": False, "error": "material_workspace_unavailable"}
        try:
            norm = _normalize_upload_path(file_path)
            return await doc_parser.ainvoke({"file_path": norm, "query": query})
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}

    @tool
    def calculate(
        expression: str = "",
        expressions: list[str] | None = None,
    ) -> str | dict[str, Any]:
        """精确计算数学表达式：支持单条 `expression` 或批量 `expressions` 列表（金额、百分比、行数校验前必调用，禁止心算）。"""
        try:
            if expressions:
                return {"results": safe_calculate_batch(expressions)}
            return safe_calculate(expression)
        except Exception as exc:  # noqa: BLE001
            return f"calculate_error: {exc}"

    @tool
    def list_project_suites() -> dict[str, Any]:
        """查询当前项目下的全部可用评测集列表、题目数与最新冻结版本。"""
        return _safe_post(
            "copilot-suites",
            "/api/evaluation/internal/copilot-suites",
            {"project_id": facts.principal.project_id},
        )

    @tool
    def fetch_suite_context(
        suite_id: str, case_keys: list[str] | None = None
    ) -> dict[str, Any]:
        """查询指定评测集的元信息与已有用例草稿（可传 case_keys 精查指定题目）。"""
        return _safe_post(
            "copilot-context",
            "/api/evaluation/internal/copilot-context",
            {
                "project_id": facts.principal.project_id,
                "suite_id": suite_id,
                **({"case_keys": case_keys} if case_keys else {}),
            },
        )

    @tool
    def list_target_capabilities() -> dict[str, Any]:
        """查询平台可评测 Graph（如 dearflow_agent）的真实开放工具列表、特性支持及全部合法指标名。"""
        return _safe_post(
            "copilot-capabilities",
            "/api/evaluation/internal/copilot-capabilities",
            {"project_id": facts.principal.project_id},
        )

    @tool
    def list_trial_targets(suite_id: str | None = None) -> dict[str, Any]:
        """查询可用于试跑的目标项目（含沙箱项目）、各项目下的活跃 Agent、可用模型及默认推荐配置。"""
        return _safe_post(
            "copilot-trial-targets",
            "/api/evaluation/internal/copilot-trial-targets",
            {
                "project_id": facts.principal.project_id,
                **({"suite_id": suite_id} if suite_id else {}),
            },
        )

    @tool
    def read_session_snapshot(
        thread_ids: list[str],
        source_project_id: str | None = None,
        data_class: str = "business",
    ) -> dict[str, Any]:
        """拉取已授权线上会话的脱敏完整消息、工具调用摘要、初态/增量上传文件及缺失提示（最多 10 条），用于转化为 Case v3。"""
        return _safe_post(
            "copilot-session-snapshot",
            "/api/evaluation/internal/copilot-session-snapshot",
            {
                "project_id": facts.principal.project_id,
                "actor_id": facts.principal.user_id,
                "source_project_id": source_project_id or facts.principal.project_id,
                "thread_ids": thread_ids,
                "data_class": data_class,
            },
        )

    @tool
    def fetch_recent_failures(
        suite_id: str | None = None, run_id: str | None = None
    ) -> dict[str, Any]:
        """查询近期打擂或试跑的失败用例摘要与未通过指标原因。"""
        return _safe_post(
            "copilot-failures",
            "/api/evaluation/internal/copilot-failures",
            {
                "project_id": facts.principal.project_id,
                **({"suite_id": suite_id} if suite_id else {}),
                **({"run_id": run_id} if run_id else {}),
            },
        )

    @tool
    def validate_case(
        draft_json: str | dict[str, Any], graph_id: str = "dearflow_agent"
    ) -> dict[str, Any]:
        """对单道 Case v3 草稿执行完整 Schema 与工程防呆检查（验证不通过时须自行修正）。"""
        return validate_case_draft(draft_json, graph_id=graph_id)

    @tool
    def create_new_eval_cases(
        suite_id: str, items: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """向题库草稿新增全新题目（严禁覆盖已有 case_key，单次最多 20 题；新增前请先调用 validate_case）。"""
        return _safe_post(
            "copilot-save-cases",
            "/api/evaluation/internal/copilot-save-cases",
            {
                "project_id": facts.principal.project_id,
                "suite_id": suite_id,
                "items": items,
                "mode": "create_only",
            },
        )

    @tool
    def update_existing_eval_cases(
        suite_id: str, items: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """修改/覆写已有题目草稿或批量保存 >=5 题（经人工确认卡批准后执行）。"""
        return _safe_post(
            "copilot-save-cases",
            "/api/evaluation/internal/copilot-save-cases",
            {
                "project_id": facts.principal.project_id,
                "suite_id": suite_id,
                "items": items,
                "mode": "upsert",
            },
        )

    @tool
    def launch_trial_run(
        suite_id: str,
        case_keys: list[str],
        target_project_id: str | None = None,
        agent_id: str | None = None,
        model_id: str | None = None,
        judge_model_id: str | None = None,
    ) -> dict[str, Any]:
        """在用户允许后发起定向试跑（单次限 1~5 题，立即返回 run_id 供追踪进度）。"""
        return _safe_post(
            "copilot-trial-run",
            "/api/evaluation/internal/copilot-trial-run",
            {
                "project_id": facts.principal.project_id,
                "actor_id": facts.principal.user_id,
                "suite_id": suite_id,
                "case_keys": case_keys,
                "target_project_id": target_project_id,
                "agent_id": agent_id,
                "model_id": model_id,
                "judge_model_id": judge_model_id,
                "copilot_thread_id": thread_id,
            },
        )

    @tool
    def get_run_progress_and_evidence(
        run_id: str, case_key: str | None = None
    ) -> dict[str, Any]:
        """查询试跑或打擂 Run 的实时状态、单题得分、白盒工具链、产物与失败依据。"""
        return _safe_post(
            "copilot-run-status",
            "/api/evaluation/internal/copilot-run-status",
            {
                "project_id": facts.principal.project_id,
                "run_id": run_id,
                **({"case_key": case_key} if case_key else {}),
            },
        )

    @tool
    def cancel_own_trial_run(run_id: str, action: str = "cancel") -> dict[str, Any]:
        """终止或暂停本出题对话自己发起的试跑任务（校验归属一致后免二次确认直接停表）。"""
        return _safe_post(
            "copilot-control-run",
            "/api/evaluation/internal/copilot-control-run",
            {
                "project_id": facts.principal.project_id,
                "run_id": run_id,
                "action": action,
                "copilot_thread_id": thread_id,
                "require_own": True,
            },
        )

    @tool
    def cancel_external_eval_run(run_id: str, action: str = "cancel") -> dict[str, Any]:
        """终止或暂停非本对话发起的其他评测任务（经人工确认卡批准后执行）。"""
        return _safe_post(
            "copilot-control-run",
            "/api/evaluation/internal/copilot-control-run",
            {
                "project_id": facts.principal.project_id,
                "run_id": run_id,
                "action": action,
                "copilot_thread_id": thread_id,
                "require_own": False,
            },
        )

    return [
        list_authoring_skills,
        read_authoring_skill,
        list_uploaded_materials,
        read_material_file,
        calculate,
        list_project_suites,
        fetch_suite_context,
        list_target_capabilities,
        list_trial_targets,
        read_session_snapshot,
        fetch_recent_failures,
        validate_case,
        create_new_eval_cases,
        update_existing_eval_cases,
        launch_trial_run,
        get_run_progress_and_evidence,
        cancel_own_trial_run,
        cancel_external_eval_run,
    ]

"""Critic post-DAG audit engine: KB grounding guard, disambiguation, and conflict detection."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Mapping
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage

from runtime_service.middlewares.structured_output_guard import SchemaAdapter
from runtime_service.services.enterprise_office.dag_executor import DagExecutionOutput
from runtime_service.services.enterprise_office.domain_registry import DomainRegistry
from runtime_service.services.enterprise_office.router import (
    invoke_structured_with_repair,
)
from runtime_service.services.enterprise_office.schemas import (
    ClarificationRequest,
    ConflictCheckResult,
    ConflictItem,
    CriticReport,
    ExecutionPlan,
)
from runtime_service.tools.knowledge import (
    KNOWLEDGE_LIST_DOCS_TOOL,
    KNOWLEDGE_STATS_TOOL,
)

logger = logging.getLogger(__name__)

_UNRESOLVED_PLACEHOLDER_RE = re.compile(
    r"\{\{\s*[A-Za-z][A-Za-z0-9_-]{0,31}\.[^}]+\}\}"
)

_CRITIC_CONFLICT_PROMPT = """你是企业智能办公助手的 Critic 交叉校验器。请严格对比多域工具返回的结构化事实，判断是否存在事实矛盾（例如：会议纪要口头口径说某任务已完成/正常，但项目台账仍标注阻塞/延误；或预算数据与项目汇报不一致；或同一时间出现日程冲突）。
严格要求：
1. 只依据提供的工具输出对比，禁止猜测或脑补未出现的事实；
2. 若无明确冲突，设 has_conflict=false, conflicts=[]；
3. 若存在冲突，每条 conflict 必须严格使用以下 4 个键：`{"topic": "...", "sources": ["..."], "description": "...", "severity": "low|medium|high"}`（禁止使用其它键名）；
4. 【纯 JSON 输出】必须且只能输出一个合法 JSON 对象（如 `{"has_conflict": false, "conflicts": []}`），严禁输出 Markdown、表格或任何正文解释。"""


def _kb_has_valid_evidence(
    plan: ExecutionPlan, results: Mapping[str, Mapping[str, Any]]
) -> tuple[bool, str | None]:
    kb_tasks = [
        t for t in plan.tasks if t.domain == "knowledge" and t.action_kind == "read"
    ]
    if not kb_tasks:
        return False, "任务涉及公司制度依据，但执行计划未检索知识库。"

    saw_error = False
    saw_unbound = False
    for task in kb_tasks:
        out = results.get(task.task_id) or {}
        status = out.get("status")
        if status == "ok":
            sources = out.get("sources")
            nodes = out.get("nodes")
            if isinstance(sources, list) and len(sources) > 0:
                return True, None
            if isinstance(nodes, list) and len(nodes) > 0:
                return True, None
            if task.tool_name in {KNOWLEDGE_LIST_DOCS_TOOL, KNOWLEDGE_STATS_TOOL}:
                return True, None
            if isinstance(out.get("documents"), list) or isinstance(
                out.get("total_documents"), int
            ):
                return True, None
        elif status == "unbound":
            saw_unbound = True
        elif status == "error":
            saw_error = True

    if saw_unbound:
        return (
            False,
            "当前项目尚未绑定企业知识库，无法核验公司制度依据，建议联系管理员或人工核实。",
        )
    if saw_error:
        return (
            False,
            "知识库检索服务暂时不可用，为避免制度幻觉，已拦截自动生成，建议稍后重试或人工核实。",
        )
    return (
        False,
        "企业知识库中未检索到与当前问题相关的有效制度依据，为避免误导，建议联系人工核实。",
    )


def _detect_clarification_need(
    dag_output: DagExecutionOutput,
    registry: DomainRegistry,
) -> ClarificationRequest | None:
    for tid, out in dag_output.results.items():
        if out.get("status") == "ambiguous" or out.get("ambiguous") is True:
            candidates = out.get("candidates") or out.get("matches") or []
            options: list[str] = []
            for item in candidates[:10]:
                if isinstance(item, Mapping):
                    name = str(item.get("name") or "").strip()
                    detail = str(
                        item.get("role_title")
                        or item.get("department")
                        or item.get("emp_id")
                        or ""
                    ).strip()
                    label = (
                        f"{name}（{detail}）" if (name and detail) else (name or detail)
                    )
                    if label:
                        options.append(label)
                elif isinstance(item, str) and item.strip():
                    options.append(item.strip())
            query_hint = out.get("query") or tid
            return ClarificationRequest(
                reason=f"员工或实体匹配存在歧义（{query_hint}）",
                question=out.get("message")
                or f"查询「{query_hint}」匹配到多个候选项，请明确具体人员或目标后再继续：",
                options=options,
                target_field="recipient_or_target",
                target_task_id=tid,
            )

    for write_action in dag_output.pending_writes:
        spec = registry.get_tool(write_action.tool_name)
        if spec is None:
            continue
        for req_field in spec.required_args:
            val = write_action.args.get(req_field)
            missing = (
                val is None
                or (isinstance(val, str) and not val.strip())
                or (isinstance(val, list) and len(val) == 0)
            )
            unresolved = isinstance(val, str) and bool(
                _UNRESOLVED_PLACEHOLDER_RE.search(val)
            )
            if missing or unresolved:
                return ClarificationRequest(
                    reason=f"待执行写操作 {write_action.tool_name} 缺少关键参数 `{req_field}`",
                    question=f"准备执行「{write_action.tool_name}」前缺少必填信息 `{req_field}`，请补充该参数内容：",
                    options=[],
                    target_field=req_field,
                    target_task_id=write_action.task_id,
                )
    return None


def _heuristic_cross_domain_conflicts(
    dag_output: DagExecutionOutput,
) -> list[ConflictItem]:
    """Catch obvious deterministic cross-domain mismatches (e.g. meeting vs project or calendar conflict)."""
    conflicts: list[ConflictItem] = []
    meeting_outs = [
        (tid, out)
        for tid, out in dag_output.results.items()
        if out.get("domain") == "meeting" and out.get("status") == "ok"
    ]
    project_outs = [
        (tid, out)
        for tid, out in dag_output.results.items()
        if out.get("domain") == "project" and out.get("status") == "ok"
    ]

    for tid, out in meeting_outs:
        if out.get("has_conflict") is True and out.get("conflicts"):
            conflicts.append(
                ConflictItem(
                    topic="日程时间冲突",
                    sources=[tid],
                    description=f"日程检查发现参会人时间冲突：{json.dumps(out['conflicts'], ensure_ascii=False)[:240]}",
                    severity="medium",
                )
            )

    if meeting_outs and project_outs:
        completed_hints = ("已完成", "已联调完", "可全量", "收尾")
        meeting_claims_done = any(
            any(hint in json.dumps(out, ensure_ascii=False) for hint in completed_hints)
            for _, out in meeting_outs
        )
        blocked_tasks = []
        for p_tid, p_out in project_outs:
            for item in (
                p_out.get("tasks", []) if isinstance(p_out.get("tasks"), list) else []
            ):
                if isinstance(item, Mapping) and (
                    item.get("status") in {"blocked", "delayed"}
                    or int(item.get("delay_days") or 0) > 0
                ):
                    blocked_tasks.append((p_tid, item))
        if meeting_claims_done and blocked_tasks:
            m_tid = meeting_outs[0][0]
            p_tid, task_item = blocked_tasks[0]
            task_id = task_item.get("task_id") or "未知任务"
            delay = task_item.get("delay_days") or 0
            conflicts.append(
                ConflictItem(
                    topic="会议口径与项目台账状态冲突",
                    sources=[f"{m_tid} (meeting)", f"{p_tid} (project:{task_id})"],
                    description=(
                        f"会议纪要口径表述联调已收尾/可全量，但项目台账中 {task_id} 仍处于 "
                        f"`{task_item.get('status')}` 状态（延误 {delay} 天）。"
                    ),
                    severity="high",
                )
            )
    return conflicts


def _has_nonempty_domain_evidence(out: Mapping[str, Any]) -> bool:
    """Return True when a domain tool returned actual records rather than empty hits."""
    for key in (
        "items",
        "records",
        "documents",
        "tickets",
        "matches",
        "results",
        "meetings",
        "emails",
        "tasks",
        "approvals",
        "rows",
        "sources",
        "nodes",
    ):
        val = out.get(key)
        if isinstance(val, list):
            if len(val) > 0:
                return True
    count = out.get("count")
    if isinstance(count, int) and count == 0:
        return False
    for key in (
        "employee",
        "ticket",
        "project",
        "approval",
        "document",
        "summary",
        "metrics",
        "data",
    ):
        val = out.get(key)
        if isinstance(val, Mapping) and len(val) > 0:
            return True
        if isinstance(val, list) and len(val) > 0:
            return True
    return count is None or (isinstance(count, int) and count > 0)


def _detect_replan_need(
    plan: ExecutionPlan,
    dag_output: DagExecutionOutput,
) -> tuple[str | None, list[str]]:
    """Detect high-confidence evidence gaps eligible for one bounded read-only replan."""
    missing: list[str] = []
    has_blocked_task = False
    has_knowledge_ok = False
    has_graph_ok = False
    has_approval_rule_truncated = False

    for out in dag_output.results.values():
        if not isinstance(out, Mapping):
            continue
        if out.get("domain") == "project" and out.get("status") == "ok":
            for item in (
                out.get("tasks", []) if isinstance(out.get("tasks"), list) else []
            ):
                if isinstance(item, Mapping) and (
                    item.get("status") in {"blocked", "delayed"}
                    or int(item.get("delay_days") or 0) > 0
                ):
                    has_blocked_task = True
        if out.get("domain") == "knowledge" and out.get("status") == "ok":
            if out.get("tool") == "mcp_query_knowledge_graph":
                has_graph_ok = True
            else:
                has_knowledge_ok = True
                for src in (
                    out.get("sources", [])
                    if isinstance(out.get("sources"), list)
                    else []
                ):
                    if not isinstance(src, Mapping):
                        continue
                    title = str(src.get("title") or "")
                    preview = str(src.get("preview") or "")
                    if ("DOA" in title or "授权" in title or "审批" in title) and (
                        "..." in preview or "…" in preview or len(preview) >= 240
                    ):
                        has_approval_rule_truncated = True

    if has_blocked_task and not has_knowledge_ok:
        missing.append("项目存在阻塞/延误任务，但尚未检索公司项目变更审批制度依据")
    elif has_blocked_task and has_approval_rule_truncated and not has_graph_ok:
        missing.append(
            "DOA/审批制度正文预览疑似截断，建议补充知识图谱或定向条款检索以核实审批链"
        )

    if not missing:
        return None, []
    return "；".join(missing), missing


async def audit_dag_results(
    plan: ExecutionPlan,
    dag_output: DagExecutionOutput,
    registry: DomainRegistry,
    *,
    control_model: Any | None = None,
    pro_model: Any | None = None,
    allow_replan: bool = False,
) -> CriticReport:
    """Run Critic audit: KB grounding block, disambiguation, bounded replan, conflict check."""
    if plan.require_kb_grounding:
        grounded, reason = _kb_has_valid_evidence(plan, dag_output.results)
        if not grounded:
            return CriticReport(
                status="kb_blocked",
                kb_grounded=False,
                kb_block_reason=reason,
            )

    clarification = _detect_clarification_need(dag_output, registry)
    if clarification is not None:
        return CriticReport(
            status="needs_clarification",
            kb_grounded=True,
            clarification=clarification,
        )

    if allow_replan:
        replan_reason, missing_evidence = _detect_replan_need(plan, dag_output)
        if replan_reason:
            return CriticReport(
                status="needs_replan",
                kb_grounded=True,
                replan_reason=replan_reason,
                missing_evidence=missing_evidence,
            )

    conflicts = _heuristic_cross_domain_conflicts(dag_output)
    non_kb_domains = {
        out.get("domain")
        for out in dag_output.results.values()
        if out.get("domain")
        and out.get("domain") != "knowledge"
        and out.get("status") == "ok"
        and _has_nonempty_domain_evidence(out)
    }
    audit_model = control_model if control_model is not None else pro_model
    if not conflicts and audit_model is not None and len(non_kb_domains) >= 2:
        adapter = SchemaAdapter(ConflictCheckResult)
        evidence_json = json.dumps(dag_output.results, ensure_ascii=False)[:6000]
        try:
            checked = await invoke_structured_with_repair(
                audit_model,
                [
                    SystemMessage(
                        content=f"{_CRITIC_CONFLICT_PROMPT}\n\n输出字段契约：\n{adapter.field_summary()}"
                    ),
                    HumanMessage(content=f"多域执行结果如下：\n{evidence_json}"),
                ],
                ConflictCheckResult,
                max_repairs=1,
            )
            if checked.has_conflict and checked.conflicts:
                conflicts.extend(checked.conflicts)
        except Exception as exc:
            logger.warning("Critic LLM conflict check skipped on error: %s", exc)

    if conflicts:
        return CriticReport(
            status="conflict_detected",
            kb_grounded=True,
            conflicts=conflicts,
        )

    return CriticReport(status="ok", kb_grounded=True)

"""L2 Pro DAG planner with static domain/tool/cycle validation."""

from __future__ import annotations

import json
from collections import deque
from collections.abc import Mapping, Sequence
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage

from runtime_service.middlewares.structured_output_guard import SchemaAdapter
from runtime_service.services.enterprise_office.domain_registry import DomainRegistry
from runtime_service.services.enterprise_office.router import (
    invoke_structured_with_repair,
)
from runtime_service.services.enterprise_office.schemas import ExecutionPlan
from runtime_service.services.enterprise_office.working_memory import (
    build_office_model_messages,
)

_L2_SYSTEM_PROMPT = """你是企业智能办公助手的 L2 旗舰 DAG 任务规划器。请根据用户需求与可用垂直域工具目录，输出一个可并发执行的有向无环图 ExecutionPlan JSON。

编排铁律：
1. 【只读先并发】所有互不依赖的只读任务（action_kind="read"）不要写多余的 depends_on，以便执行器并发加速。task_id 建议使用 t1, t2, t3...；参数字典字段名必须固定为 args（不要写成 params 或 description）。
2. 【参数精确与占位引用】每个任务的 args 必须严格匹配目录 required=[...] 参数名（例如 lookup_employee 传 {"query": "李明"}，query_hr_balance_and_assets 传 {"emp_id": "{{t1.employee.emp_id}}"}）。query_business_metrics 的 period 仅在用户给出具体年份/季度（如 "2026-Q4"）时填写，禁止填"上周"/"本周"等模糊时间词！后置依赖任务可用 "{{t1.employee.emp_id}}"、"{{t1.employee.email}}" 或 "{{t1}}" 引用前置结果。
3. 【写操作依赖前置查证】凡是写操作（update_project_task、submit_approval、send_email、save_meeting_minutes、schedule_meeting、create_admin_ticket、export_office_doc）必须将前置取证 task_id 填入 depends_on（例如查通讯录 hr_admin、查规则 knowledge、查台账 project），严禁盲写。
4. 【禁止伪造工具与跨权】tool_name 与 domain、action_kind 必须严格匹配目录，最多拆解 16 个任务（多写操作场景务必为所有待审批写操作保留槽位，避免重复查同一种只读工具），严禁出现环路依赖。
5. 【制度接地与去编号检索】只要任务涉及公司制度、审批层级/金额/会签要求、考勤请假、差旅报销或信息安全规定，必须包含 knowledge 域查询节点且将 require_kb_grounding 设为 true。特别注意：调用 mcp_query_project_knowledge 时，query 只能写通用规章主题（如 "研发项目超期阻塞变更审批条件、审批层级与会签要求"），严禁将具体项目编号/任务编号/员工ID（如 PRJ-Q4-PAY、TASK-PAY-03、EMP-1001）写进制度检索词里，避免被重排模型过滤！
6. 【双路改写】每个查询节点尽量填写消解指代后的 semantic_query 与核心实体词 keywords（最多 6 个）。
7. 【纯 JSON 输出】必须且只能输出一个合法 ExecutionPlan JSON 对象，严禁输出 Markdown 标题或任何多余解释文字。"""


def validate_execution_plan(plan: ExecutionPlan, registry: DomainRegistry) -> list[str]:
    """Verify tool existence, domain/action_kind consistency, and DAG acyclicity."""
    errors: list[str] = []
    seen_ids: set[str] = set()
    for node in plan.tasks:
        if node.task_id in seen_ids:
            errors.append(f"duplicate task_id: {node.task_id}")
        seen_ids.add(node.task_id)

        spec = registry.get_tool(node.tool_name)
        if spec is None:
            errors.append(f"{node.task_id}: unknown tool {node.tool_name}")
            continue
        if spec.domain != node.domain:
            errors.append(
                f"{node.task_id}: tool {node.tool_name} belongs to {spec.domain}, not {node.domain}"
            )
        if spec.action_kind != node.action_kind:
            errors.append(
                f"{node.task_id}: tool {node.tool_name} action_kind must be {spec.action_kind}"
            )
        if spec.action_kind == "read":
            for req in spec.required_args:
                val = node.args.get(req)
                if (
                    val is None
                    or (isinstance(val, str) and not val.strip())
                    or (isinstance(val, list) and len(val) == 0)
                ):
                    errors.append(
                        f"{node.task_id}: read tool {node.tool_name} missing required arg '{req}' in args"
                    )

    for node in plan.tasks:
        for dep in node.depends_on:
            if dep == node.task_id:
                errors.append(f"{node.task_id}: self dependency is forbidden")
            elif dep not in seen_ids:
                errors.append(f"{node.task_id}: missing dependency {dep}")

    if not errors:
        indegree = {node.task_id: len(set(node.depends_on)) for node in plan.tasks}
        dependents: dict[str, list[str]] = {node.task_id: [] for node in plan.tasks}
        for node in plan.tasks:
            for dep in set(node.depends_on):
                dependents[dep].append(node.task_id)
        queue = deque(tid for tid, deg in indegree.items() if deg == 0)
        visited = 0
        while queue:
            cur = queue.popleft()
            visited += 1
            for nxt in dependents[cur]:
                indegree[nxt] -= 1
                if indegree[nxt] == 0:
                    queue.append(nxt)
        if visited != len(plan.tasks):
            errors.append("execution plan contains cyclic depends_on graph")

    return errors


async def plan_l2_dag(
    pro_model: Any,
    user_query: str,
    history: Sequence[BaseMessage],
    registry: DomainRegistry,
    *,
    summary: str = "",
    working_memory: Mapping[str, Any] | None = None,
    existing_results: Mapping[str, Any] | None = None,
    missing_evidence: Sequence[str] | None = None,
    max_repairs: int = 2,
) -> ExecutionPlan:
    """Ask Pro Planner for an ExecutionPlan and statically verify DAG + registry rules."""
    adapter = SchemaAdapter(ExecutionPlan)
    is_replan = bool(missing_evidence)
    replan_rules = (
        "\n\n【有界补查重规划模式】\n"
        '1. 仅允许输出 action_kind="read" 的补查任务来弥补下列缺失证据，严禁输出 write 任务；\n'
        "2. task_id 请使用 r1, r2... 编号，避免覆盖首轮已有 t1, t2... 结果；\n"
        "3. 不要重复调用已经成功查询过的任务。"
        if is_replan
        else ""
    )
    sys_msg = SystemMessage(
        content=(
            f"{_L2_SYSTEM_PROMPT}{replan_rules}\n\n"
            f"可用垂直域与工具目录：\n{registry.describe_catalog()}\n\n"
            f"输出字段契约：\n{adapter.field_summary()}"
        )
    )
    effective_query = user_query
    if is_replan:
        existing_brief = json.dumps(
            {
                tid: {
                    "domain": out.get("domain") if isinstance(out, Mapping) else None,
                    "tool": out.get("tool") if isinstance(out, Mapping) else None,
                    "status": out.get("status") if isinstance(out, Mapping) else "ok",
                }
                for tid, out in (existing_results or {}).items()
            },
            ensure_ascii=False,
        )[:2000]
        gap_text = json.dumps(list(missing_evidence or []), ensure_ascii=False)
        effective_query = (
            f"用户原始需求：{user_query}\n"
            f"首轮已执行任务摘要：{existing_brief}\n"
            f"Critic 发现的缺失证据：{gap_text}\n"
            "请仅规划用于补齐上述缺失证据的只读 task。"
        )
    convo = build_office_model_messages(
        sys_msg,
        history,
        user_query=effective_query,
        summary=summary,
        working_memory=working_memory,
        max_recent=8,
    )

    for attempt in range(max_repairs + 1):
        plan = await invoke_structured_with_repair(
            pro_model, convo, ExecutionPlan, max_repairs=1
        )
        errors = validate_execution_plan(plan, registry)
        if is_replan:
            write_nodes = [n.task_id for n in plan.tasks if n.action_kind == "write"]
            if write_nodes:
                errors.append(f"replan mode forbids write tasks: {write_nodes}")
        if not errors:
            return plan
        if attempt >= max_repairs:
            raise ValueError(f"Invalid ExecutionPlan DAG: {errors}")
        convo.append(
            AIMessage(
                content=json.dumps(plan.model_dump(mode="json"), ensure_ascii=False)
            )
        )
        convo.append(
            HumanMessage(
                content=(
                    "规划存在静态拓扑或工具契约错误，请修正后重新输出完整 ExecutionPlan JSON：\n"
                    f"错误列表：{json.dumps(errors, ensure_ascii=False)}"
                )
            )
        )
    raise AssertionError("unreachable")

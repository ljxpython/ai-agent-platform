"""L2 DAG planner with Kahn cycle check, bounded depth/width, and catalog gating."""

from __future__ import annotations

import json
import re
from collections import defaultdict, deque
from collections.abc import Mapping, Sequence
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage

from runtime_service.middlewares.structured_output_guard import SchemaAdapter
from runtime_service.middlewares.working_memory import message_text
from runtime_service.runtime import with_internal_llm_tags
from runtime_service.runtime.model_caller import ResilientModelCaller
from runtime_service.services.enterprise_workflow_hybrid.domain_registry import (
    HybridDomainRegistry,
    SubAgentSpec,
)
from runtime_service.services.enterprise_workflow_hybrid.schemas import (
    ExecutionPlan,
    HybridDomain,
    TaskNode,
)
from runtime_service.services.enterprise_workflow_hybrid.working_memory import (
    format_working_memory_block,
)

MAX_PLAN_TASKS = 8
MAX_DAG_DEPTH = 3
_PLACEHOLDER_RE = re.compile(r"\$\{[a-zA-Z0-9_.-]+\}")
_PLAN_ADAPTER = SchemaAdapter(ExecutionPlan)

_L2_SYSTEM_PROMPT = """你是企业级混合工作流 L2 DAG 规划器，只输出合法 JSON，严禁输出 markdown 围栏以外的任何废话。
规则：
1. 只能从给定工具目录中选择 tool_name；
2. 对 compliance_approval 与 contract_audit 两个复杂域，只调用其唯一入口工具（run_compliance_approval_audit / run_contract_audit），禁止编造内部子工具名，也不要手动附加 submit_compliance_approval / export_contract_audit_memo 写节点（Sub-Agent 会在内部自动提出写提案）；
3. 互相独立的只读查询与 Sub-Agent 入口工具应留空 depends_on 以便同波次并发；
4. 有依赖的写操作（如创建工单、发邮件、安排会议，仅在用户明确要求对应动作时规划）使用 depends_on 指向上游只读任务，可用 "${t1.data.field}" 引用上游输出；
5. 当用户仅要求严格依据“企业知识库/制度文档条款”作答且未提供具体审批项目或合同时，仅规划 `knowledge` 域检索（如 `mcp_query_project_knowledge`），禁止擅自附加 `run_compliance_approval_audit`；
6. 总节点数 <= 8，最大依赖深度 <= 3。

必须严格使用如下 JSON 字段名（禁止使用 id / params / description / constraints）：
{
  "goal": "一句话目标总结",
  "tasks": [
    {
      "task_id": "t1",
      "domain": "hr_admin|knowledge|meeting|email|data|compliance_approval|contract_audit",
      "tool_name": "目录中精确的工具名",
      "args": {"参数名": "参数值"},
      "depends_on": [],
      "purpose": "步骤目的"
    }
  ]
}"""


def topological_waves(tasks: Sequence[TaskNode]) -> list[list[TaskNode]]:
    """Run Kahn topological sort and validate acyclic structure plus max depth."""
    by_id: dict[str, TaskNode] = {}
    for task in tasks:
        if task.task_id in by_id:
            raise ValueError(f"Duplicate task_id in DAG plan: {task.task_id}")
        by_id[task.task_id] = task

    indegree: dict[str, int] = {tid: 0 for tid in by_id}
    children: dict[str, list[str]] = defaultdict(list)
    for task in tasks:
        for dep in task.depends_on:
            if dep == task.task_id:
                raise ValueError(f"Self dependency detected on {task.task_id}")
            if dep not in by_id:
                raise ValueError(
                    f"Unknown dependency {dep!r} referenced by {task.task_id}"
                )
            indegree[task.task_id] += 1
            children[dep].append(task.task_id)

    queue: deque[str] = deque(tid for tid, deg in indegree.items() if deg == 0)
    waves: list[list[TaskNode]] = []
    visited = 0

    while queue:
        wave_size = len(queue)
        wave: list[TaskNode] = []
        next_ready: list[str] = []
        for _ in range(wave_size):
            tid = queue.popleft()
            visited += 1
            wave.append(by_id[tid])
            for child_id in children[tid]:
                indegree[child_id] -= 1
                if indegree[child_id] == 0:
                    next_ready.append(child_id)
        waves.append(wave)
        queue.extend(next_ready)

    if visited != len(by_id):
        raise ValueError("Cycle detected in L2 DAG execution plan")
    if len(waves) > MAX_DAG_DEPTH:
        raise ValueError(f"DAG depth {len(waves)} exceeds limit {MAX_DAG_DEPTH}")
    return waves


def validate_execution_plan(
    plan: ExecutionPlan, registry: HybridDomainRegistry
) -> list[list[TaskNode]]:
    """Validate tool visibility, domain ownership, args schema, and DAG topology."""
    if len(plan.tasks) > MAX_PLAN_TASKS:
        raise ValueError(f"Task count {len(plan.tasks)} exceeds limit {MAX_PLAN_TASKS}")

    for task in plan.tasks:
        spec = registry.get_visible_tool(task.tool_name)
        if spec is None:
            raise ValueError(f"Unknown or non-visible tool in plan: {task.tool_name}")
        if spec.domain != task.domain:
            raise ValueError(
                f"Tool {task.tool_name} belongs to {spec.domain}, not {task.domain}"
            )
        model_cls = (
            spec.entry_input_model
            if isinstance(spec, SubAgentSpec)
            else spec.input_model
        )
        _validate_static_args(task.args, model_cls)

    return topological_waves(plan.tasks)


def _contains_placeholder(value: Any) -> bool:
    if isinstance(value, str):
        return bool(_PLACEHOLDER_RE.search(value))
    if isinstance(value, Mapping):
        return any(_contains_placeholder(v) for v in value.values())
    if isinstance(value, list):
        return any(_contains_placeholder(item) for item in value)
    return False


def _validate_static_args(args: Mapping[str, Any], input_model: Any) -> None:
    if any(_contains_placeholder(v) for v in args.values()):
        known_fields = set(input_model.model_fields.keys())
        unknown = set(args.keys()) - known_fields
        if unknown:
            raise ValueError(
                f"Unexpected args for {input_model.__name__}: {sorted(unknown)}"
            )
        return
    input_model.model_validate(dict(args))


def _normalize_plan_raw(raw_text: str, registry: HybridDomainRegistry) -> str:
    """Coerce harmless LLM key aliases (id/params/description) into strict ExecutionPlan JSON."""
    text = raw_text.strip()
    if "```" in text:
        match = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
        if match:
            text = match.group(1).strip()
    try:
        parsed = json.loads(text)
    except Exception:
        return raw_text
    if not isinstance(parsed, dict) or not isinstance(parsed.get("tasks"), list):
        return raw_text

    normalized_tasks: list[dict[str, Any]] = []
    for idx, item in enumerate(parsed["tasks"], start=1):
        if not isinstance(item, dict):
            continue
        tool_name = str(item.get("tool_name") or item.get("tool") or "").strip()
        spec = registry.get_visible_tool(tool_name) if tool_name else None
        raw_args = item.get("args")
        if raw_args is None:
            raw_args = item.get("params") if "params" in item else item.get("input")
        normalized_tasks.append(
            {
                "task_id": str(item.get("task_id") or item.get("id") or f"t{idx}"),
                "domain": str(
                    item.get("domain") or (spec.domain if spec is not None else "")
                ),
                "tool_name": tool_name,
                "args": dict(raw_args) if isinstance(raw_args, Mapping) else {},
                "depends_on": list(item.get("depends_on") or []),
                "purpose": str(item.get("purpose") or item.get("description") or "")[
                    :300
                ],
            }
        )
    return json.dumps(
        {
            "goal": str(parsed.get("goal") or "执行多域协同计划")[:500],
            "tasks": normalized_tasks,
        },
        ensure_ascii=False,
    )


async def build_l2_plan(
    *,
    query: str,
    intent_domains: Sequence[HybridDomain],
    clarification_answer: str | None,
    working_memory: Mapping[str, Any] | None,
    rolling_summary: str | None,
    registry: HybridDomainRegistry,
    flash_caller: ResilientModelCaller,
) -> ExecutionPlan:
    """Ask Flash Planner for a JSON ExecutionPlan and validate before returning."""
    catalog = registry.describe_catalog()
    memory_block = format_working_memory_block(working_memory, rolling_summary)
    prompt_parts = [
        f"可用工具目录（仅暴露直连工具与 Sub-Agent 入口）：\n{catalog}",
        f"候选业务域：{', '.join(intent_domains) or 'auto'}",
    ]
    if memory_block:
        prompt_parts.append(f"上下文记忆：\n{memory_block}")
    if clarification_answer:
        prompt_parts.append(f"用户补充澄清信息：{clarification_answer}")
    prompt_parts.append(f"用户目标：{query}")

    messages = [
        SystemMessage(content=_L2_SYSTEM_PROMPT),
        HumanMessage(content="\n\n".join(prompt_parts)),
    ]
    last_error: Exception | None = None
    for attempt in range(2):
        if attempt > 0 and last_error is not None:
            messages.append(
                HumanMessage(
                    content=f"上一版 DAG 校验失败（{last_error}），请严格使用 task_id / domain / tool_name / args / depends_on / purpose 字段名修正，只输出合法 JSON。"
                )
            )
        outcome = await flash_caller.ainvoke_with_outcome(
            messages,
            config=with_internal_llm_tags(),
        )
        raw = _normalize_plan_raw(message_text(outcome.message), registry)
        try:
            plan = _PLAN_ADAPTER.validate(raw)
            validate_execution_plan(plan, registry)
            return plan
        except Exception as exc:
            last_error = exc
    raise ValueError(f"L2 DAG planning validation failed: {last_error}")

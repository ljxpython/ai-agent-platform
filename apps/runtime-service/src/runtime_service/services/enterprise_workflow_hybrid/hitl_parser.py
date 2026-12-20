"""HITL resume parser, edit schema re-validator, and idempotent write executor."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from typing import Any

from langgraph.errors import GraphBubbleUp

from runtime_service.errors import (
    TokenBudgetExceededError,
    TokenBudgetUnverifiableError,
)
from runtime_service.services.enterprise_workflow_hybrid.domain_registry import (
    HybridDomainRegistry,
)
from runtime_service.services.enterprise_workflow_hybrid.schemas import (
    HitlDecision,
    HitlOutcome,
    HybridDomain,
)


def parse_clarification_resume(resume_value: Any) -> str:
    """Extract user's clarification string from platform-web schema_version=1 or raw text."""
    if isinstance(resume_value, str):
        return resume_value.strip()
    if isinstance(resume_value, Mapping):
        values = resume_value.get("values")
        if isinstance(values, Mapping) and values:
            joined = "; ".join(
                f"{k}: {v}" for k, v in values.items() if str(v or "").strip()
            )
            if joined:
                return joined[:500]
        decisions = resume_value.get("decisions")
        if (
            isinstance(decisions, list)
            and decisions
            and isinstance(decisions[0], Mapping)
        ):
            edited = decisions[0].get("edited_action")
            if isinstance(edited, Mapping) and isinstance(edited.get("args"), Mapping):
                for key in (
                    "clarification_answer",
                    "selected_answer",
                    "answer",
                    "text",
                    "value",
                ):
                    val = edited["args"].get(key)
                    if isinstance(val, str) and val.strip():
                        return val.strip()
    return str(resume_value or "").strip()[:500]


def parse_hitl_decisions(resume_value: Any, action_count: int) -> list[HitlDecision]:
    """Normalize platform-web {decisions: [{type, edited_action}]} or legacy dicts into HitlDecision."""
    if action_count <= 0:
        return []

    if isinstance(resume_value, str):
        normalized = resume_value.strip().lower()
        choice = (
            "approve"
            if normalized in {"approve", "approved", "yes", "ok", "同意", "批准"}
            else "reject"
        )
        return [
            HitlDecision(
                index=idx,
                decision=choice,
                reason=None if choice == "approve" else resume_value[:200],
            )
            for idx in range(action_count)
        ]

    raw_items: list[Any]
    if isinstance(resume_value, Mapping):
        if isinstance(resume_value.get("decisions"), list):
            raw_items = list(resume_value["decisions"])
        else:
            raw_items = [resume_value] * action_count
    elif isinstance(resume_value, Sequence):
        raw_items = list(resume_value)
    else:
        return [
            HitlDecision(index=idx, decision="reject", reason="invalid_hitl_payload")
            for idx in range(action_count)
        ]

    by_index: dict[int, HitlDecision] = {}
    for pos, item in enumerate(raw_items):
        if isinstance(item, Mapping):
            idx = int(item.get("index", pos))
            raw_dec = (
                str(
                    item.get("type")
                    or item.get("decision")
                    or item.get("action")
                    or "reject"
                )
                .strip()
                .lower()
            )
            dec = raw_dec if raw_dec in {"approve", "edit", "reject"} else "reject"
            edited_action = item.get("edited_action")
            if isinstance(edited_action, Mapping) and isinstance(
                edited_action.get("args"), Mapping
            ):
                edited = edited_action.get("args")
            elif "edited_args" in item:
                edited = item.get("edited_args")
            else:
                edited = item.get("args")
            by_index[idx] = HitlDecision(
                index=idx,
                decision=dec,  # type: ignore[arg-type]
                edited_args=dict(edited) if isinstance(edited, Mapping) else None,
                reason=str(item.get("message") or item.get("reason") or "")[:300]
                or None,
            )

    return [
        by_index.get(
            idx,
            HitlDecision(
                index=idx, decision="reject", reason="missing_decision_for_index"
            ),
        )
        for idx in range(action_count)
    ]


async def apply_hitl_decisions(
    *,
    pending_writes: Sequence[Mapping[str, Any]],
    decisions: Sequence[HitlDecision],
    registry: HybridDomainRegistry,
    backend: Any,
    executed_keys: Sequence[str],
    tenant_id: str,
    project_id: str,
) -> tuple[list[HitlOutcome], list[str]]:
    """Validate approved/edited writes, enforce tenant & conflict rules, and run idempotently."""
    seen_keys = set(executed_keys)
    newly_executed: list[str] = []
    outcomes: list[HitlOutcome] = []

    for idx, pending in enumerate(pending_writes):
        decision = (
            decisions[idx]
            if idx < len(decisions)
            else HitlDecision(index=idx, decision="reject")
        )
        task_id = str(pending.get("task_id") or f"w_{idx}")
        domain_raw = str(pending.get("domain") or "")
        tool_name = str(pending.get("tool_name") or "")
        idem_key = str(pending.get("idempotency_key") or f"idem_{idx}")

        if idem_key in seen_keys:
            outcomes.append(
                HitlOutcome(
                    task_id=task_id,
                    tool_name=tool_name,
                    idempotency_key=idem_key,
                    decision=decision.decision,
                    status="skipped_idempotent",
                    detail="幂等键已执行过，中断重放跳过重复写入。",
                )
            )
            continue

        if decision.decision == "reject":
            outcomes.append(
                HitlOutcome(
                    task_id=task_id,
                    tool_name=tool_name,
                    idempotency_key=idem_key,
                    decision="reject",
                    status="rejected",
                    detail=decision.reason or "人工审批拒绝执行该写操作。",
                )
            )
            continue

        domain_val: HybridDomain = domain_raw  # type: ignore[assignment]
        write_spec = registry.get_write_tool(domain_val, tool_name)
        if write_spec is None:
            outcomes.append(
                HitlOutcome(
                    task_id=task_id,
                    tool_name=tool_name,
                    idempotency_key=idem_key,
                    decision=decision.decision,
                    status="validation_error",
                    detail=f"写工具未在白名单注册或跨域越权：{domain_raw}.{tool_name}",
                )
            )
            continue

        base_args = dict(pending.get("args") or {})
        merged_args = (
            {**base_args, **decision.edited_args}
            if decision.decision == "edit" and isinstance(decision.edited_args, Mapping)
            else base_args
        )
        # Lock immutable tenant/project bindings when present in tool schema.
        model_fields = write_spec.input_model.model_fields
        if "tenant_id" in model_fields:
            merged_args["tenant_id"] = tenant_id
        if (
            "project_id" in model_fields
            and base_args.get("project_id")
            and decision.decision == "edit"
        ):
            if merged_args.get("project_id") != base_args.get("project_id"):
                outcomes.append(
                    HitlOutcome(
                        task_id=task_id,
                        tool_name=tool_name,
                        idempotency_key=idem_key,
                        decision=decision.decision,
                        status="validation_error",
                        detail="禁止在 HITL 编辑阶段篡改已锁定的 project_id。",
                    )
                )
                continue

        try:
            validated_args = write_spec.input_model.model_validate(
                merged_args
            ).model_dump()
        except Exception as exc:
            outcomes.append(
                HitlOutcome(
                    task_id=task_id,
                    tool_name=tool_name,
                    idempotency_key=idem_key,
                    decision=decision.decision,
                    status="validation_error",
                    detail=f"HITL 参数 Schema 校验失败：{str(exc)[:280]}",
                )
            )
            continue

        applicant = str(validated_args.get("applicant_emp_id") or "").strip()
        approver = str(validated_args.get("approver_emp_id") or "").strip()
        if applicant and approver and applicant == approver:
            outcomes.append(
                HitlOutcome(
                    task_id=task_id,
                    tool_name=tool_name,
                    idempotency_key=idem_key,
                    decision=decision.decision,
                    status="validation_error",
                    detail=f"违反利益回避原则：applicant_emp_id 与 approver_emp_id 不可同为 {applicant}。",
                )
            )
            continue

        try:
            raw = write_spec.handler(
                {**validated_args, "_idempotency_key": idem_key}, backend
            )
            if asyncio.iscoroutine(raw):
                raw = await raw
        except (
            asyncio.CancelledError,
            GraphBubbleUp,
            TokenBudgetExceededError,
            TokenBudgetUnverifiableError,
        ):
            raise
        except Exception as exc:
            outcomes.append(
                HitlOutcome(
                    task_id=task_id,
                    tool_name=tool_name,
                    idempotency_key=idem_key,
                    decision=decision.decision,
                    status="error",
                    detail=f"写操作执行失败：{str(exc)[:280]}",
                )
            )
            continue

        data = dict(raw) if isinstance(raw, Mapping) else {"result": raw}
        seen_keys.add(idem_key)
        newly_executed.append(idem_key)
        outcomes.append(
            HitlOutcome(
                task_id=task_id,
                tool_name=tool_name,
                idempotency_key=idem_key,
                decision=decision.decision,
                status="executed",
                detail=str(data.get("message") or "已通过 HITL 确认并幂等执行。"),
                data=data,
            )
        )

    return outcomes, newly_executed

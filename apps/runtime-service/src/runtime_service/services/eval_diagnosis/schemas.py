"""Schemas and normalized DTO builders for eval_diagnosis."""

from __future__ import annotations

from typing import TypedDict


class OptimizationActionItem(TypedDict, total=False):
    area: str
    change: str
    diff: str


def normalize_optimization_action_items(
    action_items: list[OptimizationActionItem],
) -> list[dict[str, str]]:
    """Normalize LLM-emitted action items into canonical {area, change, diff?} dicts."""
    normalized: list[dict[str, str]] = []
    for raw_item in action_items[:8]:
        if not isinstance(raw_item, dict):
            continue
        area = str(
            raw_item.get("area")
            or raw_item.get("category")
            or raw_item.get("module")
            or raw_item.get("priority")
            or raw_item.get("优先级")
            or raw_item.get("归属")
            or "agent"
        )
        change = str(
            raw_item.get("change")
            or raw_item.get("action")
            or raw_item.get("description")
            or raw_item.get("summary")
            or raw_item.get("title")
            or raw_item.get("动作")
            or raw_item.get("改法")
            or raw_item.get("描述")
            or ""
        )
        diff = str(
            raw_item.get("diff")
            or raw_item.get("example")
            or raw_item.get("before_after")
            or ""
        )
        if not change and raw_item:
            change = "；".join(
                f"{k}: {v}"
                for k, v in raw_item.items()
                if k not in {"area", "diff"} and v
            )
        normalized.append(
            {"area": area, "change": change, **({"diff": diff} if diff else {})}
        )
    return normalized

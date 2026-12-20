"""L0 fast-path router (with anaphora guard) and L1 Flash classifier."""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage

from runtime_service.middlewares.structured_output_guard import SchemaAdapter
from runtime_service.middlewares.working_memory import message_text
from runtime_service.runtime import with_internal_llm_tags
from runtime_service.runtime.model_caller import ResilientModelCaller
from runtime_service.services.enterprise_workflow_hybrid.domain_registry import (
    HybridDomainRegistry,
)
from runtime_service.services.enterprise_workflow_hybrid.schemas import L1Classification
from runtime_service.services.enterprise_workflow_hybrid.working_memory import (
    format_working_memory_block,
    has_anaphoric_reference,
)


@dataclass(frozen=True, slots=True)
class L0FaqEntry:
    phrase: str
    answer: str


L0_FAQ_ENTRIES: tuple[L0FaqEntry, ...] = (
    L0FaqEntry(
        "你好",
        "你好！我是企业级混合工作流协同助手，可协助处理人事行政、会议邮件、合规特批穿透与多版本合同审计。请告诉我需要核查的工号、项目号或合同编号。",
    ),
    L0FaqEntry("在吗", "在的，随时可以开始处理你的办公协同、合规审批或合同审计需求。"),
    L0FaqEntry(
        "你是谁",
        "我是企业级混合工作流协同助手（enterprise_workflow_hybrid），采用阶段化编排与只读 Sub-Agent 协同架构，写操作均经人工 HITL 确认后幂等落库。",
    ),
    L0FaqEntry(
        "你能做什么",
        "支持员工/台账/日程/邮件/指标直连查询，也支持合规特批动态分支穿透与多版本合同长文审计，所有高风险写操作统一汇聚至单次人工审批执行。",
    ),
    L0FaqEntry("谢谢", "不客气，后续如有继续核查或修改审批参数的需求，随时告诉我。"),
)

_L0_EXACT_MAP: dict[str, str] = {entry.phrase: entry.answer for entry in L0_FAQ_ENTRIES}
_MUTATING_OR_BUSINESS_HINTS = (
    "查",
    "审批",
    "合同",
    "邮件",
    "会议",
    "员工",
    "项目",
    "指标",
    "工单",
    "制度",
    "红线",
    "知识库",
    "PRJ-",
    "CTR-",
    "EMP-",
)


def _char_bigrams(text: str) -> Counter[str]:
    cleaned = "".join(text.lower().split())
    if len(cleaned) <= 1:
        return Counter([cleaned] if cleaned else [])
    return Counter(cleaned[i : i + 2] for i in range(len(cleaned) - 1))


def _cosine(a: Counter[str], b: Counter[str]) -> float:
    if not a or not b:
        return 0.0
    common = set(a.keys()) & set(b.keys())
    if not common:
        return 0.0
    dot = sum(a[k] * b[k] for k in common)
    norm_a = math.sqrt(sum(v * v for v in a.values()))
    norm_b = math.sqrt(sum(v * v for v in b.values()))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


def try_l0_route(query: str) -> str | None:
    """Short-circuit purely conversational small talk; force anaphoric or longer queries downstream."""
    cleaned = query.strip()
    if not cleaned or len(cleaned) > 25:
        return None
    if has_anaphoric_reference(cleaned):
        return None
    if any(token in cleaned for token in _MUTATING_OR_BUSINESS_HINTS):
        return None

    normalized = cleaned.rstrip("。！？!?.~～")
    if normalized in _L0_EXACT_MAP:
        return _L0_EXACT_MAP[normalized]

    q_vec = _char_bigrams(normalized)
    scored = sorted(
        (
            (_cosine(q_vec, _char_bigrams(entry.phrase)), entry)
            for entry in L0_FAQ_ENTRIES
        ),
        key=lambda item: item[0],
        reverse=True,
    )
    if len(scored) >= 2:
        top_score, top_entry = scored[0]
        second_score, _ = scored[1]
        if top_score >= 0.90 and (top_score - second_score) >= 0.08:
            return top_entry.answer
    return None


_L1_ADAPTER = SchemaAdapter(L1Classification)

_L1_SYSTEM_PROMPT = """你是企业级工作流路由分类器，只输出合法 JSON，禁止闲聊。
判断用户请求是：
- "L1": 无需任何工具或跨系统检索即可可靠作答的纯概念/格式说明问题（附 direct_reply）；
- "L2": 需要查询员工、台账、会议、邮件、经营指标、知识库、合规特批穿透或合同审计，或涉及任何写操作建议的复杂请求。
若用户明确要求“依据企业知识库/制度条款/文档红线”作答，请将 require_kb_grounding 设为 true 并把 "knowledge" 纳入 intent_domains。

输出 Schema:
{"tier":"L1|L2","intent_domains":["hr_admin|knowledge|meeting|email|data|compliance_approval|contract_audit"],"require_kb_grounding":false,"direct_reply":null}"""


async def classify_l1(
    *,
    query: str,
    registry: HybridDomainRegistry,
    working_memory: Mapping[str, Any] | None,
    rolling_summary: str | None,
    flash_caller: ResilientModelCaller,
) -> L1Classification:
    """Classify request into L1 direct answer or L2 multi-domain DAG orchestration."""
    memory_block = format_working_memory_block(working_memory, rolling_summary)
    domain_list = ", ".join(registry.domains.keys())
    human_prompt = (
        f"可用业务域：{domain_list}\n"
        f"{memory_block + chr(10) if memory_block else ''}"
        f"当前用户输入：{query}"
    )
    outcome = await flash_caller.ainvoke_with_outcome(
        [SystemMessage(content=_L1_SYSTEM_PROMPT), HumanMessage(content=human_prompt)],
        config=with_internal_llm_tags(),
    )
    raw = message_text(outcome.message)
    try:
        parsed = _L1_ADAPTER.validate(raw)
    except Exception:
        return L1Classification(
            tier="L2",
            intent_domains=list(registry.domains.keys())[:2],  # type: ignore[arg-type]
            require_kb_grounding=False,
        )
    if parsed.tier == "L1" and not (parsed.direct_reply or "").strip():
        parsed = parsed.model_copy(update={"tier": "L2"})
    return parsed

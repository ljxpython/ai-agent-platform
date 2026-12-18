"""Isolated per-case detective SubAgent (`case_auditor`) for eval_diagnosis."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from deepagents.middleware.subagents import CompiledSubAgent
from langchain.agents import create_agent

from runtime_service.middlewares import (
    ExecutionBudgetMiddleware,
    ModelCallTimeoutMiddleware,
    ModelErrorMiddleware,
    PiiRedactionMiddleware,
    SoftToolCallBudgetMiddleware,
    StructuredOutputGuardMiddleware,
)
from runtime_service.services.eval_diagnosis.schemas import (
    CaseAuditReportSchema,
    build_case_audit_fallback,
)
from runtime_service.services.eval_diagnosis.tools import make_case_auditor_tools

CASE_AUDITOR_SYSTEM_PROMPT = """你是评测诊断单题侦探子智能体（case_auditor），每次只负责深入核查 **1 道**失败评测用例并返还结构化 JSON 取证报告。

工作铁律：
1. 【一步取全貌】收到 `run_id` 与 `case_key` 后，**第一步直接调用 `read_case_diagnosis_packet(run_id, case_key)`**；禁止猜测或编造任何未从工具返回中看到的事实。
2. 【冷路径节制】只有在 `packet_meta.truncated == true` 且关键对话/异常被折叠、或 `infra_and_error_signals` 需要下钻某条具体报错 `span_id` 时，才允许额外调用 **最多 1 次** `fetch_cleaned_agent_trace(run_id, case_key, focus="span_detail", span_id=...)`；严禁调用 `focus="waterfall"`。
3. 【三层归因 + 基础设施优先】
   - 先核对 `infra_and_error_signals`（`has_infra_anomaly`、`model_errors`、`high_risk_logs`）：若上游 HTTP 429 / 503 / 超时 / 沙箱报错导致流程中断或无输出，归为 `infra_error`；
   - 再核对 `eval_rubric`（`turns`/`expectations`/`target_graph_tools`/`metrics` 裁判 `reason`）与 `agent_execution_transcript`：区分是考题设置/工具要求不存在导致的 `eval_artifact_issue`，还是 `data_gap`、`retrieval_gap` 或 `reasoning_gap`；同时客观评估裁判评分是否合理（`accurate` / `too_strict` / `standard_mismatch`）。
4. 【强制结构化输出（严禁只写散文）】最终回复**只输出一个合法 JSON 对象**，严格遵守以下字段契约：
```json
{
  "case_key": "被指派的 case_key",
  "root_cause_layer": "eval_artifact_issue | infra_error | data_gap | retrieval_gap | reasoning_gap",
  "judge_validity": "accurate | too_strict | standard_mismatch",
  "broken_turn": "明确写出第几轮对话/哪个工具/或哪条 HTTP 429/503 异常导致失败",
  "evidence_quotes": [
    "裁判 reason 原文关键句",
    "被测 Agent 回复或 429/503 异常关键原文（总计 <= 300 字）"
  ],
  "minimal_fix_target": "具体应修改的 System Prompt 条目 / Tool 参数或说明 / 考题断言 / 限流重试策略"
}
```"""


def build_case_auditor_subagent(
    *,
    model: Any,
    facts: Any,
    startup_metadata: Mapping[str, Any] | None = None,
    attempt_timeout_seconds: float | None = None,
    pii: Any | None = None,
    tools: list[Any] | None = None,
) -> CompiledSubAgent:
    """Create a read-only, flash-mode, budget-isolated CompiledSubAgent for one-case RCA."""
    subagent_tools = tools if tools is not None else make_case_auditor_tools(facts)
    middleware: list[Any] = [
        ExecutionBudgetMiddleware(
            run_limit=5,
            warning_calls=1,
            exit_behavior="end",
            scope="subagent",
            graph_key="eval_diagnosis",
        ),
        SoftToolCallBudgetMiddleware(
            run_limit=4,
            warning_calls=1,
            scope="subagent",
            graph_key="eval_diagnosis",
        ),
        StructuredOutputGuardMiddleware(
            CaseAuditReportSchema,
            max_repairs=2,
            fallback_factory=build_case_audit_fallback,
            graph_key="eval_diagnosis",
        ),
    ]
    if startup_metadata is not None:
        middleware.append(ModelErrorMiddleware(startup_metadata))
    if attempt_timeout_seconds is not None:
        middleware.append(ModelCallTimeoutMiddleware(attempt_timeout_seconds))
    if pii is not None and getattr(pii, "enabled", False):
        middleware.append(PiiRedactionMiddleware(pii))

    runnable = create_agent(
        model=model,
        tools=subagent_tools,
        system_prompt=CASE_AUDITOR_SYSTEM_PROMPT,
        middleware=middleware,
        name="case_auditor",
    )
    return {
        "name": "case_auditor",
        "description": (
            "单题诊断侦探子智能体：物理隔离地深度排查某 1 道失败评测用例（读取 CaseDiagnosisPacket、"
            "核对裁判 reason、对话上下文与 429/503 日志），并返回结构化 CaseAuditReport JSON。"
        ),
        "runnable": runnable,
    }


__all__ = ["CASE_AUDITOR_SYSTEM_PROMPT", "build_case_auditor_subagent"]

"""Core schemas and LangGraph state definitions for enterprise_office_assistant."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Annotated, Any, Literal, NotRequired

from langchain.agents.middleware.types import PrivateStateAttr
from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages
from pydantic import BaseModel, ConfigDict, Field, model_validator
from typing_extensions import TypedDict

OfficeDomain = Literal[
    "hr_admin",
    "knowledge",
    "meeting",
    "project",
    "approval",
    "email",
    "document",
    "data",
]

ALL_OFFICE_DOMAINS: tuple[OfficeDomain, ...] = (
    "hr_admin",
    "knowledge",
    "meeting",
    "project",
    "approval",
    "email",
    "document",
    "data",
)


class L1Decision(BaseModel):
    """Flash-level structured triage decision: handle simple single-domain or escalate."""

    model_config = ConfigDict(extra="ignore")

    is_multi_intent: bool = Field(
        description="Whether the query contains multiple intents or cross-domain steps"
    )
    needs_deep_reasoning: bool = Field(
        description="Whether the query needs cross-turn disambiguation, conflict analysis, or multi-step planning"
    )
    target_domain: OfficeDomain | None = Field(
        default=None,
        description="Target single office domain when the query is a simple single-intent request",
    )
    tool_name: str | None = Field(
        default=None,
        description="Target read-only tool name for single-domain fast path",
    )
    args: dict[str, Any] = Field(
        default_factory=dict,
        description="Tool arguments extracted for single-domain execution",
    )
    semantic_query: str = Field(
        default="",
        description="Self-contained rewritten query with resolved references",
    )
    keywords: list[str] = Field(
        default_factory=list,
        max_length=8,
        description="Key entity tokens for lexical or policy retrieval",
    )
    require_kb_grounding: bool = Field(
        default=False,
        description="True when answering requires grounding in company policy/knowledge base",
    )
    direct_reply_allowed: bool = Field(
        default=False,
        description="True only for pure greetings or harmless conversational ack without tool calls",
    )


class TaskNode(BaseModel):
    """Single task node in an L2 DAG ExecutionPlan."""

    model_config = ConfigDict(extra="ignore")

    task_id: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,31}$")
    domain: OfficeDomain
    tool_name: str = Field(min_length=1, max_length=128)
    action_kind: Literal["read", "write"]
    args: dict[str, Any] = Field(default_factory=dict)
    semantic_query: str = ""
    keywords: list[str] = Field(default_factory=list, max_length=8)
    depends_on: list[str] = Field(default_factory=list)
    rationale: str = Field(default="", max_length=300)

    @model_validator(mode="before")
    @classmethod
    def _normalize_llm_aliases(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        out = dict(data)
        if "args" not in out:
            for alias in ("params", "arguments", "tool_args", "input"):
                if isinstance(out.get(alias), dict):
                    out["args"] = dict(out[alias])
                    break
        if not out.get("rationale") and isinstance(out.get("description"), str):
            out["rationale"] = out["description"][:300]
        elif isinstance(out.get("rationale"), str) and len(out["rationale"]) > 300:
            out["rationale"] = out["rationale"][:300]
        if isinstance(out.get("keywords"), list) and len(out["keywords"]) > 8:
            out["keywords"] = out["keywords"][:8]
        return out


class ExecutionPlan(BaseModel):
    """Bounded DAG execution plan emitted by L2 Pro Planner."""

    model_config = ConfigDict(extra="ignore")

    tasks: list[TaskNode] = Field(min_length=1, max_length=16)
    require_kb_grounding: bool = False
    summary_goal: str = Field(default="", max_length=300)


class ConflictItem(BaseModel):
    """Structured cross-domain factual contradiction detected by Critic."""

    model_config = ConfigDict(extra="forbid")

    topic: str = Field(min_length=1, max_length=120)
    sources: list[str] = Field(default_factory=list, max_length=6)
    description: str = Field(min_length=1, max_length=500)
    severity: Literal["low", "medium", "high"] = "medium"


class ConflictCheckResult(BaseModel):
    """Structured output schema for lightweight LLM cross-domain conflict detection."""

    model_config = ConfigDict(extra="forbid")

    has_conflict: bool = False
    conflicts: list[ConflictItem] = Field(default_factory=list, max_length=6)


class ClarificationRequest(BaseModel):
    """Structured clarification request when Low-Confidence A (missing/ambiguous info) triggers."""

    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=200)
    question: str = Field(min_length=1, max_length=500)
    options: list[str] = Field(default_factory=list, max_length=10)
    target_field: str = ""
    target_task_id: str = ""


class CriticReport(BaseModel):
    """Post-DAG audit verdict enforcing grounding, disambiguation, replan, and conflict disclosure."""

    model_config = ConfigDict(extra="forbid")

    status: Literal[
        "ok",
        "kb_blocked",
        "needs_clarification",
        "needs_replan",
        "conflict_detected",
    ]
    kb_grounded: bool = True
    kb_block_reason: str | None = None
    clarification: ClarificationRequest | None = None
    conflicts: list[ConflictItem] = Field(default_factory=list)
    replan_reason: str | None = None
    missing_evidence: list[str] = Field(default_factory=list)


class PendingWriteAction(BaseModel):
    """Staged write operation awaiting HITL approval and idempotent execution."""

    model_config = ConfigDict(extra="forbid")

    task_id: str
    domain: OfficeDomain
    tool_name: str
    args: dict[str, Any] = Field(default_factory=dict)
    rationale: str = ""
    idempotency_key: str


class EnterpriseOfficeState(TypedDict):
    """Outer StateGraph state schema compatible with LangGraph Checkpointer and WorkingMemory."""

    messages: Annotated[Sequence[AnyMessage], add_messages]
    office_working_memory: NotRequired[Annotated[dict[str, Any], PrivateStateAttr]]
    conversation_summary: NotRequired[str]
    summarized_until_count: NotRequired[int]
    user_query: NotRequired[str]
    route_trace: NotRequired[dict[str, Any]]
    execution_plan: NotRequired[dict[str, Any] | None]
    dag_results: NotRequired[dict[str, Any]]
    pending_writes: NotRequired[list[dict[str, Any]]]
    critic_report: NotRequired[dict[str, Any] | None]
    clarification_answer: NotRequired[str | None]
    hitl_outcomes: NotRequired[list[dict[str, Any]]]
    executed_idempotency_keys: NotRequired[dict[str, dict[str, Any]]]
    direct_reply_text: NotRequired[str | None]
    run_started_at: NotRequired[str | None]
    run_started_epoch: NotRequired[float | None]

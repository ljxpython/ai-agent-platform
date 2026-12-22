"""Authoring Copilot graph composition root with industrial resilience, working memory, and deep reasoning."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import HumanMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_openai import ChatOpenAI
from langgraph.pregel import Pregel

from runtime_service.errors import RuntimeAuthError
from runtime_service.middlewares import (
    ExecutionBudgetMiddleware,
    ReadOnlyToolCacheMiddleware,
    SoftToolCallBudgetMiddleware,
    StateSizeAlertMiddleware,
    TimeoutWrapupMiddleware,
    ToolTimeoutMiddleware,
    build_in_memory_context_head_middlewares,
    build_in_memory_context_tail_middlewares,
    build_in_memory_summarization,
    build_loop_detection_middlewares,
    build_model_resilience_middlewares,
)
from runtime_service.observability import with_langfuse_tracing
from runtime_service.observability.startup import StartupDiagnostics
from runtime_service.runtime import (
    AgentDefaults,
    RuntimeContext,
    build_fallback_model,
    build_model,
    fetch_model_bundle,
    parse_runtime_context,
    reject_untrusted_configurable,
    resolve_runtime_config,
    runtime_context_hash,
    verified_delegation_from_user,
)
from runtime_service.runtime.modes import apply_reasoning, resolve_mode
from runtime_service.runtime.pii import pii_config_for_facts
from runtime_service.runtime.run_budget import RUN_BUDGET_KEY, read_run_budget
from runtime_service.services.eval_copilot.approval import (
    CopilotWorkingMemoryMiddleware,
    EvalCopilotState,
    _build_hitl_middleware,
)
from runtime_service.services.eval_copilot.capabilities import TOOL_NAMES
from runtime_service.services.eval_copilot.prompts import (
    COPILOT_SUMMARY_PROMPT,
    SYSTEM_PROMPT,
)
from runtime_service.services.eval_copilot.schemas import validate_case_draft
from runtime_service.services.eval_copilot.tools import (
    _normalize_upload_path,
    build_copilot_tools,
    list_skill_topics,
    read_skill_content,
)
from runtime_service.services.eval_experts_common import (
    eval_internal_post,
    safe_calculate,
)

__all__ = [
    "DEFAULTS",
    "SYSTEM_PROMPT",
    "_normalize_upload_path",
    "eval_internal_post",
    "get_agent",
    "list_skill_topics",
    "make_tools",
    "read_skill_content",
    "safe_calculate",
    "validate_case_draft",
]


_ADAPTIVE_DEEP_KEYWORDS = (
    "生成",
    "出题",
    "创建",
    "写入",
    "修改",
    "修复",
    "设计",
    "多轮",
    "博弈",
    "断言",
    "归因",
)


class _AdaptiveReasoningMiddleware(AgentMiddleware):
    """Switch between fast (flash) and deep thinking (pro) per turn based on execution_mode."""

    def __init__(self, execution_mode: str, flash_mode, pro_mode) -> None:
        self._mode = execution_mode
        self._flash_mode = flash_mode
        self._pro_mode = pro_mode

    def _pick_mode(self, messages: list[Any]):
        if self._mode == "pro":
            return self._pro_mode
        if self._mode == "flash":
            return self._flash_mode
        # standard / adaptive: 拿到工具上下文或用户明确要设计/出题/修复时开启深度思考，其余轻量轮次关闭思考
        last_human_idx = -1
        last_human_text = ""
        for idx, msg in enumerate(messages or []):
            if isinstance(msg, HumanMessage) or getattr(msg, "type", None) == "human":
                last_human_idx = idx
                content = getattr(msg, "content", "")
                last_human_text = content if isinstance(content, str) else str(content)
        has_tool_in_turn = any(
            isinstance(m, ToolMessage) or getattr(m, "type", None) == "tool"
            for m in (messages or [])[last_human_idx + 1 :]
        )
        if has_tool_in_turn or any(
            kw in last_human_text for kw in _ADAPTIVE_DEEP_KEYWORDS
        ):
            return self._pro_mode
        return self._flash_mode

    def wrap_model_call(self, request, handler):
        target = self._pick_mode(list(getattr(request, "messages", []) or []))
        model, _ = apply_reasoning(request.model, target)
        return handler(request.override(model=model))

    async def awrap_model_call(self, request, handler):
        target = self._pick_mode(list(getattr(request, "messages", []) or []))
        model, _ = apply_reasoning(request.model, target)
        return await handler(request.override(model=model))


def make_tools(facts: Any, config: RunnableConfig | None = None):
    """Compatibility wrapper forwarding agent-level `eval_internal_post` for monkeypatch tests."""

    return build_copilot_tools(
        facts,
        config,
        poster=lambda purpose, path, payload: eval_internal_post(
            purpose, path, payload
        ),
    )


_READ_ONLY_TOOLS = (
    "read_file",
    "list_authoring_skills",
    "read_authoring_skill",
    "list_uploaded_materials",
    "read_material_file",
    "calculate",
    "list_project_suites",
    "fetch_suite_context",
    "list_target_capabilities",
    "list_trial_targets",
    "read_session_snapshot",
    "fetch_recent_failures",
    "validate_case",
    "get_run_progress_and_evidence",
)

DEFAULTS = AgentDefaults(
    model_id="deepseek:DeepSeek-V4-Flash",
    system_prompt=SYSTEM_PROMPT,
    prompt_version="eval-copilot-v3",
    optional_tool_names=TOOL_NAMES,
)


async def get_agent(config: RunnableConfig) -> Pregel:
    """Assemble the eval_copilot graph (or schema introspection stub when unauthenticated)."""

    graph_id = "eval_copilot"
    with StartupDiagnostics(graph_id) as startup:
        configurable = config.get("configurable") or {}
        if isinstance(configurable, Mapping):
            reject_untrusted_configurable(configurable)
        if (
            not isinstance(configurable, Mapping)
            or "langgraph_auth_user" not in configurable
        ):
            probe_model = ChatOpenAI(
                model="schema-only", api_key="schema-only", max_retries=0
            )
            return create_agent(
                model=probe_model,
                tools=[],
                middleware=[
                    CopilotWorkingMemoryMiddleware(),
                    build_in_memory_summarization(
                        probe_model, summary_prompt=COPILOT_SUMMARY_PROMPT
                    ),
                ],
                system_prompt=DEFAULTS.system_prompt,
                state_schema=EvalCopilotState,
                context_schema=RuntimeContext,
                name=graph_id,
            )

        facts = verified_delegation_from_user(configurable.get("langgraph_auth_user"))
        startup.authorize(config, facts)
        context = parse_runtime_context(config.get("context"))
        if context.offload_conversation or context.plan_mode:
            raise RuntimeAuthError("runtime.context.offload_not_supported")
        if config.get(
            "context"
        ) is not None and facts.context_hash != runtime_context_hash(context):
            raise RuntimeAuthError("runtime.auth.context_hash_mismatch", "context_hash")
        resolved = resolve_runtime_config(
            principal=facts.principal,
            context=context,
            policy=facts.policy,
            defaults=DEFAULTS,
        )
        bundle = await fetch_model_bundle(
            configurable.get("runtime_model_ref"),
            model_id=resolved.model_id,
            project_id=facts.principal.project_id,
            allowed_model_ids=facts.policy.allowed_model_ids,
        )
        if not bundle.primary:
            raise RuntimeAuthError("eval_expert.managed_model_required")

        pro_mode = resolve_mode("pro")
        flash_mode = resolve_mode("flash")
        exec_mode = context.execution_mode or "standard"

        def model_builder(candidate):
            built = build_model(candidate, connection=bundle.primary, max_retries=0)
            target = pro_mode if exec_mode == "pro" else flash_mode
            return apply_reasoning(built, target)[0]

        model = model_builder(resolved)
        summary_model = apply_reasoning(
            build_model(resolved, connection=bundle.primary, max_retries=0),
            flash_mode,
        )[0]
        fallback_model = build_fallback_model(resolved, bundle)
        if fallback_model is not None:
            fallback_model = apply_reasoning(
                fallback_model, pro_mode if exec_mode == "pro" else flash_mode
            )[0]

        pii = pii_config_for_facts(facts, configurable.get("thread_id"))
        budget = read_run_budget(config, required=facts.scope.operation == "run-create")
        startup.metadata["model_id"] = resolved.model_id
        middleware = [
            *build_in_memory_context_head_middlewares(
                summary_model=summary_model,
                summary_prompt=COPILOT_SUMMARY_PROMPT,
                pii_config=pii,
                principal=facts.principal,
                policy=facts.policy,
                defaults=DEFAULTS,
                base_model=model,
                model_builder=model_builder,
            ),
            CopilotWorkingMemoryMiddleware(),
            _AdaptiveReasoningMiddleware(exec_mode, flash_mode, pro_mode),
            ExecutionBudgetMiddleware(
                run_limit=32, exit_behavior="end", graph_key=graph_id
            ),
            SoftToolCallBudgetMiddleware(
                run_limit=48, warning_calls=6, graph_key=graph_id
            ),
            TimeoutWrapupMiddleware(budget, graph_key=graph_id),
            *build_model_resilience_middlewares(
                policy=bundle.policy,
                fallback_model=fallback_model,
                primary_model_id=resolved.model_id,
                retry_metadata=startup.metadata,
                delegated=bundle.policy.enabled,
                context_recovery=True,
            ),
            *build_in_memory_context_tail_middlewares(
                model=model,
                pii_config=pii,
            ),
            *build_loop_detection_middlewares(
                TOOL_NAMES,
                observed_tools=_READ_ONLY_TOOLS,
                graph_key=graph_id,
                metadata=startup.metadata,
            ),
            _build_hitl_middleware(),
            ToolTimeoutMiddleware(),
            ReadOnlyToolCacheMiddleware(
                allowed_tools=(
                    "read_file",
                    "list_authoring_skills",
                    "read_authoring_skill",
                    "list_uploaded_materials",
                    "read_material_file",
                    "list_target_capabilities",
                    "read_session_snapshot",
                    "fetch_suite_context",
                    "calculate",
                ),
                tenant_id=facts.principal.tenant_id,
                project_id=facts.principal.project_id,
                graph_key=graph_id,
            ),
            StateSizeAlertMiddleware(graph_key=graph_id),
        ]
        agent = create_agent(
            model=model,
            tools=list(make_tools(facts, config)),
            system_prompt=DEFAULTS.system_prompt,
            middleware=middleware,
            state_schema=EvalCopilotState,
            context_schema=RuntimeContext,
            name=graph_id,
        )
        bound = dict(config)
        bound["configurable"] = {
            key: value for key, value in configurable.items() if key != RUN_BUDGET_KEY
        }
        return with_langfuse_tracing(
            agent,
            bound,
            graph_id=graph_id,
            startup=startup,
            trusted_metadata={
                "user_id": facts.principal.user_id,
                "tenant_id": facts.principal.tenant_id,
                "project_id": facts.principal.project_id,
                "model_id": resolved.model_id,
                "config_hash": resolved.config_hash,
                "prompt_version": resolved.prompt_version,
                "prompt_hash": resolved.prompt_hash,
                "policy_version": resolved.policy_version,
                "request_id": facts.request_id,
                "platform_trace_id": facts.platform_trace_id,
            },
        )

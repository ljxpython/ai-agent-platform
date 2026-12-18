"""Composition root for eval_diagnosis: identity/context validation, resilience, working memory, and deep reasoning."""

from __future__ import annotations

from collections.abc import Mapping

from deepagents.backends.state import StateBackend
from deepagents.middleware.subagents import SubAgentMiddleware
from langchain.agents import create_agent
from langchain.agents.middleware.tool_call_limit import ToolCallLimitMiddleware
from langchain_core.runnables import RunnableConfig
from langchain_openai import ChatOpenAI
from langgraph.pregel import Pregel

from runtime_service.errors import RuntimeAuthError
from runtime_service.middlewares import (
    DelegationConcurrencyMiddleware,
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
from runtime_service.services.eval_diagnosis.capabilities import TOOL_NAMES
from runtime_service.services.eval_diagnosis.prompts import (
    DIAGNOSIS_SUMMARY_PROMPT,
    SYSTEM_PROMPT,
)
from runtime_service.services.eval_diagnosis.subagents import (
    build_case_auditor_subagent,
)
from runtime_service.services.eval_diagnosis.tools import make_tools
from runtime_service.services.eval_diagnosis.working_memory import (
    DiagnosisWorkingMemoryMiddleware,
    EvalDiagnosisState,
)

GRAPH_ID = "eval_diagnosis"

_READ_ONLY_TOOLS = (
    "list_diagnosis_skills",
    "read_diagnosis_skill",
    "read_case_diagnosis_packet",
    "read_evidence",
    "analyze_run_failures",
    "summarize_group_runs",
    "fetch_cleaned_agent_trace",
    "fetch_agent_runtime_logs",
    "inspect_case_definition_and_capabilities",
    "compare_eval_runs",
    "list_suite_run_history",
    "calculate",
)

DEFAULTS = AgentDefaults(
    model_id="deepseek:DeepSeek-V4-Flash",
    system_prompt=SYSTEM_PROMPT,
    prompt_version="eval-diagnosis-v3",
    optional_tool_names=TOOL_NAMES,
)


async def get_agent(config: RunnableConfig) -> Pregel:
    """Build the eval_diagnosis graph; schema-only probe shares EvalDiagnosisState."""
    with StartupDiagnostics(GRAPH_ID) as startup:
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
                    DiagnosisWorkingMemoryMiddleware(),
                    build_in_memory_summarization(
                        probe_model, summary_prompt=DIAGNOSIS_SUMMARY_PROMPT
                    ),
                ],
                system_prompt=DEFAULTS.system_prompt,
                state_schema=EvalDiagnosisState,
                context_schema=RuntimeContext,
                name=GRAPH_ID,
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

        flash_mode = resolve_mode("flash")

        def model_builder(candidate):
            built = build_model(candidate, connection=bundle.primary, max_retries=0)
            return apply_reasoning(built, flash_mode)[0]

        model = model_builder(resolved)
        summary_model = apply_reasoning(
            build_model(resolved, connection=bundle.primary, max_retries=0),
            flash_mode,
        )[0]
        fallback_model = build_fallback_model(resolved, bundle)
        if fallback_model is not None:
            fallback_model = apply_reasoning(fallback_model, flash_mode)[0]

        pii = pii_config_for_facts(facts, configurable.get("thread_id"))
        budget = read_run_budget(config, required=facts.scope.operation == "run-create")
        startup.metadata["model_id"] = resolved.model_id
        case_auditor_spec = build_case_auditor_subagent(
            model=summary_model,
            facts=facts,
            startup_metadata=startup.metadata,
            attempt_timeout_seconds=(
                bundle.policy.attempt_timeout_seconds if bundle.policy.enabled else None
            ),
            pii=pii if pii.enabled else None,
        )
        middleware = [
            *build_in_memory_context_head_middlewares(
                summary_model=summary_model,
                summary_prompt=DIAGNOSIS_SUMMARY_PROMPT,
                pii_config=pii,
                principal=facts.principal,
                policy=facts.policy,
                defaults=DEFAULTS,
                base_model=model,
                model_builder=model_builder,
            ),
            DiagnosisWorkingMemoryMiddleware(),
            ExecutionBudgetMiddleware(
                run_limit=14, warning_calls=3, exit_behavior="end", graph_key=GRAPH_ID
            ),
            SoftToolCallBudgetMiddleware(
                run_limit=32, warning_calls=5, graph_key=GRAPH_ID
            ),
            ToolCallLimitMiddleware(
                tool_name="task", run_limit=8, exit_behavior="continue"
            ),
            DelegationConcurrencyMiddleware(max_concurrent=3),
            SubAgentMiddleware(
                backend=StateBackend(),
                subagents=[case_auditor_spec],
                system_prompt=None,
            ),
            TimeoutWrapupMiddleware(budget, graph_key=GRAPH_ID),
            *build_model_resilience_middlewares(
                policy=bundle.policy,
                fallback_model=fallback_model,
                primary_model_id=resolved.model_id,
                retry_metadata=startup.metadata,
                delegated=bundle.policy.enabled,
                context_recovery=True,
            ),
            ToolTimeoutMiddleware(),
            *build_loop_detection_middlewares(
                TOOL_NAMES,
                observed_tools=_READ_ONLY_TOOLS,
                graph_key=GRAPH_ID,
                metadata=startup.metadata,
            ),
            ReadOnlyToolCacheMiddleware(
                allowed_tools=_READ_ONLY_TOOLS,
                tenant_id=facts.principal.tenant_id,
                project_id=facts.principal.project_id,
                graph_key=GRAPH_ID,
            ),
            *build_in_memory_context_tail_middlewares(
                model=model,
                pii_config=pii,
            ),
            StateSizeAlertMiddleware(graph_key=GRAPH_ID),
        ]

        agent = create_agent(
            model=model,
            tools=make_tools(facts),
            system_prompt=DEFAULTS.system_prompt,
            middleware=middleware,
            state_schema=EvalDiagnosisState,
            context_schema=RuntimeContext,
            name=GRAPH_ID,
        )
        bound = dict(config)
        bound["configurable"] = {
            key: value for key, value in configurable.items() if key != RUN_BUDGET_KEY
        }
        return with_langfuse_tracing(
            agent,
            bound,
            graph_id=GRAPH_ID,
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

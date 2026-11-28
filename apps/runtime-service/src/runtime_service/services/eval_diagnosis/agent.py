"""Composition root for eval_diagnosis: identity/context validation, model resolution, middleware, and graph tracing."""

from __future__ import annotations

from collections.abc import Mapping

from deepagents.graph import DeepAgentState
from langchain.agents import create_agent
from langchain.agents.middleware import ToolCallLimitMiddleware
from langchain_core.runnables import RunnableConfig
from langchain_openai import ChatOpenAI
from langgraph.pregel import Pregel

from runtime_service.errors import RuntimeAuthError
from runtime_service.middlewares import (
    ExecutionBudgetMiddleware,
    MessageQueueMiddleware,
    ModelCallTimeoutMiddleware,
    ModelErrorMiddleware,
    ModelResilienceMiddleware,
    PiiRedactionMiddleware,
    RuntimeConfigMiddleware,
    TimeoutWrapupMiddleware,
    TokenBudgetMiddleware,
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
    resolve_runtime_config,
    runtime_context_hash,
    verified_delegation_from_user,
)
from runtime_service.runtime.pii import pii_config_for_facts
from runtime_service.runtime.run_budget import RUN_BUDGET_KEY, read_run_budget
from runtime_service.services.eval_diagnosis.capabilities import TOOL_NAMES
from runtime_service.services.eval_diagnosis.prompts import SYSTEM_PROMPT
from runtime_service.services.eval_diagnosis.tools import make_tools

GRAPH_ID = "eval_diagnosis"

DEFAULTS = AgentDefaults(
    model_id="deepseek:DeepSeek-V4-Flash",
    system_prompt=SYSTEM_PROMPT,
    prompt_version="eval-diagnosis-v2",
    optional_tool_names=TOOL_NAMES,
)


async def get_agent(config: RunnableConfig) -> Pregel:
    """Build the eval_diagnosis graph; schema-only probe returns a side-effect-free stub."""
    with StartupDiagnostics(GRAPH_ID) as startup:
        configurable = config.get("configurable") or {}
        if (
            not isinstance(configurable, Mapping)
            or "langgraph_auth_user" not in configurable
        ):
            return create_agent(
                model=ChatOpenAI(
                    model="schema-only", api_key="schema-only", max_retries=0
                ),
                tools=[],
                system_prompt=DEFAULTS.system_prompt,
                context_schema=RuntimeContext,
                name=GRAPH_ID,
            )

        facts = verified_delegation_from_user(configurable.get("langgraph_auth_user"))
        startup.authorize(config, facts)
        context = parse_runtime_context(config.get("context"))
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

        def model_builder(candidate):
            return build_model(candidate, connection=bundle.primary, max_retries=0)

        model = model_builder(resolved)
        pii = pii_config_for_facts(facts, configurable.get("thread_id"))
        budget = read_run_budget(config, required=facts.scope.operation == "run-create")
        startup.metadata["model_id"] = resolved.model_id
        middleware = [
            RuntimeConfigMiddleware(
                principal=facts.principal,
                policy=facts.policy,
                defaults=DEFAULTS,
                base_model=model,
                model_builder=model_builder,
            ),
            TokenBudgetMiddleware(exit_behavior="end"),
            ExecutionBudgetMiddleware(
                run_limit=32, exit_behavior="end", graph_key=GRAPH_ID
            ),
            ToolCallLimitMiddleware(run_limit=48, exit_behavior="end"),
            *(
                [
                    ModelResilienceMiddleware(
                        bundle.policy,
                        build_fallback_model(resolved, bundle),
                        primary_model_id=resolved.model_id,
                    )
                ]
                if bundle.policy.enabled
                else []
            ),
            TimeoutWrapupMiddleware(budget, graph_key=GRAPH_ID),
            ModelErrorMiddleware(startup.metadata),
            ModelCallTimeoutMiddleware(
                bundle.policy.attempt_timeout_seconds if bundle.policy.enabled else None
            ),
            MessageQueueMiddleware(),
            *([PiiRedactionMiddleware(pii)] if pii.enabled else []),
        ]

        agent = create_agent(
            model=model,
            tools=make_tools(facts),
            system_prompt=DEFAULTS.system_prompt,
            middleware=middleware,
            state_schema=DeepAgentState,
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
                "request_id": facts.request_id,
                "platform_trace_id": facts.platform_trace_id,
            },
        )

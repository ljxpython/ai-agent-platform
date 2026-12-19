"""Composition root for enterprise_office_assistant."""

from __future__ import annotations

from collections.abc import Mapping

from langchain.agents import create_agent
from langchain_core.runnables import RunnableConfig
from langgraph.pregel import Pregel

from runtime_service.errors import RuntimeAuthError
from runtime_service.middlewares import (
    DEFAULT_STATE_SIZE_WARN_BYTES,
    ExecutionBudgetMiddleware,
    InMemoryToolCacheStore,
    ReadOnlyToolCacheMiddleware,
    SoftToolCallBudgetMiddleware,
    StateSizeAlertMiddleware,
    TimeoutWrapupMiddleware,
    ToolTimeoutMiddleware,
    build_in_memory_context_head_middlewares,
    build_in_memory_context_tail_middlewares,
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
from runtime_service.runtime.mcp_config import configured_mcp_names
from runtime_service.runtime.modes import apply_reasoning, resolve_mode
from runtime_service.runtime.pii import pii_config_for_facts
from runtime_service.runtime.run_budget import RUN_BUDGET_KEY, read_run_budget
from runtime_service.services.enterprise_office.capabilities import (
    LOCAL_TOOL_NAMES,
    OFFICE_READ_TOOLS,
)
from runtime_service.services.enterprise_office.domain_registry import DomainRegistry
from runtime_service.services.enterprise_office.domains import (
    build_office_domain_registry,
)
from runtime_service.services.enterprise_office.prompts import (
    OFFICE_SUMMARY_PROMPT,
    SYSTEM_PROMPT,
)
from runtime_service.services.enterprise_office.router import (
    SemanticRouter,
    build_l0_routes,
    build_openai_embedder_from_env,
)
from runtime_service.services.enterprise_office.workflow import (
    DEP_CONFIG_KEY,
    build_office_graph,
)
from runtime_service.services.enterprise_office.working_memory import (
    OfficeAgentState,
    OfficeWorkingMemoryMiddleware,
)
from runtime_service.tools.knowledge import (
    KNOWLEDGE_GRAPH_TOOL,
    KNOWLEDGE_LIST_DOCS_TOOL,
    KNOWLEDGE_STATS_TOOL,
    KNOWLEDGE_TOOL,
)
from runtime_service.tools.mcp import load_mcp_tools

GRAPH_ID = "enterprise_office_assistant"
REQUIRED_MCP_SERVERS = ("knowledge",)
READ_ONLY_KNOWLEDGE_TOOLS = (
    KNOWLEDGE_TOOL,
    KNOWLEDGE_GRAPH_TOOL,
    KNOWLEDGE_LIST_DOCS_TOOL,
    KNOWLEDGE_STATS_TOOL,
)

DEFAULTS = AgentDefaults(
    model_id="deepseek:DeepSeek-V4-Flash",
    system_prompt=SYSTEM_PROMPT,
    prompt_version="enterprise-office-v1",
    optional_tool_names=(*LOCAL_TOOL_NAMES, *READ_ONLY_KNOWLEDGE_TOOLS),
)


async def get_agent(config: RunnableConfig) -> Pregel:
    """Build enterprise_office_assistant; schema-only probe performs no external I/O."""
    with StartupDiagnostics(GRAPH_ID) as startup:
        configurable = config.get("configurable") or {}
        if not isinstance(configurable, Mapping):
            raise RuntimeAuthError("runtime.auth.missing_principal")
        reject_untrusted_configurable(configurable)
        if "langgraph_auth_user" not in configurable:
            return build_office_graph(probe_only=True)

        facts = verified_delegation_from_user(configurable.get("langgraph_auth_user"))
        startup.authorize(config, facts)
        context = parse_runtime_context(config.get("context"))
        if context.offload_conversation or context.plan_mode:
            raise RuntimeAuthError("runtime.context.offload_not_supported")
        if config.get("context") is not None and (
            facts.context_hash != runtime_context_hash(context)
        ):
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
            raise RuntimeAuthError("enterprise_office.managed_model_required")

        pro_mode = resolve_mode("pro")
        flash_mode = resolve_mode("flash")

        def model_builder(candidate):
            built = build_model(candidate, connection=bundle.primary, max_retries=0)
            return apply_reasoning(built, pro_mode)[0]

        primary_model = model_builder(resolved)
        flash_model = apply_reasoning(
            build_model(resolved, connection=bundle.primary, max_retries=0),
            flash_mode,
        )[0]
        summary_model = flash_model
        fallback_model = build_fallback_model(resolved, bundle)
        if fallback_model is not None:
            fallback_model = apply_reasoning(fallback_model, pro_mode)[0]

        is_run_create = facts.scope.operation == "run-create"
        requested_mcp = tuple(
            n
            for n in configured_mcp_names()
            if n in READ_ONLY_KNOWLEDGE_TOOLS
            and n not in facts.policy.denied_tool_names
        )

        async def _lazy_load_mcp():
            if not (is_run_create and requested_mcp):
                return []
            return await load_mcp_tools(
                config,
                facts.principal,
                requested_mcp,
                LOCAL_TOOL_NAMES,
                target_servers=REQUIRED_MCP_SERVERS,
                metadata_cache_ttl=120.0,
            )

        registry: DomainRegistry = build_office_domain_registry(
            mcp_loader=_lazy_load_mcp if (is_run_create and requested_mcp) else None,
            denied_tool_names=facts.policy.denied_tool_names,
        )

        if is_run_create:
            embed_fn, embed_cache_key = build_openai_embedder_from_env()
        else:
            embed_fn, embed_cache_key = None, None
        semantic_router = SemanticRouter(
            build_l0_routes(registry),
            embed_fn=embed_fn,
            cache_key=embed_cache_key,
        )

        pii = pii_config_for_facts(facts, configurable.get("thread_id"))
        budget = read_run_budget(config, required=facts.scope.operation == "run-create")
        startup.metadata["model_id"] = resolved.model_id

        cache_store = InMemoryToolCacheStore()
        cacheable_tools = (*OFFICE_READ_TOOLS, *READ_ONLY_KNOWLEDGE_TOOLS)
        observed_tools = cacheable_tools
        middleware = [
            *build_in_memory_context_head_middlewares(
                summary_model=summary_model,
                summary_prompt=OFFICE_SUMMARY_PROMPT,
                pii_config=pii,
                principal=facts.principal,
                policy=facts.policy,
                defaults=DEFAULTS,
                base_model=primary_model,
                model_builder=model_builder,
            ),
            OfficeWorkingMemoryMiddleware(),
            ExecutionBudgetMiddleware(
                run_limit=24, exit_behavior="end", graph_key=GRAPH_ID
            ),
            SoftToolCallBudgetMiddleware(
                run_limit=32, warning_calls=6, graph_key=GRAPH_ID
            ),
            TimeoutWrapupMiddleware(budget, graph_key=GRAPH_ID),
            *build_loop_detection_middlewares(
                list(requested_mcp) if is_run_create else [],
                observed_tools=observed_tools,
                scope="primary",
                graph_key=GRAPH_ID,
                metadata=startup.metadata,
            ),
            ReadOnlyToolCacheMiddleware(
                allowed_tools=cacheable_tools,
                store=cache_store,
                graph_key=GRAPH_ID,
            ),
            ToolTimeoutMiddleware(),
            *build_model_resilience_middlewares(
                policy=bundle.policy,
                fallback_model=fallback_model,
                primary_model_id=resolved.model_id,
                retry_metadata=startup.metadata,
                delegated=bundle.policy.enabled,
                context_recovery=True,
                scope="primary",
            ),
            *build_in_memory_context_tail_middlewares(
                model=primary_model,
                pii_config=pii,
            ),
            StateSizeAlertMiddleware(
                warn_bytes=DEFAULT_STATE_SIZE_WARN_BYTES, graph_key=GRAPH_ID
            ),
        ]

        synthesize_agent = create_agent(
            model=primary_model,
            tools=[],
            middleware=middleware,
            system_prompt=SYSTEM_PROMPT,
            state_schema=OfficeAgentState,
            context_schema=RuntimeContext,
            name=f"{GRAPH_ID}_synthesizer",
        )

        thread_id = str(configurable.get("thread_id") or "")
        metadata = config.get("metadata") or {}
        run_id = (
            str(metadata.get("run_id") or "") if isinstance(metadata, Mapping) else ""
        )
        compiled = build_office_graph(
            registry=registry,
            semantic_router=semantic_router,
            flash_model=flash_model,
            pro_model=primary_model,
            synthesize_agent=synthesize_agent,
            cache_store=cache_store,
            tool_context={
                "tenant_id": facts.principal.tenant_id,
                "project_id": facts.principal.project_id,
                "user_id": facts.principal.user_id,
                "thread_id": thread_id,
                "run_id": run_id,
            },
            access_policy=context.access_policy,
            probe_only=False,
        )

        bound = dict(config)
        bound["configurable"] = {
            key: value
            for key, value in configurable.items()
            if key not in {RUN_BUDGET_KEY, DEP_CONFIG_KEY}
        }
        return with_langfuse_tracing(
            compiled,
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

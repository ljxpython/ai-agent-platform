"""Composition root for enterprise_workflow_hybrid (zero-trust probe + dual-model assembly)."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.pregel import Pregel

from runtime_service.errors import RuntimeAuthError
from runtime_service.middlewares.circuit_breaker import (
    circuit_breaker_enabled,
    default_model_circuit_breaker,
)
from runtime_service.middlewares.tool_cache import InMemoryToolCacheStore
from runtime_service.observability import with_langfuse_tracing
from runtime_service.observability.startup import StartupDiagnostics
from runtime_service.runtime import (
    AgentDefaults,
    ResilientModelCaller,
    build_fallback_model,
    build_model,
    fetch_model_bundle,
    parse_runtime_context,
    probe_copy,
    reject_untrusted_configurable,
    resolve_runtime_config,
    runtime_context_hash,
    verified_delegation_from_user,
)
from runtime_service.runtime.modes import apply_reasoning, resolve_mode
from runtime_service.runtime.pii import pii_config_for_facts
from runtime_service.runtime.run_budget import RUN_BUDGET_KEY, read_run_budget
from runtime_service.services.enterprise_workflow_hybrid.capabilities import (
    LOCAL_TOOL_NAMES,
)
from runtime_service.services.enterprise_workflow_hybrid.domain_registry import (
    HybridDomainRegistry,
)
from runtime_service.services.enterprise_workflow_hybrid.prompts import SYSTEM_PROMPT
from runtime_service.services.enterprise_workflow_hybrid.subagent_runner import (
    HYBRID_DEP_CONFIG_KEY,
)
from runtime_service.services.enterprise_workflow_hybrid.workflow import (
    GRAPH_ID,
    HYBRID_DEPS_STORE,
    STATIC_HYBRID_GRAPH,
    HybridRunDeps,
)

logger = logging.getLogger(__name__)

DEFAULTS = AgentDefaults(
    model_id="deepseek:DeepSeek-V4-Flash",
    system_prompt=SYSTEM_PROMPT,
    prompt_version="hybrid-v1",
)


def _make_lazy_knowledge_invoker(config: RunnableConfig, principal: Any):
    """Build an on-demand LightRAG MCP invoker; never runs discovery during get_agent()."""

    async def _invoke(tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
        from runtime_service.tools.mcp import load_mcp_tools

        tools = await load_mcp_tools(
            config,
            principal,
            [tool_name],
            LOCAL_TOOL_NAMES,
            target_servers=("knowledge",),
            metadata_cache_ttl=120.0,
        )
        matched = next((tool for tool in tools if tool.name == tool_name), None)
        if matched is None:
            return {
                "status": "unbound",
                "tool_name": tool_name,
                "message": "当前线程未绑定远程 LightRAG 知识库 MCP 工具。",
                "sources": [],
            }
        try:
            raw = await matched.ainvoke(args)
            return (
                raw
                if isinstance(raw, Mapping)
                else {"status": "ok", "answer": str(raw), "sources": []}
            )
        except Exception as exc:
            return {
                "status": "error",
                "tool_name": tool_name,
                "error_detail": str(exc)[:280],
                "sources": [],
            }

    return _invoke


def _default_registry_and_backend(
    thread_id: str, knowledge_invoker: Any = None
) -> tuple[HybridDomainRegistry, Any]:
    """Lazily load vertical domains and default backend."""
    from runtime_service.services.enterprise_workflow_hybrid.backends import (
        SqliteMockBackend,
    )
    from runtime_service.services.enterprise_workflow_hybrid.domains import (
        build_hybrid_registry,
    )

    return build_hybrid_registry(), SqliteMockBackend(
        thread_id=thread_id, knowledge_invoker=knowledge_invoker
    )


async def get_agent(
    config: RunnableConfig,
    *,
    registry: HybridDomainRegistry | None = None,
    backend: Any = None,
) -> Pregel:
    """Build or bind enterprise_workflow_hybrid; schema-only probe performs zero external I/O."""
    configurable = config.get("configurable") or {}
    if (
        not isinstance(configurable, Mapping)
        or "langgraph_auth_user" not in configurable
    ):
        # Expose full static topology/channels via probe_copy so /threads/{id}/state can project interrupts.
        return probe_copy(STATIC_HYBRID_GRAPH)

    reject_untrusted_configurable(configurable)
    with StartupDiagnostics(GRAPH_ID) as startup:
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
            raise RuntimeAuthError("runtime.model.connection_required")

        flash_mode = resolve_mode("flash")
        delivery_mode = resolve_mode(
            getattr(context, "execution_mode", None) or "flash"
        )

        flash_base = apply_reasoning(
            build_model(resolved, connection=bundle.primary, max_retries=0), flash_mode
        )[0]
        raw_fallback = build_fallback_model(resolved, bundle)
        flash_fallback_base = (
            apply_reasoning(raw_fallback, flash_mode)[0]
            if raw_fallback is not None
            else None
        )
        pro_base = apply_reasoning(
            build_model(resolved, connection=bundle.primary, max_retries=0),
            delivery_mode,
        )[0]
        pro_fallback = (
            apply_reasoning(raw_fallback, delivery_mode)[0]
            if raw_fallback is not None
            else None
        )

        pii = pii_config_for_facts(facts, configurable.get("thread_id"))
        budget = read_run_budget(config, required=facts.scope.operation == "run-create")
        breaker = default_model_circuit_breaker() if circuit_breaker_enabled() else None
        metadata = dict(config.get("metadata") or {})
        retry_meta = {"graph_id": GRAPH_ID, "run_id": metadata.get("run_id")}

        flash_caller = ResilientModelCaller(
            primary_model=flash_base,
            fallback_model=flash_fallback_base,
            policy=bundle.policy,
            primary_model_id=resolved.model_id,
            pii_config=pii,
            run_budget=budget,
            circuit_breaker=breaker,
        )
        pro_caller = ResilientModelCaller(
            primary_model=pro_base,
            fallback_model=pro_fallback,
            policy=bundle.policy,
            primary_model_id=resolved.model_id,
            pii_config=pii,
            run_budget=budget,
            circuit_breaker=breaker,
        )

        thread_id = str(configurable.get("thread_id") or "default-thread")
        knowledge_invoker = (
            _make_lazy_knowledge_invoker(config, facts.principal)
            if facts.scope.operation == "run-create"
            else None
        )
        resolved_registry, resolved_backend = _default_registry_and_backend(
            thread_id, knowledge_invoker=knowledge_invoker
        )
        if registry is not None:
            resolved_registry = registry
        if backend is not None:
            resolved_backend = backend

        deps = HybridRunDeps(
            thread_id=thread_id,
            principal=facts.principal,
            registry=resolved_registry,
            backend=resolved_backend,
            flash_caller=flash_caller,
            pro_caller=pro_caller,
            flash_base_model=flash_base,
            flash_fallback_base=flash_fallback_base,
            flash_model_id=resolved.model_id,
            bundle_policy=bundle.policy,
            circuit_breaker=breaker,
            pii_config=pii,
            run_budget=budget,
            cache_store=InMemoryToolCacheStore(),
            retry_metadata=retry_meta,
        )
        startup.metadata["model_id"] = resolved.model_id
        compiled = HYBRID_DEPS_STORE.bind(STATIC_HYBRID_GRAPH, deps)
        bound = dict(config)
        bound["configurable"] = {
            key: value
            for key, value in configurable.items()
            if key not in {RUN_BUDGET_KEY, HYBRID_DEP_CONFIG_KEY}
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

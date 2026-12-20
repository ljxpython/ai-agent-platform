"""Static 9-node hybrid StateGraph compiled once at import time with StaticRunDepsStore."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from runtime_service.middlewares.tool_cache import InMemoryToolCacheStore
from runtime_service.runtime import (
    ModelCircuitBreaker,
    ModelResiliencePolicy,
    ResilientModelCaller,
    RuntimeContext,
    RuntimePrincipal,
    StaticRunDepsStore,
)
from runtime_service.runtime.pii import PiiRedactionConfig
from runtime_service.runtime.run_budget import RunBudget
from runtime_service.services.enterprise_workflow_hybrid.domain_registry import (
    HybridDomainRegistry,
)
from runtime_service.services.enterprise_workflow_hybrid.nodes import make_nodes
from runtime_service.services.enterprise_workflow_hybrid.schemas import (
    EnterpriseHybridState,
)
from runtime_service.services.enterprise_workflow_hybrid.subagent_runner import (
    HYBRID_DEP_CONFIG_KEY,
)

GRAPH_ID = "enterprise_workflow_hybrid"


@dataclass(slots=True)
class HybridRunDeps:
    """Per-run execution dependencies bound externally via StaticRunDepsStore."""

    thread_id: str
    principal: RuntimePrincipal
    registry: HybridDomainRegistry
    backend: Any
    flash_caller: ResilientModelCaller
    pro_caller: ResilientModelCaller | None
    flash_base_model: Any
    flash_fallback_base: Any | None
    flash_model_id: str
    bundle_policy: ModelResiliencePolicy
    circuit_breaker: ModelCircuitBreaker | None = None
    pii_config: PiiRedactionConfig | None = None
    run_budget: RunBudget | None = None
    cache_store: InMemoryToolCacheStore = field(default_factory=InMemoryToolCacheStore)
    retry_metadata: dict[str, Any] = field(default_factory=dict)


HYBRID_DEPS_STORE: StaticRunDepsStore[HybridRunDeps] = StaticRunDepsStore(
    config_key=HYBRID_DEP_CONFIG_KEY
)


def _route_after_l0(state: EnterpriseHybridState) -> str:
    return "synthesize" if state.get("route_tier") == "L0" else "l1_classify"


def _route_after_l1(state: EnterpriseHybridState) -> str:
    return "synthesize" if state.get("route_tier") == "L1" else "l2_plan"


def _route_after_critic(state: EnterpriseHybridState) -> str:
    report = state.get("critic_report") or {}
    verdict = report.get("verdict")
    if verdict == "clarify":
        return "clarify"
    if verdict == "replan":
        return "l2_plan"
    if verdict == "kb_blocked":
        return "synthesize"
    return "hitl_gate" if (state.get("pending_writes") or []) else "synthesize"


def compile_static_hybrid_graph() -> CompiledStateGraph:
    """Compile the 9-node hybrid graph once without binding per-run dependencies."""
    graph = StateGraph(EnterpriseHybridState, context_schema=RuntimeContext)
    nodes = make_nodes(HYBRID_DEPS_STORE.resolve)
    for name, fn in nodes.items():
        graph.add_node(name, fn)

    graph.add_edge(START, "prepare")
    graph.add_edge("prepare", "l0_route")
    graph.add_conditional_edges(
        "l0_route",
        _route_after_l0,
        {"synthesize": "synthesize", "l1_classify": "l1_classify"},
    )
    graph.add_conditional_edges(
        "l1_classify",
        _route_after_l1,
        {"synthesize": "synthesize", "l2_plan": "l2_plan"},
    )
    graph.add_edge("l2_plan", "dag_execute")
    graph.add_edge("dag_execute", "critic_audit")
    graph.add_conditional_edges(
        "critic_audit",
        _route_after_critic,
        {
            "clarify": "clarify",
            "l2_plan": "l2_plan",
            "hitl_gate": "hitl_gate",
            "synthesize": "synthesize",
        },
    )
    graph.add_edge("clarify", "l2_plan")
    graph.add_edge("hitl_gate", "synthesize")
    graph.add_edge("synthesize", END)
    return graph.compile(name=GRAPH_ID)


STATIC_HYBRID_GRAPH: CompiledStateGraph = compile_static_hybrid_graph()

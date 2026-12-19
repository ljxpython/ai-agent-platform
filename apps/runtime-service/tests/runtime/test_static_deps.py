from __future__ import annotations

import pytest
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from typing_extensions import TypedDict

from runtime_service.errors import RuntimeAuthError
from runtime_service.runtime import static_deps
from runtime_service.runtime.static_deps import StaticRunDepsStore


class _DummyState(TypedDict):
    value: str


def test_static_run_deps_store_register_resolve_and_probe_only() -> None:
    store: StaticRunDepsStore[dict[str, str]] = StaticRunDepsStore(
        config_key="_test_dep_key", max_entries=8, ttl_seconds=60.0
    )
    with pytest.raises(RuntimeAuthError, match="runtime.graph.probe_only"):
        store.resolve(None)
    with pytest.raises(RuntimeAuthError, match="runtime.graph.probe_only"):
        store.resolve({"configurable": {"_test_dep_key": "missing"}})

    key = store.register({"tenant": "t1"})
    assert len(store) == 1
    assert store.resolve({"configurable": {"_test_dep_key": key}}) == {"tenant": "t1"}
    assert store.release({"configurable": {"_test_dep_key": key}}) is True
    assert store.release({"configurable": {"_test_dep_key": key}}) is False
    with pytest.raises(RuntimeAuthError, match="runtime.graph.probe_only"):
        store.resolve({"configurable": {"_test_dep_key": key}})


def test_static_run_deps_store_lru_eviction_and_ttl_expiry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = [100.0]
    monkeypatch.setattr(static_deps.time, "monotonic", lambda: now[0])

    store: StaticRunDepsStore[str] = StaticRunDepsStore(
        config_key="_k", max_entries=2, ttl_seconds=10.0
    )
    k1 = store.register("first")
    k2 = store.register("second")
    # Touch k1 so k2 becomes least-recently-used.
    assert store.resolve({"configurable": {"_k": k1}}) == "first"

    k3 = store.register("third")
    assert store.resolve({"configurable": {"_k": k1}}) == "first"
    assert store.resolve({"configurable": {"_k": k3}}) == "third"
    with pytest.raises(RuntimeAuthError, match="runtime.graph.probe_only"):
        store.resolve({"configurable": {"_k": k2}})

    now[0] = 115.0
    assert len(store) == 0
    with pytest.raises(RuntimeAuthError, match="runtime.graph.probe_only"):
        store.resolve({"configurable": {"_k": k1}})


def test_static_run_deps_store_bind_isolates_runs_on_single_compiled_graph() -> None:
    store: StaticRunDepsStore[str] = StaticRunDepsStore(config_key="_dep_key")

    def node(state: _DummyState, config: RunnableConfig) -> dict[str, str]:
        dep = store.resolve(config)
        return {"value": f"{state['value']}:{dep}"}

    builder = StateGraph(_DummyState)
    builder.add_node("node", node)
    builder.add_edge(START, "node")
    builder.add_edge("node", END)
    compiled = builder.compile(name="test_static")

    with pytest.raises(RuntimeAuthError, match="runtime.graph.probe_only"):
        compiled.invoke({"value": "hi"})

    g1 = store.bind(compiled, "tenant-a")
    g2 = store.bind(compiled, "tenant-b")
    assert g1.invoke({"value": "hi"})["value"] == "hi:tenant-a"
    assert g2.invoke({"value": "hi"})["value"] == "hi:tenant-b"

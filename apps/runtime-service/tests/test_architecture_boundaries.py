"""AST architecture boundary guards and transparent preset ordering tests."""

from __future__ import annotations

import ast
import asyncio
from pathlib import Path

from langchain_core.language_models.fake_chat_models import FakeListChatModel

from runtime_service.middlewares.presets import (
    build_in_memory_context_head_middlewares,
    build_in_memory_context_tail_middlewares,
    build_model_resilience_middlewares,
    build_summarization_middlewares,
)
from runtime_service.runtime import (
    AgentDefaults,
    ModelResiliencePolicy,
    RuntimePolicy,
    RuntimePrincipal,
)
from runtime_service.runtime.pii import PiiRedactionConfig

SRC_ROOT = Path(__file__).resolve().parents[1] / "src" / "runtime_service"

SHARED_LAYERS = (
    "runtime",
    "middlewares",
    "tools",
    "workspace",
    "sandbox_node",
    "observability",
    "auth",
    "background_tasks",
    "db",
    "gateway_budget",
    "messaging",
    "run_control",
    "run_completion",
    "utils",
)

# Aggregate tool registry intentionally collects declared tool tuples from service capabilities.
ALLOWED_SHARED_SERVICE_IMPORTS: dict[str, set[str]] = {
    "runtime/capabilities.py": {
        "runtime_service.services.dearflow_agent.capabilities",
        "runtime_service.services.eval_copilot.capabilities",
        "runtime_service.services.eval_diagnosis.capabilities",
        "runtime_service.services.platform_assistant.capabilities",
        "runtime_service.services.enterprise_office.capabilities",
        "runtime_service.services.enterprise_workflow_hybrid.capabilities",
    },
}


def _imported_modules(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    modules: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.append(node.module)
    return modules


def _service_owner(rel_parts: tuple[str, ...]) -> str | None:
    if len(rel_parts) < 3 or rel_parts[0] != "services":
        return None
    if rel_parts[1] == "demo" and len(rel_parts) >= 4:
        return f"demo.{rel_parts[2]}"
    if rel_parts[1].endswith(".py"):
        return rel_parts[1].removesuffix(".py")
    return rel_parts[1]


def test_shared_layers_do_not_import_services() -> None:
    violations: list[str] = []
    for layer in SHARED_LAYERS:
        layer_dir = SRC_ROOT / layer
        if not layer_dir.is_dir():
            continue
        for py_file in sorted(layer_dir.rglob("*.py")):
            rel = py_file.relative_to(SRC_ROOT).as_posix()
            allowed = ALLOWED_SHARED_SERVICE_IMPORTS.get(rel, set())
            for module in _imported_modules(py_file):
                if (
                    module == "runtime_service.services"
                    or module.startswith("runtime_service.services.")
                ) and module not in allowed:
                    violations.append(f"{rel} -> {module}")
    assert violations == []


def test_services_do_not_cross_import_other_services() -> None:
    services_dir = SRC_ROOT / "services"
    violations: list[str] = []
    for py_file in sorted(services_dir.rglob("*.py")):
        rel_parts = py_file.relative_to(SRC_ROOT).parts
        owner = _service_owner(rel_parts)
        if owner is None:
            continue
        for module in _imported_modules(py_file):
            if not module.startswith("runtime_service.services."):
                continue
            target_parts = (
                "services",
                *module.removeprefix("runtime_service.services.").split("."),
            )
            target = _service_owner(target_parts)
            if target is None or target == owner:
                continue
            if target == "eval_experts_common" and owner in {
                "eval_copilot",
                "eval_diagnosis",
            }:
                continue
            violations.append(
                f"{py_file.relative_to(SRC_ROOT).as_posix()} ({owner}) -> {module} ({target})"
            )
    assert violations == []


def test_middleware_presets_preserve_exact_class_order() -> None:
    fake_model = FakeListChatModel(responses=["ok"])
    principal = RuntimePrincipal("u", "t", "p", "developer", ())
    policy = RuntimePolicy("v1", ("deepseek:DeepSeek-V4-Flash",), (), "tools-v1")
    defaults = AgentDefaults(
        model_id="deepseek:DeepSeek-V4-Flash",
        system_prompt="sys",
        prompt_version="p1",
    )
    pii = PiiRedactionConfig(True, "secret-" * 4, scope=("t", "p", "thread"))

    head = build_in_memory_context_head_middlewares(
        summary_model=fake_model,
        summary_prompt="sum",
        pii_config=pii,
        principal=principal,
        policy=policy,
        defaults=defaults,
        base_model=fake_model,
        model_builder=lambda _: fake_model,
    )
    assert [type(m).__name__ for m in head] == [
        "TokenBudgetMiddleware",
        "InMemorySummarizationMiddleware",
        "RuntimeConfigMiddleware",
    ]

    resilience_enabled = build_model_resilience_middlewares(
        policy=ModelResiliencePolicy(
            enabled=True, fallback_model_id="11111111-1111-1111-1111-111111111111"
        ),
        fallback_model=fake_model,
        primary_model_id="deepseek:DeepSeek-V4-Flash",
        retry_metadata={"run_id": "r1"},
        error_metadata={"graph_id": "g1"},
        delegated=True,
        context_recovery=True,
        scope="primary",
    )
    assert [type(m).__name__ for m in resilience_enabled] == [
        "ModelResilienceMiddleware",
        "RuntimeModelRetryMiddleware",
        "ModelErrorMiddleware",
        "ModelCallTimeoutMiddleware",
    ]

    resilience_disabled = build_model_resilience_middlewares(
        policy=ModelResiliencePolicy(enabled=False),
        fallback_model=None,
        primary_model_id="deepseek:DeepSeek-V4-Flash",
        retry_metadata={"run_id": "r1"},
        delegated=False,
    )
    assert [type(m).__name__ for m in resilience_disabled] == [
        "RuntimeModelRetryMiddleware",
        "ModelErrorMiddleware",
        "ModelCallTimeoutMiddleware",
    ]

    tail = build_in_memory_context_tail_middlewares(model=fake_model, pii_config=pii)
    assert [type(m).__name__ for m in tail] == [
        "MessageQueueMiddleware",
        "PiiRedactionMiddleware",
        "ToolOutputPruningMiddleware",
    ]

    assert [
        type(m).__name__
        for m in build_summarization_middlewares(
            auxiliary_model=fake_model,
            backend=object(),
            policy_enabled=True,
            offloading=False,
            pii_config=pii,
        )
    ] == ["ModelResilienceSummarizationMiddleware"]


def test_all_production_probe_graphs_compile() -> None:
    from runtime_service.graphs.dearflow_agent import get_agent as get_dearflow
    from runtime_service.graphs.enterprise_office_assistant import (
        get_agent as get_enterprise_office,
    )
    from runtime_service.graphs.enterprise_workflow_hybrid import (
        get_agent as get_enterprise_hybrid,
    )
    from runtime_service.graphs.eval_copilot import get_agent as get_copilot
    from runtime_service.graphs.eval_diagnosis import get_agent as get_diagnosis
    from runtime_service.graphs.platform_assistant import get_agent as get_assistant
    from runtime_service.graphs.reference_agent import get_agent as get_reference

    probe_cfg = {"configurable": {"graph_id": "probe", "thread_id": "probe-thread"}}
    for loader in (
        get_dearflow,
        get_copilot,
        get_diagnosis,
        get_assistant,
        get_reference,
        get_enterprise_office,
        get_enterprise_hybrid,
    ):
        compiled = asyncio.run(loader(probe_cfg))
        assert compiled is not None

    from runtime_service.services.enterprise_workflow_hybrid.workflow import (
        STATIC_HYBRID_GRAPH,
    )

    hybrid_probe = asyncio.run(get_enterprise_hybrid(probe_cfg))
    office_probe = asyncio.run(get_enterprise_office(probe_cfg))
    assert set(hybrid_probe.nodes) == set(STATIC_HYBRID_GRAPH.nodes)
    assert {"hitl_gate", "clarify"}.issubset(set(hybrid_probe.nodes))
    assert {"clarify"}.issubset(set(office_probe.nodes))

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import AsyncIterator, Callable, Mapping
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from starlette.concurrency import run_in_threadpool

from platform_api.adapters.langgraph.sdk_client import (
    redact_runtime_private_fields as _redact_runtime_private_fields,
)
from platform_api.core.context.models import ActorContext
from platform_api.core.db import session_scope
from platform_api.core.errors import (
    BadRequestError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
    PlatformApiError,
    ServiceUnavailableError,
    UpstreamServiceError,
)
from platform_api.core.identifiers import parse_uuid
from platform_api.core.normalization import clean_str, ensure_dict
from platform_api.core.runtime_contract import (
    PRIVATE_RUNTIME_STATE_KEYS,
    PROJECT_SCOPE_ALIAS_KEYS,
    normalize_protocol_v2_command,
    normalize_protocol_v2_event_request,
    normalize_runtime_payload,
    reject_private_runtime_state,
    strip_keys,
    validate_runtime_option_values,
)
from platform_api.core.security import empty_runtime_context_hash
from platform_api.modules.agents.domain.models import (
    MODEL_RESILIENCE_KEY,
    ModelResilienceSettings,
    model_resilience_from_context,
)
from platform_api.modules.agents.infra.sqlalchemy.repository import (
    SqlAlchemyAssistantsRepository,
)
from platform_api.modules.iam.application import (
    AuthorizationRequest,
    IamPolicyEngine,
    PermissionCode,
)
from platform_api.modules.projects.repository import SqlAlchemyProjectsRepository
from platform_api.modules.runtime_catalog.application.model_connection import (
    create_model_reference,
)
from platform_api.modules.runtime_catalog.infra.sqlalchemy.repository import (
    SqlAlchemyRuntimeCatalogRepository,
)
from platform_api.modules.runtime_gateway.application import thread_access
from platform_api.modules.runtime_gateway.application.clarification import (
    validate_clarification_resumes,
)
from platform_api.modules.runtime_gateway.application.diagnostics import (
    RuntimeDiagnostics,
)
from platform_api.modules.runtime_gateway.application.knowledge_bindings import (
    build_knowledge_binding,
)
from platform_api.modules.runtime_gateway.application.planning import (
    execution_id,
    interrupt_entries,
    project_agent_plan,
    validate_plan_resumes,
)
from platform_api.modules.runtime_gateway.application.ports import (
    BinaryPayload,
    RuntimeGatewayUpstreamProtocol,
)
from platform_api.modules.runtime_gateway.application.thread_titles import (
    TITLE_SEED_KEY,
    TitleGenerationResult,
    TitleRequest,
    conversation_materials,
    public_title_metadata,
    text_content,
)
from platform_api.modules.runtime_gateway.application.usage import (
    RuntimeRunUsage,
    RuntimeThreadUsage,
    validate_run_query,
    validate_thread_query,
)
from platform_api.modules.runtime_gateway.infra.sqlalchemy.models import (
    RunCompletionOriginRecord,
)
from platform_api.modules.runtime_gateway.infra.sqlalchemy.repository import (
    RunRequestsRepository,
    StoredRunRequest,
)
from platform_api.modules.runtime_policies.application.service import enabled_model_ids
from platform_api.modules.runtime_policies.infra import (
    SqlAlchemyRuntimePolicyRepository,
)

logger = logging.getLogger(__name__)

_THREAD_PROJECT_ID_KEYS = PROJECT_SCOPE_ALIAS_KEYS
_THREAD_GRAPH_ID_KEYS = ("graph_id", "graphId")
_ACCESS_POLICY_KEY = "access_policy"
_ACCESS_POLICIES = frozenset(("review", "workspace_write", "full_access"))
_SDK_LIFECYCLE_EVENTS = {
    "started": "running",
    "success": "completed",
    "error": "failed",
}
# Default stream modes for LangGraph Run SSE events.
# The frontend consumes the v3 projections by default; explicit v2 remains valid.
_DEFAULT_STREAM_MODES: tuple[str, ...] = (
    "values",
    "updates",
    "messages",
    "checkpoints",
    "custom",
)
_SUGGESTION_ROLES = frozenset(("user", "assistant"))
_SUGGESTION_MAX_MESSAGES = 6
_SUGGESTION_MAX_MESSAGE_CHARS = 4000
_SUGGESTION_MAX_TOTAL_CHARS = 12000
_SUGGESTION_MAX_CHARS = 120


def _request_digest(command: dict[str, Any]) -> str:
    encoded = json.dumps(
        {"method": command.get("method"), "params": command.get("params")},
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    )
    return hashlib.sha256(encoded.encode()).hexdigest()


_ALLOWED_CONFIGURABLE_KEYS = {
    "platform_runtime",
    "project_id",
    "checkpoint_id",
    "checkpoint_ns",
    "thread_id",
}


def _execution_config(payload: dict[str, Any]) -> dict[str, Any]:
    config = ensure_dict(payload.get("config"))
    # Only recursion_limit is a supported non-Context execution override.
    # Identity and credentials are created by the server, never persisted here.
    unknown = set(config) - {"recursion_limit", "configurable"}
    configurable = ensure_dict(config.get("configurable"))
    if unknown or set(configurable) - _ALLOWED_CONFIGURABLE_KEYS:
        raise BadRequestError(
            code="unsupported_run_config", message="Unsupported execution config"
        )
    checkpoint_id = configurable.get("checkpoint_id")
    if checkpoint_id is not None and (
        not isinstance(checkpoint_id, str) or not clean_str(checkpoint_id)
    ):
        raise BadRequestError(
            code="invalid_checkpoint_id",
            message="checkpoint_id must be a non-empty string",
        )
    checkpoint_ns = configurable.get("checkpoint_ns")
    if checkpoint_ns is not None and not isinstance(checkpoint_ns, str):
        raise BadRequestError(
            code="invalid_checkpoint_ns",
            message="checkpoint_ns must be a string",
        )
    thread_id = configurable.get("thread_id")
    if thread_id is not None and (
        not isinstance(thread_id, str) or not clean_str(thread_id)
    ):
        raise BadRequestError(
            code="invalid_thread_id",
            message="thread_id must be a non-empty string",
        )
    limit = config.get("recursion_limit", 1000)
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1000:
        raise BadRequestError(
            code="invalid_recursion_limit", message="recursion_limit must be 1..1000"
        )
    result: dict[str, Any] = {"recursion_limit": limit}
    config_configurable: dict[str, Any] = {}
    if checkpoint_id is not None:
        config_configurable["checkpoint_id"] = clean_str(checkpoint_id)
    if checkpoint_ns is not None:
        config_configurable["checkpoint_ns"] = checkpoint_ns
    if thread_id is not None:
        config_configurable["thread_id"] = clean_str(thread_id)
    if config_configurable:
        result["configurable"] = config_configurable
    return result


def _runtime_context_snapshot(command: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    params = ensure_dict(command.get("params"))
    config = ensure_dict(params.get("config"))
    configurable = ensure_dict(config.get("configurable"))
    runtime_options = ensure_dict(configurable.get("platform_runtime"))
    context = ensure_dict(params.get("context"))
    for options in (context, runtime_options):
        if "plan_mode" in options and type(options["plan_mode"]) is not bool:
            raise BadRequestError(
                code="invalid_runtime_options", message="plan_mode must be a boolean"
            )
    if (
        "plan_mode" in context
        and "plan_mode" in runtime_options
        and context["plan_mode"] != runtime_options["plan_mode"]
    ):
        raise BadRequestError(
            code="runtime_context_conflict", message="plan_mode values conflict"
        )
    context_offload = context.get("offload_conversation")
    runtime_offload = runtime_options.get("offload_conversation")
    if "offload_conversation" in context and not isinstance(context_offload, bool):
        raise BadRequestError(
            code="invalid_runtime_options",
            message="offload_conversation must be a boolean",
        )
    if "offload_conversation" in runtime_options and not isinstance(
        runtime_offload, bool
    ):
        raise BadRequestError(
            code="invalid_runtime_options",
            message="offload_conversation must be a boolean",
        )
    if (
        context_offload is not None
        and runtime_offload is not None
        and context_offload != runtime_offload
    ):
        raise BadRequestError(
            code="runtime_context_conflict",
            message="offload_conversation values conflict",
        )
    # Protocol promotion applies platform_runtime over the submitted context.
    merged = {**context, **runtime_options}
    snapshot = {
        "model_id": merged.get("model_id"),
        "temperature": (
            float(merged["temperature"])
            if isinstance(merged.get("temperature"), (int, float))
            and not isinstance(merged.get("temperature"), bool)
            else merged.get("temperature")
        ),
        "max_tokens": merged.get("max_tokens"),
        "top_p": (
            float(merged["top_p"])
            if isinstance(merged.get("top_p"), (int, float))
            and not isinstance(merged.get("top_p"), bool)
            else merged.get("top_p")
        ),
        "execution_mode": merged.get("execution_mode"),
        "plan_mode": merged.get("plan_mode", False),
        "plan_execution_id": context.get("plan_execution_id"),
        "access_policy": merged.get("access_policy"),
        "offload_conversation": (
            runtime_offload
            if runtime_offload is not None
            else context_offload
            if context_offload is not None
            else False
        ),
    }
    schema = "runtime-context/v6"
    encoded = json.dumps(
        {"schema": schema, **snapshot},
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    persisted_snapshot = {
        key: value for key, value in snapshot.items() if value is not None
    }
    return "sha256:" + hashlib.sha256(
        encoded.encode("utf-8")
    ).hexdigest(), persisted_snapshot


def _normalize_idempotency_key(value: str | None) -> str:
    normalized = clean_str(value)
    if not normalized:
        raise BadRequestError(
            code="idempotency_key_required",
            message="Idempotency-Key header is required for run.start",
        )
    if len(normalized) > 128:
        raise BadRequestError(
            code="invalid_idempotency_key",
            message="Idempotency-Key header must not exceed 128 characters",
        )
    return normalized


def _run_id_from_command_result(result: Any) -> str | None:
    if not isinstance(result, dict):
        return None
    candidate = result.get("run_id")
    if not candidate and isinstance(result.get("result"), dict):
        candidate = result["result"].get("run_id")
    return clean_str(candidate)


def _protocol_command_response(command: Mapping[str, Any], result: Any) -> Any:
    """Normalize GraphHarbor's legacy command result to Protocol v2."""
    if isinstance(result, dict) and result.get("type") in {"success", "error"}:
        return result
    response: dict[str, Any] = {
        "type": "success",
        "id": command.get("id"),
        "result": (
            result["result"]
            if isinstance(result, dict) and "result" in result
            else result
            if isinstance(result, dict)
            else {}
        ),
    }
    if isinstance(result, dict) and isinstance(result.get("meta"), dict):
        response["meta"] = result["meta"]
    return response


def _run_items(result: Any) -> list[dict[str, Any]]:
    if isinstance(result, list):
        return [item for item in result if isinstance(item, dict)]
    if not isinstance(result, dict):
        return []
    for key in ("runs", "data", "items"):
        value = result.get(key)
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
    return []


def _promote_protocol_run_start(params: dict[str, Any]) -> dict[str, Any]:
    """Convert Platform's v2 candidate envelope into a standard Runs payload."""
    config = ensure_dict(params.get("config"))
    configurable = ensure_dict(config.get("configurable"))
    runtime_options = ensure_dict(configurable.get("platform_runtime"))
    next_configurable = dict(configurable)
    next_configurable.pop("platform_runtime", None)
    next_config = dict(config)
    if next_configurable:
        next_config["configurable"] = next_configurable
    else:
        next_config.pop("configurable", None)

    context = ensure_dict(params.get("context"))
    context.update(runtime_options)
    promoted = {
        key: params[key]
        for key in (
            "assistant_id",
            "input",
            "command",
            "stream_mode",
            "version",
            "stream_subgraphs",
            "stream_resumable",
            "metadata",
            "context",
            "checkpoint",
            "checkpoint_id",
            "checkpoint_during",
            "interrupt_before",
            "interrupt_after",
            "webhook",
            "multitask_strategy",
            "if_not_exists",
            "on_completion",
            "after_seconds",
            "durability",
        )
        if key in params
    }
    if "checkpoint_id" not in promoted and "checkpoint_id" in configurable:
        cid = clean_str(configurable["checkpoint_id"])
        if cid:
            promoted["checkpoint_id"] = cid
    if "checkpoint_ns" not in promoted and "checkpoint_ns" in configurable:
        cns = configurable["checkpoint_ns"]
        if isinstance(cns, str):
            promoted["checkpoint_ns"] = cns
    promoted.setdefault("stream_mode", list(_DEFAULT_STREAM_MODES))
    promoted.setdefault("version", "v3")
    promoted.setdefault("stream_resumable", True)
    promoted["context"] = context
    if next_config:
        promoted["config"] = next_config
    return promoted


def _normalize_protocol_lifecycle_frame(
    frame: bytes,
) -> tuple[bytes, dict[str, str] | None]:
    """Bridge GraphHarbor lifecycle labels to the locked frontend SDK contract."""
    try:
        lines = frame.decode("utf-8").split("\n")
    except UnicodeDecodeError:
        return frame, None
    data_positions = [
        index for index, line in enumerate(lines) if line.startswith("data:")
    ]
    if not data_positions:
        return frame, None
    try:
        payload = json.loads(
            "\n".join(lines[index][5:].lstrip() for index in data_positions)
        )
    except ValueError:
        return frame, None
    if not isinstance(payload, dict) or payload.get("method") != "lifecycle":
        return frame, None
    params = ensure_dict(payload.get("params"))
    data = ensure_dict(params.get("data"))
    event = clean_str(data.get("event"))
    normalized_event = _SDK_LIFECYCLE_EVENTS.get(event, event)
    if normalized_event != event:
        payload["params"] = {**params, "data": {**data, "event": normalized_event}}
        encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        first_data_position = data_positions[0]
        lines = [
            f"data: {encoded}" if index == first_data_position else line
            for index, line in enumerate(lines)
            if index not in data_positions[1:]
        ]
        frame = "\n".join(lines).encode("utf-8")
    run_id = clean_str(params.get("run_id"))
    status = clean_str(data.get("status"))
    if not run_id or status not in {
        "success",
        "succeeded",
        "completed",
        "error",
        "failed",
        "timeout",
        "cancelled",
        "canceled",
    }:
        return frame, None
    return frame, {"run_id": run_id, "status": status}


def _interrupt_ids(state: Any) -> set[str]:
    if not isinstance(state, dict):
        return set()
    interrupts = state.get("interrupts")
    if isinstance(interrupts, dict) and interrupts:
        return {
            interrupt_id
            for interrupt_id in (clean_str(key) for key in interrupts)
            if interrupt_id
        }
    if isinstance(interrupts, list) and interrupts:
        return {
            interrupt_id
            for interrupt in interrupts
            if isinstance(interrupt, dict)
            for interrupt_id in [
                clean_str(interrupt.get("id") or interrupt.get("interrupt_id"))
            ]
            if interrupt_id
        }
    tasks = state.get("tasks")
    if not isinstance(tasks, list):
        return set()
    return {
        interrupt_id
        for task in tasks
        if isinstance(task, dict)
        for interrupt in (task.get("interrupts") or [])
        if isinstance(interrupt, dict)
        for interrupt_id in [clean_str(interrupt.get("id"))]
        if interrupt_id
    }


def _normalize_payload(payload: dict[str, Any] | None) -> dict[str, Any]:
    try:
        reject_private_runtime_state(payload)
    except ValueError as exc:
        raise BadRequestError(
            code="runtime_private_state",
            message="Runtime execution state is server-owned",
        ) from exc
    return ensure_dict(payload)


def _thread_metadata(thread: dict[str, Any]) -> dict[str, Any]:
    metadata = thread.get("metadata")
    return dict(metadata) if isinstance(metadata, dict) else {}


def _thread_project_id(thread: dict[str, Any]) -> str | None:
    metadata = _thread_metadata(thread)
    for key in _THREAD_PROJECT_ID_KEYS:
        value = clean_str(metadata.get(key))
        if value:
            return value
    return None


def _without_project_scope_aliases(payload: dict[str, Any]) -> dict[str, Any]:
    return strip_keys(payload, _THREAD_PROJECT_ID_KEYS)


def _thread_graph_id(thread: dict[str, Any]) -> str | None:
    metadata = _thread_metadata(thread)
    for key in _THREAD_GRAPH_ID_KEYS:
        value = clean_str(metadata.get(key))
        if value:
            return value
    if clean_str(metadata.get("target_type")) == "graph":
        legacy_graph_id = clean_str(metadata.get("assistant_id"))
        if legacy_graph_id:
            return legacy_graph_id
    # 定时任务（cron）创建线程时可能只在 task_spec.agent_key 记录了智能体标识
    task_spec_graph_id = clean_str(
        ensure_dict(metadata.get("task_spec")).get("agent_key")
    )
    if task_spec_graph_id:
        return task_spec_graph_id
    return None


def _require_thread_graph_id(thread: dict[str, Any]) -> str:
    graph_id = _thread_graph_id(thread)
    if not graph_id:
        raise BadRequestError(
            code="graph_id_required", message="Thread graph is missing"
        )
    return graph_id


def _thread_access_policy(thread: dict[str, Any]) -> str:
    value = _thread_metadata(thread).get(_ACCESS_POLICY_KEY)
    return value if value in _ACCESS_POLICIES else "review"


def _promote_thread_graph_id(payload: dict[str, Any]) -> dict[str, Any]:
    next_payload = dict(payload)
    if clean_str(next_payload.get("graph_id")):
        return next_payload

    metadata = ensure_dict(next_payload.get("metadata"))
    graph_id = clean_str(metadata.get("graph_id"))
    if not graph_id and clean_str(metadata.get("target_type")) == "graph":
        graph_id = clean_str(metadata.get("assistant_id"))
    if not graph_id:
        graph_id = clean_str(ensure_dict(metadata.get("task_spec")).get("agent_key"))

    if graph_id:
        next_payload["graph_id"] = graph_id

    return next_payload


def _merge_runtime_context(
    *,
    project_default_model: str | None,
    agent_defaults: dict[str, Any],
    requested: dict[str, Any],
) -> dict[str, Any]:
    defaults = dict(agent_defaults)
    if project_default_model and not clean_str(defaults.get("model_id")):
        defaults["model_id"] = project_default_model
    merged = dict(defaults)
    for key, value in requested.items():
        if key == "model_id":
            cleaned = clean_str(value)
            if cleaned:
                merged[key] = cleaned
            elif "model_id" not in merged and project_default_model:
                merged[key] = project_default_model
        elif value is not None:
            merged[key] = value
    if project_default_model and not clean_str(merged.get("model_id")):
        merged["model_id"] = project_default_model
    return merged


class RuntimeGatewayService:
    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session] | None,
        upstream: RuntimeGatewayUpstreamProtocol,
        runtime_base_url: str = "",
        policy_engine: IamPolicyEngine | None = None,
        delegation_headers_factory: Callable[..., Mapping[str, str]] | None = None,
        runtime_delegation_secret: str | None = None,
        runtime_model_config_secret: str | None = None,
        runtime_model_config_ttl_seconds: int = 60,
        suggestions_enabled: bool = True,
        suggestions_max: int = 3,
        suggestions_timeout_seconds: float = 8.0,
        title_timeout_seconds: float = 8.0,
        title_auto_enabled: bool | Callable[[], bool] = False,
        on_correlation: Callable[[str, Mapping[str, Any]], None] | None = None,
        completion_enabled: bool = False,
        knowledge_mcp_bindings: Mapping[str, str] | None = None,
        knowledge_secret: str | None = None,
        knowledge_gateway_url: str | None = None,
        tenant_id: str = "__default",
        assistant_access_validator: Callable | None = None,
        budget_preflight: Callable | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._upstream = upstream
        self._runtime_id = "default" if runtime_base_url else ""
        self._policy_engine = policy_engine or IamPolicyEngine()
        self._delegation_headers_factory = delegation_headers_factory
        self._runtime_delegation_secret = runtime_delegation_secret
        self._runtime_model_config_secret = runtime_model_config_secret
        self._runtime_model_config_ttl_seconds = runtime_model_config_ttl_seconds
        self._suggestions_enabled = suggestions_enabled
        self._suggestions_max = max(1, min(suggestions_max, 5))
        self._suggestions_timeout_seconds = max(
            0.1, min(suggestions_timeout_seconds, 30.0)
        )
        self._title_timeout_seconds = max(0.1, min(title_timeout_seconds, 30.0))
        self._title_auto_enabled = title_auto_enabled
        self._on_correlation = on_correlation
        self._completion_enabled = completion_enabled
        self._knowledge_mcp_bindings = dict(knowledge_mcp_bindings or {})
        self._knowledge_secret = knowledge_secret
        self._knowledge_gateway_url = knowledge_gateway_url
        self._tenant_id = tenant_id
        self._assistant_access_validator = assistant_access_validator
        self._budget_preflight = budget_preflight

    def _emit_correlation(self, event: str, **fields: Any) -> None:
        if self._on_correlation is not None:
            try:
                self._on_correlation(event, fields)
            except Exception:
                logger.exception("runtime correlation observer failed")

    def _automatic_titles_enabled(self) -> bool:
        return bool(
            self._title_auto_enabled()
            if callable(self._title_auto_enabled)
            else self._title_auto_enabled
        )

    async def _thread_upstream(
        self,
        *,
        project_id: str,
        thread: dict,
        operation: str,
        context_hash: str | None = None,
    ):
        if not self._delegation_headers_factory:
            return self._upstream
        return self._upstream.with_forwarded_headers(
            await run_in_threadpool(
                self._delegation_headers_factory,
                project_id=project_id,
                agent_key=_thread_graph_id(thread) or "",
                thread_id=thread["thread_id"],
                context_hash=context_hash or empty_runtime_context_hash(),
                operation=operation,
            )
        )

    def _require_session_factory(self) -> sessionmaker[Session]:
        if self._session_factory is None:
            raise ServiceUnavailableError(
                code="platform_database_not_enabled",
                message="Platform database is not enabled",
            )
        return self._session_factory

    def _authorize(self, *, actor: ActorContext, project_id: str, write: bool) -> None:
        self._policy_engine.require(
            actor=actor,
            authorization=AuthorizationRequest(
                permission=(
                    PermissionCode.PROJECT_RUNTIME_EXECUTE
                    if write
                    else PermissionCode.PROJECT_RUNTIME_READ
                ),
                project_id=project_id,
            ),
        )

    def _require_project_exists(
        self,
        *,
        session: Session,
        project_id: str,
    ) -> UUID:
        project_uuid = parse_uuid(project_id, code="invalid_project_id")
        repository = SqlAlchemyProjectsRepository(session)
        project = repository.get_project_by_id(project_uuid)
        if project is None or project.status == "deleted":
            raise NotFoundError(message="Project not found", code="project_not_found")
        return project_uuid

    def _prepare_project_scope(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        write: bool,
    ) -> UUID:
        self._authorize(actor=actor, project_id=project_id, write=write)
        session_factory = self._require_session_factory()
        with session_scope(session_factory) as session:
            return self._require_project_exists(session=session, project_id=project_id)

    def _inject_project_metadata(
        self,
        *,
        project_id: str,
        payload: dict[str, Any] | None,
    ) -> dict[str, Any]:
        next_payload = _normalize_payload(payload)
        metadata = next_payload.get("metadata")
        metadata_dict = (
            _without_project_scope_aliases(dict(metadata))
            if isinstance(metadata, dict)
            else {}
        )
        metadata_dict["project_id"] = project_id
        next_payload["metadata"] = metadata_dict
        return next_payload

    def _inject_project_scope(
        self,
        *,
        project_id: str,
        payload: dict[str, Any] | None,
    ) -> dict[str, Any]:
        try:
            return normalize_runtime_payload(payload=payload, project_id=project_id)
        except ValueError as exc:
            raise BadRequestError(
                code="invalid_runtime_payload", message=str(exc)
            ) from exc

    def _inject_project_default_model(
        self,
        *,
        project_id: str,
        payload: dict[str, Any],
        default_model_id: str | None = None,
        default_execution_mode: str | None = None,
    ) -> dict[str, Any]:
        # Check the two submitted locations before defaults merge them.
        _runtime_context_snapshot({"params": payload})
        context = ensure_dict(payload.get("context"))
        config = ensure_dict(payload.get("config"))
        configurable = ensure_dict(config.get("configurable"))
        runtime_options = ensure_dict(configurable.get("platform_runtime"))
        assistant_id = clean_str(payload.get("assistant_id"))
        profile_defaults: dict[str, Any] = {}
        if assistant_id and self._session_factory is not None:
            try:
                project_uuid = parse_uuid(project_id, code="invalid_project_id")
            except PlatformApiError:
                project_uuid = None
            if project_uuid is not None:
                with session_scope(self._session_factory) as session:
                    agent = SqlAlchemyAssistantsRepository(
                        session
                    ).get_by_project_and_graph_id(
                        project_id=project_uuid,
                        graph_id=assistant_id,
                    )
                    if agent is not None:
                        profile_defaults = {
                            key: agent.context[key]
                            for key in (
                                "model_id",
                                "temperature",
                                "max_tokens",
                                "top_p",
                                "execution_mode",
                            )
                            if key in agent.context
                        }

        requested_model = clean_str(
            context.get("model_id") or runtime_options.get("model_id")
        )
        if default_model_id is None and not requested_model:
            default_model_id = self._project_default_model_id(project_id=project_id)

        combined_requested = {
            **context,
            **{k: v for k, v in runtime_options.items() if v is not None},
        }
        merged = _merge_runtime_context(
            project_default_model=default_model_id,
            agent_defaults=profile_defaults,
            requested=combined_requested,
        )
        if default_execution_mode and merged.get("execution_mode") is None:
            merged["execution_mode"] = default_execution_mode

        next_payload = dict(payload)
        next_payload["context"] = merged

        if merged.get("model_id"):
            next_config = dict(config)
            next_configurable = dict(configurable)
            next_runtime_options = dict(runtime_options)
            next_runtime_options["model_id"] = merged["model_id"]
            if (
                merged.get("execution_mode")
                and "execution_mode" not in next_runtime_options
            ):
                next_runtime_options["execution_mode"] = merged["execution_mode"]
            next_configurable["platform_runtime"] = next_runtime_options
            next_config["configurable"] = next_configurable
            next_payload["config"] = next_config

        return next_payload

    @staticmethod
    def _inject_thread_access_policy(
        *,
        thread: dict[str, Any],
        payload: dict[str, Any],
        actor: ActorContext | None = None,
    ) -> dict[str, Any]:
        policy = _thread_access_policy(thread)
        if actor is not None and not thread_access.private_owner(
            actor, _thread_metadata(thread)
        ):
            policy = "review"
        next_payload = dict(payload)
        context = dict(ensure_dict(next_payload.get("context")))
        context[_ACCESS_POLICY_KEY] = policy
        next_payload["context"] = context
        config = dict(ensure_dict(next_payload.get("config")))
        configurable = dict(ensure_dict(config.get("configurable")))
        runtime_options = dict(ensure_dict(configurable.get("platform_runtime")))
        runtime_options[_ACCESS_POLICY_KEY] = policy
        configurable["platform_runtime"] = runtime_options
        config["configurable"] = configurable
        next_payload["config"] = config
        return next_payload

    def _project_default_model_id(self, *, project_id: str) -> str | None:
        session_factory = self._require_session_factory()
        project_uuid = parse_uuid(project_id, code="invalid_project_id")
        with session_scope(session_factory) as session:
            repository = SqlAlchemyRuntimePolicyRepository(session)
            return repository.get_default_model_id(
                project_id=project_uuid,
            )

    def _assert_runtime_options_allowed(
        self,
        *,
        project_id: str,
        options: dict[str, Any],
    ) -> None:
        session_factory = self._require_session_factory()
        project_uuid = parse_uuid(project_id, code="invalid_project_id")
        with session_scope(session_factory) as session:
            catalog_repository = SqlAlchemyRuntimeCatalogRepository(session)
            policy_repository = SqlAlchemyRuntimePolicyRepository(session)

            model_policies = {
                str(item.model_catalog_id): item
                for item in policy_repository.list_model_policies(
                    project_id=project_uuid
                )
            }
            allowed_models = {
                str(item.id)
                for item in catalog_repository.list_models(project_id=project_uuid)
                if item.enabled
                and (
                    item.scope_type == "project"
                    or (
                        str(item.id) not in model_policies
                        or model_policies[str(item.id)].is_enabled
                    )
                )
            }
            requested_model = clean_str(options.get("model_id"))
            if requested_model and requested_model not in allowed_models:
                raise ForbiddenError(
                    code="runtime_model_denied",
                    message="Requested runtime model is not enabled for this project",
                )

    def _validate_run_options(
        self, *, project_id: str, payload: dict[str, Any]
    ) -> None:
        context = ensure_dict(payload.get("context"))
        config = ensure_dict(payload.get("config"))
        configurable = ensure_dict(config.get("configurable"))
        options = {**ensure_dict(configurable.get("platform_runtime")), **context}
        try:
            validate_runtime_option_values(
                {
                    key: value
                    for key, value in options.items()
                    if key != "plan_execution_id"
                }
            )
        except ValueError as exc:
            raise BadRequestError(
                code="invalid_runtime_options",
                message=str(exc),
            ) from exc
        self._assert_runtime_options_allowed(project_id=project_id, options=options)

    def _attach_runtime_model_reference(
        self,
        *,
        project_id: str,
        actor: ActorContext | None = None,
        thread_id: str | None = None,
        thread_action: str = "comment",
        payload: dict[str, Any],
        model_resilience: ModelResilienceSettings | None = None,
    ) -> dict[str, Any]:
        """Pass only a short-lived model capability through the generic Agent Server."""
        if model_resilience is None:
            with session_scope(self._require_session_factory()) as session:
                model_resilience = self._model_resilience_snapshot(
                    session,
                    project_id=project_id,
                    agent_key=clean_str(payload.get("assistant_id")) or "",
                )
        if not self._runtime_model_config_secret:
            if model_resilience is not None and model_resilience.enabled:
                raise ServiceUnavailableError(
                    code="model_resilience_unavailable",
                    message="Model reference signing is not configured",
                )
            return payload
        context = ensure_dict(payload.get("context"))
        config = ensure_dict(payload.get("config"))
        configurable = ensure_dict(config.get("configurable"))
        runtime_options = ensure_dict(configurable.get("platform_runtime"))
        model_id = clean_str(context.get("model_id") or runtime_options.get("model_id"))
        if not model_id:
            if model_resilience.enabled:
                raise BadRequestError(
                    code="model_resilience_primary_required",
                    message="Model resilience requires a catalog primary model",
                )
            return payload
        if "model_id" not in context:
            context = {**runtime_options, **context}
        session_factory = self._require_session_factory()
        with session_scope(session_factory) as session:
            candidates = [model_id]
            if model_resilience.enabled and model_resilience.fallback_model_id:
                candidates.append(model_resilience.fallback_model_id)
            if not set(candidates) <= enabled_model_ids(
                session, project_id=parse_uuid(project_id, code="invalid_project_id")
            ):
                raise ForbiddenError(
                    code="runtime_model_denied",
                    message="Model is not enabled for this project",
                )
            item = SqlAlchemyRuntimeCatalogRepository(session).get_model_by_id(
                parse_uuid(model_id, code="invalid_model_id")
            )
            if item is None or not item.enabled:
                raise ForbiddenError(
                    code="runtime_model_denied",
                    message="Requested runtime model is not enabled",
                )
            if (
                getattr(item, "scope_type", "platform") == "project"
                and str(getattr(item, "project_id", None)) != project_id
            ):
                raise ForbiddenError(
                    code="runtime_model_denied",
                    message="Requested project runtime model belongs to another project",
                )
        reference = create_model_reference(
            project_id=project_id,
            model_id=model_id,
            secret=self._runtime_model_config_secret,
            ttl_seconds=self._runtime_model_config_ttl_seconds,
            actor={
                "user_id": actor.user_id,
                "principal_type": actor.principal_type,
                "credential_id": actor.credential_id,
            }
            if actor
            else None,
            agent_key=clean_str(payload.get("assistant_id")),
            thread_id=thread_id,
            thread_action=thread_action,
            model_resilience=model_resilience,
        )
        config = ensure_dict(payload.get("config"))
        configurable = dict(ensure_dict(config.get("configurable")))
        # GraphHarbor drops configurable fields prefixed with `_` when a Run
        # resumes. This opaque capability must survive that generic transport.
        configurable["runtime_model_ref"] = reference
        next_config = dict(config)
        next_config["configurable"] = configurable
        next_payload = dict(payload)
        next_payload["config"] = next_config
        return next_payload

    @staticmethod
    def _model_resilience_snapshot(
        session: Session, *, project_id: str, agent_key: str
    ) -> ModelResilienceSettings:
        agent = SqlAlchemyAssistantsRepository(session).get_by_project_and_graph_id(
            project_id=parse_uuid(project_id, code="invalid_project_id"),
            graph_id=agent_key,
        )
        return (
            model_resilience_from_context(agent.context)
            if agent
            else ModelResilienceSettings.disabled()
        )

    def _assert_thread_project_scope(
        self,
        *,
        project_id: str,
        thread: dict[str, Any],
    ) -> None:
        thread_project_id = _thread_project_id(thread)
        if thread_project_id != project_id:
            raise ForbiddenError(
                code="thread_project_denied",
                message="thread_project_denied",
            )

    async def _load_thread(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        thread_id: str,
        write: bool,
        action: str | None = None,
    ) -> dict[str, Any]:
        action = action or ("edit" if write else "read")
        if (
            thread_access.is_manager(actor, project_id)
            and not actor.project_role_set(project_id)
            and action in {"read", "approve", "delete"}
        ):

            def validate_project():
                with session_scope(self._require_session_factory()) as session:
                    self._require_project_exists(session=session, project_id=project_id)

            await run_in_threadpool(validate_project)
        else:
            await run_in_threadpool(
                self._prepare_project_scope,
                actor=actor,
                project_id=project_id,
                write=write and action not in {"delete", "approve", "share"},
            )
        access = await run_in_threadpool(
            thread_access.get, self._require_session_factory(), thread_id
        )
        if (
            not access
            and action == "delete"
            and thread_access.is_manager(actor, project_id)
        ):
            access = {"project_id": project_id}
        thread_access.require_action(actor, project_id, access, action)
        evaluation_assistant = False
        if action != "delete":
            from platform_api.modules.evaluation.workbench_grants import (
                check_assistant_thread,
            )

            evaluation_assistant = await run_in_threadpool(
                check_assistant_thread,
                self._require_session_factory(),
                project_id,
                thread_id,
            )
        if (
            action == "read"
            and not thread_access.is_owner(actor, access)
            and thread_access.is_manager(actor, project_id)
            and (
                access.get("visibility") == "private"
                or not actor.project_role_set(project_id)
            )
        ):
            await run_in_threadpool(
                thread_access.audit_takeover_access,
                self._require_session_factory(),
                actor=actor,
                project_id=project_id,
                thread_id=thread_id,
            )
        # Background evidence collection can outlive the initial request token.
        upstream = await self._thread_upstream(
            project_id=project_id, thread={"thread_id": thread_id}, operation="read"
        )
        thread = await upstream.get_thread(thread_id)
        self._assert_thread_project_scope(project_id=project_id, thread=thread)
        if _thread_graph_id(thread) == "platform_assistant" and action != "delete":
            if self._assistant_access_validator is None:
                raise ForbiddenError(
                    code="assistant_authorization_unavailable",
                    message="助手资料授权校验不可用。",
                )
            await run_in_threadpool(
                self._assistant_access_validator, actor, project_id, thread_id, access
            )
        if evaluation_assistant and not _thread_graph_id(thread):
            # Legacy assistant threads omitted graph metadata; use the verified grant registry.
            thread = {
                **thread,
                "metadata": {
                    **_thread_metadata(thread),
                    "graph_id": "evaluation_assistant",
                },
            }
        return self._thread_with_access(actor, project_id, thread, access)

    @staticmethod
    def _thread_with_access(
        actor: ActorContext, project_id: str, thread: dict, access: dict
    ) -> dict:
        metadata = {
            key: value
            for key, value in _thread_metadata(thread).items()
            if key not in thread_access.ACL_KEYS
        }
        metadata.update(access)
        metadata["auto_title_pending"] = public_title_metadata(metadata)[
            "auto_title_pending"
        ]
        metadata["allowed_actions"] = [
            action
            for action in (
                *sorted(thread_access.SHARE_ACTIONS),
                "approve",
                "terminal",
                "full_access",
            )
            if thread_access.allowed(actor, project_id, access, action)
        ]
        metadata.pop("takeovers", None)
        if "share" not in metadata["allowed_actions"]:
            metadata.pop("shared_actions", None)
        return {**thread, "metadata": metadata}

    async def _static_graph_capabilities(
        self,
        *,
        project_id: str,
        graph_id: str,
        thread_id: str | None = None,
    ) -> dict[str, Any]:
        if not graph_id:
            return {}
        upstream = self._upstream
        if self._delegation_headers_factory:
            upstream = upstream.with_forwarded_headers(
                await run_in_threadpool(
                    self._delegation_headers_factory,
                    project_id=project_id,
                    agent_key=graph_id,
                    thread_id=thread_id,
                    context_hash=empty_runtime_context_hash(),
                    operation="read",
                )
            )
        getter = getattr(upstream, "get_graph_capabilities", None)
        if getter is None:
            return {}
        caps = await getter(graph_id)
        return dict(caps) if isinstance(caps, Mapping) else {}

    async def enqueue_thread_message(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        thread_id: str,
        payload: dict[str, Any],
        idempotency_key: str | None,
    ) -> Any:
        if not idempotency_key or len(idempotency_key) > 128:
            raise BadRequestError(
                code="idempotency_key_required",
                message="Idempotency-Key header is required",
            )
        thread = await self._load_thread(
            actor=actor,
            project_id=project_id,
            thread_id=thread_id,
            write=True,
            action="comment",
        )
        agent_key = _require_thread_graph_id(thread)
        capabilities = await self._static_graph_capabilities(
            project_id=project_id,
            graph_id=agent_key,
            thread_id=thread_id,
        )
        if capabilities.get("message_queue") is not True:
            raise ConflictError(
                code="queue_not_supported",
                message="Graph does not support queued messages",
            )
        target_run_id = clean_str(payload.get("target_run_id"))
        if not target_run_id:
            raise BadRequestError(
                code="target_run_required", message="Target Run is required"
            )
        await self._upstream.get_thread_run(thread_id, target_run_id)

        def is_maintenance_run():
            with self._require_session_factory()() as session:
                request = RunRequestsRepository(session).for_run(
                    project_id=project_id, thread_id=thread_id, run_id=target_run_id
                )
                return bool(
                    request
                    and request.context_snapshot.get("offload_conversation") is True
                )

        if await run_in_threadpool(is_maintenance_run):
            raise ConflictError(
                code="context_offload_pending_input",
                message="Maintenance Runs cannot receive queued messages",
            )
        upstream = self._upstream
        if self._delegation_headers_factory:
            upstream = upstream.with_forwarded_headers(
                await run_in_threadpool(
                    self._delegation_headers_factory,
                    project_id=project_id,
                    agent_key=agent_key,
                    thread_id=thread_id,
                    context_hash=empty_runtime_context_hash(),
                    operation="message-enqueue",
                )
            )
        import time

        import jwt

        if not self._runtime_model_config_secret:
            raise ServiceUnavailableError(
                code="message_auth_unavailable",
                message="Message authorization is not configured",
            )
        reference = jwt.encode(
            {
                "aud": "runtime-message",
                "exp": int(time.time()) + 86400,
                "project_id": project_id,
                "thread_id": thread_id,
                "run_id": target_run_id,
                "agent_key": agent_key,
                "actor": {
                    "user_id": actor.user_id,
                    "principal_type": actor.principal_type,
                    "credential_id": actor.credential_id,
                },
            },
            self._runtime_model_config_secret,
            algorithm="HS256",
        )
        await self._touch_thread(project_id, thread)
        return await upstream.enqueue_thread_message(
            thread_id,
            {
                **payload,
                "idempotency_key": idempotency_key,
                "authorization_ref": reference,
            },
        )

    async def list_thread_messages(
        self, *, actor: ActorContext, project_id: str, thread_id: str
    ) -> Any:
        thread = await self._load_thread(
            actor=actor, project_id=project_id, thread_id=thread_id, write=False
        )
        agent_key = _thread_graph_id(thread) or ""
        upstream = self._upstream
        if self._delegation_headers_factory:
            upstream = upstream.with_forwarded_headers(
                await run_in_threadpool(
                    self._delegation_headers_factory,
                    project_id=project_id,
                    agent_key=agent_key,
                    thread_id=thread_id,
                    context_hash=empty_runtime_context_hash(),
                    operation="message-read",
                )
            )
        return await upstream.list_thread_messages(thread_id)

    async def upload_thread_image(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        thread_id: str,
        sha256: str,
        content_type: str,
        content_length: int,
        body: AsyncIterator[bytes],
        file_name: str | None = None,
    ) -> dict[str, Any]:
        if file_name is not None and (
            not isinstance(file_name, str)
            or not 0 < len(file_name) <= 200
            or any(ord(ch) < 32 or ch in "/\\\x7f" for ch in file_name)
        ):
            raise BadRequestError(
                code="image_name_invalid", message="Invalid image name"
            )
        sha256 = clean_str(sha256).lower()
        if len(sha256) != 64 or any(c not in "0123456789abcdef" for c in sha256):
            raise BadRequestError(
                code="image_hash_invalid", message="Invalid image sha256"
            )

        media_type = content_type.split(";")[0].strip().lower()
        if media_type not in {"image/png", "image/jpeg", "image/webp"}:
            raise PlatformApiError(
                code="image_mime_unsupported",
                status_code=415,
                message=f"Unsupported image content type: {content_type}",
            )

        if content_length <= 0:
            raise BadRequestError(
                code="image_length_required",
                message="Content-Length must be a positive integer",
            )
        if content_length > 5 * 1024 * 1024:
            raise PlatformApiError(
                code="image_too_large",
                status_code=413,
                message="Image upload exceeds 5 MiB limit",
            )

        thread = await self._load_thread(
            actor=actor, project_id=project_id, thread_id=thread_id, write=True
        )
        agent_key = _require_thread_graph_id(thread)

        upstream = self._upstream
        if self._delegation_headers_factory:
            upstream = upstream.with_forwarded_headers(
                await run_in_threadpool(
                    self._delegation_headers_factory,
                    project_id=project_id,
                    agent_key=agent_key,
                    thread_id=thread_id,
                    context_hash=empty_runtime_context_hash(),
                    operation="image-upload",
                )
            )

        ref = await upstream.upload_thread_image(
            graph_id=agent_key,
            thread_id=thread_id,
            sha256=sha256,
            content_type=media_type,
            content_length=content_length,
            body=body,
            file_name=file_name,
        )

        version = ref.get("version") if isinstance(ref, dict) else None
        mime_type = (
            (ref.get("mime_type") or ref.get("mime")) if isinstance(ref, dict) else None
        )
        path = ref.get("path") if isinstance(ref, dict) else None
        ref_sha256 = ref.get("sha256") if isinstance(ref, dict) else None
        size_bytes = ref.get("size_bytes") if isinstance(ref, dict) else None

        if (
            not isinstance(ref, dict)
            or type(version) is not int
            or version != 1
            or not isinstance(path, str)
            or not isinstance(ref_sha256, str)
            or not isinstance(mime_type, str)
            or type(size_bytes) is not int
            or size_bytes != content_length
            or ref_sha256 != sha256
            or mime_type != media_type
            or path
            != f"/workspace/uploads/{sha256}."
            + {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}[
                media_type
            ]
        ):
            raise PlatformApiError(
                code="runtime_invalid_image_response",
                status_code=502,
                message="Invalid ImageRef from runtime",
            )

        return {
            "version": 1,
            "path": path,
            "mime_type": mime_type,
            "size_bytes": size_bytes,
            "sha256": ref_sha256,
        }

    async def read_thread_image(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        thread_id: str,
        path: str,
    ) -> BinaryPayload:
        path = clean_str(path)
        if not path or ".." in path or "\\" in path:
            raise BadRequestError(
                code="image_path_invalid", message="Invalid image path"
            )

        allowed_prefixes = (
            "/workspace/uploads/",
            "/workspace/generated/",
            "/workspace/charts/",
            "/workspace/outputs/",
        )
        if not any(path.startswith(prefix) for prefix in allowed_prefixes):
            raise BadRequestError(
                code="image_path_invalid",
                message="Path must be in allowed workspace image directories",
            )

        thread = await self._load_thread(
            actor=actor, project_id=project_id, thread_id=thread_id, write=False
        )
        agent_key = _require_thread_graph_id(thread)

        upstream = self._upstream
        if self._delegation_headers_factory:
            upstream = upstream.with_forwarded_headers(
                await run_in_threadpool(
                    self._delegation_headers_factory,
                    project_id=project_id,
                    agent_key=agent_key,
                    thread_id=thread_id,
                    context_hash=empty_runtime_context_hash(),
                    operation="image-read",
                )
            )

        return await upstream.read_thread_image(
            graph_id=agent_key,
            thread_id=thread_id,
            path=path,
        )

    async def upload_thread_file(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        thread_id: str,
        sha256: str,
        content_type: str,
        content_length: int,
        body: AsyncIterator[bytes],
        file_name: str | None = None,
        raw: bool = False,
    ) -> dict[str, Any]:
        sha256 = clean_str(sha256).lower()
        if len(sha256) != 64 or any(c not in "0123456789abcdef" for c in sha256):
            raise BadRequestError(
                code="invalid_file_ref", message="Invalid file sha256"
            )

        media_type = content_type.split(";")[0].strip().lower()
        allowed_mimes = {
            "application/zip",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            "application/vnd.ms-excel",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "text/html",
            "text/css",
            "text/javascript",
            "application/pdf",
            "text/plain",
            "text/markdown",
            "application/json",
            "text/csv",
            "text/x-python",
            "application/yaml",
            "text/yaml",
            "text/typescript",
            "text/tsx",
            "text/jsx",
            "text/x-vue",
            "application/sql",
            "application/x-sh",
            "application/xml",
            "application/toml",
            "text/x-ini",
            "text/x-log",
            "application/x-ndjson",
        }
        if media_type not in allowed_mimes:
            raise PlatformApiError(
                code="unsupported_file_type",
                status_code=415,
                message="Unsupported document type",
            )

        if content_length <= 0:
            raise BadRequestError(
                code="file_length_required",
                message="Content-Length must be a positive integer",
            )
        if content_length > 20 * 1024 * 1024:
            raise PlatformApiError(
                code="file_too_large",
                status_code=413,
                message="File upload exceeds 20 MiB limit",
            )

        thread = await self._load_thread(
            actor=actor, project_id=project_id, thread_id=thread_id, write=True
        )
        agent_key = _require_thread_graph_id(thread)

        upstream = self._upstream
        if self._delegation_headers_factory:
            upstream = upstream.with_forwarded_headers(
                await run_in_threadpool(
                    self._delegation_headers_factory,
                    project_id=project_id,
                    agent_key=agent_key,
                    thread_id=thread_id,
                    context_hash=empty_runtime_context_hash(),
                    operation="workspace-file-upload",
                )
            )

        ref = await upstream.upload_thread_file(
            graph_id=agent_key,
            thread_id=thread_id,
            sha256=sha256,
            content_type=media_type,
            content_length=content_length,
            body=body,
            file_name=file_name,
            **({"raw": True} if raw else {}),
        )

        version = ref.get("version") if isinstance(ref, dict) else None
        mime_type = (
            (ref.get("mime_type") or ref.get("mime")) if isinstance(ref, dict) else None
        )
        path = ref.get("path") if isinstance(ref, dict) else None
        ref_sha256 = ref.get("sha256") if isinstance(ref, dict) else None
        size_bytes = ref.get("size_bytes") if isinstance(ref, dict) else None
        stored_file_name = ref.get("file_name") if isinstance(ref, dict) else None

        if (
            not isinstance(ref, dict)
            or version not in (1, "v1")
            or not isinstance(path, str)
            or not isinstance(ref_sha256, str)
            or not isinstance(mime_type, str)
            or not isinstance(size_bytes, int)
            or size_bytes <= 0
        ):
            raise PlatformApiError(
                code="runtime_invalid_file_response",
                status_code=502,
                message="Invalid FileRef from runtime",
            )

        return {
            "version": 1,
            "path": path,
            "file_name": stored_file_name or (file_name or path.rsplit("/", 1)[-1]),
            "mime_type": mime_type,
            "size_bytes": size_bytes,
            "sha256": ref_sha256,
        }

    async def dear_skills(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        method: str,
        suffix: str = "",
        payload: dict | None = None,
        params: dict | None = None,
    ):
        write = method != "GET"
        await run_in_threadpool(
            self._prepare_project_scope, actor=actor, project_id=project_id, write=write
        )
        await run_in_threadpool(
            self._assert_runtime_target_allowed,
            project_id=project_id,
            assistant_id="dearflow_agent",
        )
        if not self._delegation_headers_factory:
            raise ServiceUnavailableError(
                code="runtime_delegation_not_configured",
                message="Runtime delegation required",
            )
        upstream = self._upstream.with_forwarded_headers(
            await run_in_threadpool(
                self._delegation_headers_factory,
                project_id=project_id,
                agent_key="dearflow_agent",
                thread_id=None,
                context_hash=empty_runtime_context_hash(),
                operation="dear-skills-write" if write else "dear-skills-read",
            )
        )
        result = await upstream.dear_skills(
            method, suffix, payload=payload, params=params
        )
        if method == "GET" and not suffix:
            can_write = True
            try:
                self._authorize(actor=actor, project_id=project_id, write=True)
            except ForbiddenError:
                can_write = False
            result["capabilities"]["can_write"] = (
                can_write and result["capabilities"]["custom_management_enabled"]
            )
        return result

    async def dear_memory(
        self, *, actor: ActorContext, project_id: str, payload: dict | None = None
    ) -> dict:
        if actor.principal_type != "user" or not actor.user_id:
            raise ForbiddenError(
                code="memory_user_required",
                message="Personal memory requires a user account",
            )
        write = payload is not None
        await run_in_threadpool(
            self._prepare_project_scope, actor=actor, project_id=project_id, write=write
        )
        await run_in_threadpool(
            self._assert_runtime_target_allowed,
            project_id=project_id,
            assistant_id="dearflow_agent",
        )
        if not self._delegation_headers_factory:
            raise ServiceUnavailableError(
                code="runtime_delegation_not_configured",
                message="Runtime delegation required",
            )
        upstream = self._upstream.with_forwarded_headers(
            await run_in_threadpool(
                self._delegation_headers_factory,
                project_id=project_id,
                agent_key="dearflow_agent",
                thread_id=None,
                context_hash=empty_runtime_context_hash(),
                operation="dear-memory-write" if write else "dear-memory-read",
            )
        )
        result = await upstream.dear_memory(payload=payload)
        if not write and result.get("status") == "ready":
            try:
                self._authorize(actor=actor, project_id=project_id, write=True)
            except ForbiddenError:
                result["capabilities"]["can_write"] = False
        return result

    async def dear_governance(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        thread_id: str,
        resource: str,
        payload: dict | None = None,
        query: str = "",
    ) -> dict:
        if resource != "memory":
            raise BadRequestError(
                code="invalid_dear_resource", message="Unknown Dear resource"
            )
        thread = await self._load_thread(
            actor=actor,
            project_id=project_id,
            thread_id=thread_id,
            write=payload is not None,
        )
        if not thread_access.personal_memory_allowed(
            _thread_metadata(thread), project_id=project_id, user_id=actor.user_id or ""
        ):
            raise ForbiddenError(
                code="memory_thread_shared",
                message="Personal memory is unavailable in shared Threads",
            )
        agent_key = _thread_graph_id(thread)
        if agent_key != "dearflow_agent":
            raise BadRequestError(
                code="dear_agent_required", message="Dear Agent thread required"
            )
        await run_in_threadpool(
            self._assert_runtime_target_allowed,
            project_id=project_id,
            assistant_id=agent_key,
            thread=thread,
        )
        if not self._delegation_headers_factory:
            raise ServiceUnavailableError(
                code="runtime_delegation_not_configured",
                message="Runtime delegation required",
            )
        upstream = self._upstream.with_forwarded_headers(
            await run_in_threadpool(
                self._delegation_headers_factory,
                project_id=project_id,
                agent_key=agent_key,
                thread_id=thread_id,
                context_hash=empty_runtime_context_hash(),
                operation="dear-governance-write"
                if payload is not None
                else "dear-governance-read",
            )
        )
        return await upstream.dear_governance(
            thread_id, resource, payload=payload, query=query
        )

    async def evaluation_capabilities(self, *, project_id: str, graph_id: str) -> dict:
        if not self._delegation_headers_factory:
            raise ServiceUnavailableError(
                code="runtime_delegation_not_configured",
                message="Runtime delegation required",
            )
        headers = await run_in_threadpool(
            self._delegation_headers_factory,
            project_id=project_id,
            agent_key=graph_id,
            thread_id=None,
            context_hash=empty_runtime_context_hash(),
            operation="read",
        )
        capabilities = await self._upstream.with_forwarded_headers(
            headers
        ).get_graph_capabilities(graph_id)
        return capabilities.get("evaluation", {})

    async def get_thread_capabilities(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        thread_id: str,
    ) -> dict[str, Any]:
        thread = await self._load_thread(
            actor=actor, project_id=project_id, thread_id=thread_id, write=False
        )
        agent_key = _require_thread_graph_id(thread)
        await run_in_threadpool(
            self._assert_runtime_target_allowed,
            project_id=project_id,
            assistant_id=agent_key,
            thread=thread,
        )
        upstream = self._upstream
        if self._delegation_headers_factory:
            upstream = upstream.with_forwarded_headers(
                await run_in_threadpool(
                    self._delegation_headers_factory,
                    project_id=project_id,
                    agent_key=agent_key,
                    thread_id=thread_id,
                    context_hash=empty_runtime_context_hash(),
                    operation="read",
                )
            )
        capabilities = await upstream.get_graph_capabilities(agent_key)
        if capabilities.get("background_tasks"):
            from platform_api.modules.runtime_policies.application import (
                RuntimePolicyOverlayService,
            )

            def tool_policy():
                return (
                    RuntimePolicyOverlayService(
                        session_factory=self._require_session_factory(),
                        runtime_base_url=self._runtime_id,
                    )
                    .resolve_tool_overrides(
                        project_id=project_id, user_id=actor.user_id, graph_id=agent_key
                    )
                    .get("tool_overrides", {})
                )

            restrictions = await run_in_threadpool(tool_policy)
            capabilities = {
                **capabilities,
                "background_tasks": restrictions.get("background_task") is not False,
                "background_tasks_start_enabled": capabilities.get(
                    "background_tasks_start_enabled"
                )
                is True
                and all(
                    restrictions.get(name) is not False
                    for name in ("execute", "background_execute")
                )
                and thread_access.allowed(
                    actor, project_id, _thread_metadata(thread), "comment"
                ),
            }
        return {
            **capabilities,
            "terminal": bool(capabilities.get("terminal"))
            and thread_access.allowed(
                actor, project_id, _thread_metadata(thread), "terminal"
            ),
            "conversation_offloading": capabilities.get("conversation_offloading")
            is True
            and thread_access.allowed(
                actor, project_id, _thread_metadata(thread), "comment"
            ),
        }

    async def _preflight_conversation_offload(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        thread_id: str,
        payload: dict[str, Any],
        scheduled_config: dict | None,
        check_state: bool,
    ) -> None:
        if (
            scheduled_config is not None
            or payload.get("command")
            or payload.get("input") not in (None, {})
            or any(
                key in payload
                for key in (
                    "checkpoint_id",
                    "checkpoint_ns",
                    "checkpoint",
                    "attachments",
                )
            )
            or set(ensure_dict(ensure_dict(payload.get("config")).get("configurable")))
            & {"checkpoint_id", "checkpoint_ns", "checkpoint_map"}
        ):
            raise BadRequestError(
                code="context_offload_input_invalid",
                message="Maintenance requires empty input and the latest root checkpoint",
            )
        thread = await self._load_thread(
            actor=actor,
            project_id=project_id,
            thread_id=thread_id,
            write=True,
            action="comment",
        )
        if _thread_graph_id(thread) != clean_str(payload.get("assistant_id")):
            raise BadRequestError(
                code="context_offload_not_supported",
                message="Maintenance requires the Thread's current graph",
            )
        capabilities = await self.get_thread_capabilities(
            actor=actor, project_id=project_id, thread_id=thread_id
        )
        if capabilities.get("conversation_offloading") is not True:
            raise ConflictError(
                code="context_offload_not_supported",
                message="Conversation maintenance is unavailable",
            )
        if not check_state:
            return
        for status in ("pending", "running"):
            runs = await self._upstream.list_thread_runs(
                thread_id, {"limit": 1, "status": status}
            )
            rows = runs if isinstance(runs, list) else ensure_dict(runs).get("runs", [])
            if rows:
                raise ConflictError(
                    code="thread_active_run_conflict",
                    message="Thread already has an active run",
                )
        state = await self._upstream.get_thread_state(thread_id)
        if _interrupt_ids(state) or ensure_dict(state).get("next"):
            raise ConflictError(
                code="context_offload_interrupt_pending",
                message="Resolve pending input before maintenance",
            )
        if not ensure_dict(ensure_dict(state).get("values")).get("messages"):
            raise ConflictError(
                code="context_offload_empty_thread",
                message="Thread has no conversation history",
            )
        upstream = self._upstream
        if self._delegation_headers_factory:
            upstream = upstream.with_forwarded_headers(
                await run_in_threadpool(
                    self._delegation_headers_factory,
                    project_id=project_id,
                    agent_key=clean_str(payload.get("assistant_id")),
                    thread_id=thread_id,
                    context_hash=empty_runtime_context_hash(),
                    operation="message-read",
                )
            )
        pending = await upstream.list_thread_messages(thread_id, pending_only=True)
        if type(ensure_dict(pending).get("has_pending_input")) is not bool:
            raise ServiceUnavailableError(
                code="context_offload_pending_state_unavailable",
                message="Pending message state is unavailable",
            )
        if pending["has_pending_input"]:
            raise ConflictError(
                code="context_offload_pending_input",
                message="Thread has pending messages",
            )

    async def thread_terminal(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        thread_id: str,
        action: str,
        terminal_id: str | None = None,
        payload: dict | None = None,
        offset: int = 0,
    ) -> dict:
        if action not in {"create", "list", "output", "input", "resize", "close"}:
            raise BadRequestError(
                code="invalid_terminal_action", message="Unknown terminal action"
            )
        thread = await self._load_thread(
            actor=actor, project_id=project_id, thread_id=thread_id, write=True
        )
        thread_access.require_action(
            actor, project_id, _thread_metadata(thread), "terminal"
        )
        agent_key = _thread_graph_id(thread) or ""
        await run_in_threadpool(
            self._assert_runtime_target_allowed,
            project_id=project_id,
            assistant_id=agent_key,
            thread=thread,
        )
        if not self._delegation_headers_factory:
            raise ServiceUnavailableError(
                code="runtime_delegation_not_configured",
                message="Runtime delegation required",
            )
        upstream = self._upstream.with_forwarded_headers(
            await run_in_threadpool(
                self._delegation_headers_factory,
                project_id=project_id,
                agent_key=agent_key,
                thread_id=thread_id,
                context_hash=empty_runtime_context_hash(),
                operation="terminal-read"
                if action in {"list", "output"}
                else "terminal-write",
            )
        )
        return await upstream.terminal_request(
            thread_id, action, terminal_id=terminal_id, payload=payload, offset=offset
        )

    async def thread_workspace(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        thread_id: str,
        resource: str,
        path: str = "/workspace",
        cursor: str | None = None,
        limit: int = 100,
    ) -> Any:
        if resource not in {
            "workspace/tree",
            "workspace/content",
            "workspace/preview",
            "artifacts",
            "workspace/zip",
        }:
            raise BadRequestError(
                code="invalid_workspace_resource", message="Unknown workspace resource"
            )
        if resource != "workspace/zip":
            if (
                len(path) > 4096
                or "\\" in path
                or any(ord(c) < 32 or ord(c) == 127 for c in path)
                or path != "/workspace"
                and (
                    not path.startswith("/workspace/")
                    or any(p in {"", ".", ".."} for p in path[11:].split("/"))
                )
            ):
                raise BadRequestError(
                    code="invalid_workspace_path", message="Invalid workspace path"
                )
        thread = await self._load_thread(
            actor=actor, project_id=project_id, thread_id=thread_id, write=False
        )
        agent_key = _require_thread_graph_id(thread)
        await run_in_threadpool(
            self._assert_runtime_target_allowed,
            project_id=project_id,
            assistant_id=agent_key,
            thread=thread,
        )
        if not self._delegation_headers_factory:
            raise ServiceUnavailableError(
                code="runtime_delegation_not_configured",
                message="Runtime delegation required",
            )
        upstream = self._upstream.with_forwarded_headers(
            await run_in_threadpool(
                self._delegation_headers_factory,
                project_id=project_id,
                agent_key=agent_key,
                thread_id=thread_id,
                context_hash=empty_runtime_context_hash(),
                operation="workspace-file-read",
            )
        )
        if resource in {"workspace/content", "workspace/preview"}:
            return await upstream.workspace_file(thread_id, resource, path)
        if resource == "workspace/zip":
            return await upstream.workspace_zip(thread_id)
        params = {"limit": limit}
        if resource == "workspace/tree":
            params["path"] = path
        if cursor:
            params["cursor"] = cursor
        return await upstream.workspace_json(thread_id, resource, params)

    async def read_thread_file(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        thread_id: str,
        path: str,
    ) -> BinaryPayload:
        path = clean_str(path)
        if not path or ".." in path or "\\" in path:
            raise BadRequestError(code="invalid_file_ref", message="Invalid file path")

        if not path.startswith(("/workspace/uploads/", "/workspace/outputs/")):
            raise BadRequestError(
                code="invalid_file_ref",
                message="Path must be in uploads or published outputs",
            )

        thread = await self._load_thread(
            actor=actor, project_id=project_id, thread_id=thread_id, write=False
        )
        agent_key = _require_thread_graph_id(thread)

        upstream = self._upstream
        if self._delegation_headers_factory:
            upstream = upstream.with_forwarded_headers(
                await run_in_threadpool(
                    self._delegation_headers_factory,
                    project_id=project_id,
                    agent_key=agent_key,
                    thread_id=thread_id,
                    context_hash=empty_runtime_context_hash(),
                    operation="workspace-file-read",
                )
            )

        return await upstream.read_thread_file(
            graph_id=agent_key,
            thread_id=thread_id,
            path=path,
        )

    def _assistant_belongs_project(
        self,
        *,
        project_id: str,
        assistant_id: str,
    ) -> bool:
        session_factory = self._require_session_factory()
        with session_scope(session_factory) as session:
            project_uuid = self._require_project_exists(
                session=session, project_id=project_id
            )
            repository = SqlAlchemyAssistantsRepository(session)
            item = repository.get_by_project_and_graph_id(
                project_id=project_uuid,
                graph_id=assistant_id,
            )
            if item is None or item.status != "active":
                return False
            from platform_api.modules.projects.models import ProjectRecord

            project = session.get(ProjectRecord, project_uuid)
            if (project.code or "").startswith(
                "assistant-"
            ) and assistant_id != "platform_assistant":
                return False
            catalog = SqlAlchemyRuntimeCatalogRepository(session)
            graph_ids = {
                str(graph.id)
                for graph in catalog.list_graphs(runtime_id=self._runtime_id)
                if graph.graph_key == assistant_id
            }
            return not any(
                str(policy.graph_catalog_id) in graph_ids and not policy.is_enabled
                for policy in SqlAlchemyRuntimePolicyRepository(
                    session
                ).list_graph_policies(project_id=project_uuid)
            )

    def _assert_runtime_target_allowed(
        self,
        *,
        project_id: str,
        assistant_id: str,
        thread: dict[str, Any] | None = None,
    ) -> None:
        normalized_assistant_id = clean_str(assistant_id)
        if not normalized_assistant_id:
            raise BadRequestError(
                message="assistant_id is required",
                code="assistant_id_required",
            )

        if normalized_assistant_id in {"eval_copilot", "eval_diagnosis"}:
            session_factory = self._require_session_factory()
            with session_scope(session_factory) as session:
                project_uuid = self._require_project_exists(
                    session=session, project_id=project_id
                )
                catalog = SqlAlchemyRuntimeCatalogRepository(session)
                graph_ids = {
                    str(graph.id)
                    for graph in catalog.list_graphs(runtime_id=self._runtime_id)
                    if graph.graph_key == normalized_assistant_id
                }
                disabled = any(
                    str(policy.graph_catalog_id) in graph_ids and not policy.is_enabled
                    for policy in SqlAlchemyRuntimePolicyRepository(
                        session
                    ).list_graph_policies(project_id=project_uuid)
                )
            if not disabled:
                return

        if self._assistant_belongs_project(
            project_id=project_id,
            assistant_id=normalized_assistant_id,
        ):
            return

        raise ForbiddenError(
            code="runtime_target_denied",
            message="runtime_target_denied",
        )

    async def launch_runtime_run(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        thread_id: str,
        command: dict[str, Any],
        upstream_payload: dict[str, Any],
        idempotency_key: str,
        parent_run_id: str | None = None,
        interrupt_id: str | None = None,
        scheduled_config: dict[str, Any] | None = None,
        completion_config: dict[str, Any] | None = None,
        model_resilience_snapshot: ModelResilienceSettings | None = None,
        evaluation_target: dict[str, Any] | None = None,
        graph_capabilities: Mapping[str, Any] | None = None,
    ) -> tuple[StoredRunRequest, Any]:
        """Persist submission identity; Agent Server owns execution and concurrency."""
        thread_action = (
            "approve"
            if interrupt_id
            or parent_run_id
            or "resume" in ensure_dict(upstream_payload.get("command"))
            else "comment"
        )
        thread = await self._load_thread(
            actor=actor,
            project_id=project_id,
            thread_id=thread_id,
            write=True,
            action=thread_action,
        )
        _normalize_payload(
            {
                **upstream_payload,
                "context": {
                    key: value
                    for key, value in ensure_dict(
                        upstream_payload.get("context")
                    ).items()
                    if key != "plan_execution_id"
                },
            }
        )
        if "webhook" in upstream_payload:
            raise BadRequestError(
                code="runtime_webhook_not_allowed",
                message="Platform runs use the managed completion channel",
            )
        if "version" in upstream_payload and upstream_payload["version"] not in (
            "v2",
            "v3",
        ):
            raise BadRequestError(
                code="invalid_stream_version", message="version must be v2 or v3"
            )
        agent_key = clean_str(upstream_payload.get("assistant_id"))
        if not agent_key:
            raise BadRequestError(
                code="assistant_id_required", message="assistant_id is required"
            )
        caps = (
            dict(graph_capabilities)
            if graph_capabilities is not None
            else await self._static_graph_capabilities(
                project_id=project_id,
                graph_id=agent_key,
                thread_id=thread_id,
            )
        )
        if caps.get("sync_durability") is True:
            upstream_payload = {**upstream_payload, "durability": "sync"}
        key = _normalize_idempotency_key(idempotency_key)
        actor_id = (
            clean_str(actor.user_id)
            or clean_str(actor.credential_id)
            or clean_str(actor.subject)
        )
        if not actor_id:
            raise ForbiddenError(
                code="actor_required", message="Authenticated identity required"
            )
        _execution_config(upstream_payload)
        digest = _request_digest(
            {**command, "evaluation_target_hash": evaluation_target["config_hash"]}
            if evaluation_target is not None and interrupt_id is None
            else command
        )
        factory = self._require_session_factory()

        def known_request():
            with factory() as session:
                return RunRequestsRepository(session).get(
                    project_id=project_id, thread_id=thread_id, idempotency_key=key
                )

        known = await run_in_threadpool(known_request)
        if evaluation_target is not None:
            from platform_api.modules.evaluation.targets import validate_target

            await validate_target(self, actor, project_id, evaluation_target)
            if (
                ensure_dict(thread.get("metadata")).get("agent_id")
                != evaluation_target["agent"]["id"]
                or agent_key != evaluation_target["agent"]["graph_id"]
                or any(
                    ensure_dict(upstream_payload.get("context")).get(name)
                    != evaluation_target["context"].get(name)
                    for name in (
                        "model_id",
                        "temperature",
                        "max_tokens",
                        "top_p",
                        "execution_mode",
                    )
                )
            ):
                raise ConflictError(
                    code="evaluation_target_changed",
                    message="运行会话或参数与评测目标不一致。",
                )
        next_context = dict(ensure_dict(upstream_payload.get("context")))
        if not interrupt_id:
            if "plan_execution_id" in next_context:
                raise BadRequestError(
                    code="runtime_private_state",
                    message="Execution identity is server-owned",
                )
            next_context["plan_mode"] = _runtime_context_snapshot(
                {"params": upstream_payload}
            )[1]["plan_mode"]
            config = dict(ensure_dict(upstream_payload.get("config")))
            configurable = dict(ensure_dict(config.get("configurable")))
            runtime_options = dict(ensure_dict(configurable.get("platform_runtime")))
            if "plan_mode" in runtime_options:
                runtime_options.pop("plan_mode")
                configurable["platform_runtime"] = runtime_options
                config["configurable"] = configurable
                upstream_payload = {**upstream_payload, "config": config}
            next_context["plan_execution_id"] = execution_id(project_id, thread_id, key)
            if (
                next_context.get("plan_mode") is True
                and caps.get("plan_mode") is not True
            ):
                raise BadRequestError(
                    code="plan_mode_unsupported",
                    message="Graph does not support planning",
                )
            if known is not None and not known.run_id:
                retry_upstream = await self._thread_upstream(
                    project_id=project_id, thread=thread, operation="read"
                )
                retry_state = ensure_dict(
                    await retry_upstream.get_thread_state(thread_id, {})
                )
                retry_plan = ensure_dict(retry_state.get("values")).get("runtime_plan")
                protected = (
                    retry_plan is not None
                    or _thread_metadata(thread).get("plan_bootstrap_required") is True
                    or any(
                        isinstance(value, dict)
                        and value.get("type") == "agent_plan_review"
                        for value in interrupt_entries(retry_state).values()
                    )
                )
                same_execution = isinstance(retry_plan, dict) and retry_plan.get(
                    "bound_execution_id"
                ) == known.context_snapshot.get("plan_execution_id")
                if (
                    protected
                    and known.context_snapshot.get("plan_mode") is not True
                    and not same_execution
                ):
                    raise ConflictError(
                        code="plan_execution_conflict",
                        message="Previous execution cannot bypass the current plan",
                    )
            if known is None:
                planning_upstream = await self._thread_upstream(
                    project_id=project_id, thread=thread, operation="read"
                )
                state = await planning_upstream.get_thread_state(thread_id, {})
                if any(
                    isinstance(value, dict) and value.get("type") == "agent_plan_review"
                    for value in interrupt_entries(ensure_dict(state)).values()
                ):
                    raise ConflictError(
                        code="plan_review_pending",
                        message="Resolve the active plan review first",
                    )
                private_plan = ensure_dict(ensure_dict(state).get("values")).get(
                    "runtime_plan"
                )
                if private_plan is not None and (
                    project_agent_plan(private_plan) is None
                    or private_plan.get("active") is True
                ):
                    next_context["plan_mode"] = True
                if _thread_metadata(thread).get("plan_bootstrap_required") is True:
                    if project_agent_plan(private_plan) is not None:
                        edit_upstream = await self._thread_upstream(
                            project_id=project_id,
                            thread=thread,
                            operation="thread-edit",
                        )
                        await edit_upstream.update_thread(
                            thread_id, {"metadata": {"plan_bootstrap_required": False}}
                        )
                    else:
                        next_context["plan_mode"] = True
                checkpoint_id = upstream_payload.get("checkpoint_id") or ensure_dict(
                    ensure_dict(upstream_payload.get("config")).get("configurable")
                ).get("checkpoint_id")
                if checkpoint_id:
                    historical = await planning_upstream.get_thread_state(
                        thread_id, {"checkpoint_id": checkpoint_id}
                    )
                    if (
                        ensure_dict(ensure_dict(historical).get("values")).get(
                            "runtime_plan"
                        )
                        is not None
                    ):
                        next_context["plan_mode"] = True
                if next_context.get("plan_mode") is True:
                    if scheduled_config is not None:
                        raise BadRequestError(
                            code="plan_mode_scheduled_forbidden",
                            message="Unattended runs cannot request planning",
                        )
                    capabilities = await planning_upstream.get_graph_capabilities(
                        agent_key
                    )
                    if capabilities.get("plan_mode") is not True:
                        raise BadRequestError(
                            code="plan_mode_unsupported",
                            message="Graph does not support planning",
                        )
        elif not next_context.get("plan_execution_id"):
            next_context["plan_execution_id"] = execution_id(
                project_id, thread_id, "legacy:" + str(parent_run_id)
            )
            next_context["plan_mode"] = False
        upstream_payload = {**upstream_payload, "context": next_context}
        context_hash, snapshot = _runtime_context_snapshot({"params": upstream_payload})
        factory = self._require_session_factory()

        def reserve():
            with factory.begin() as session:
                repo = RunRequestsRepository(session)
                existing = repo.get(
                    project_id=project_id, thread_id=thread_id, idempotency_key=key
                )
                if existing:
                    if (
                        existing.requested_by != actor_id
                        or existing.request_digest != digest
                    ):
                        raise ConflictError(
                            code="idempotency_key_conflict",
                            message="Key already used for a different request",
                        )
                    return existing, True, existing.origin_ref
                resilience = (
                    model_resilience_snapshot
                    or self._model_resilience_snapshot(
                        session, project_id=project_id, agent_key=agent_key
                    )
                )
                execution_config = _execution_config(upstream_payload)
                execution_config[MODEL_RESILIENCE_KEY] = resilience.model_dump(
                    mode="json"
                )
                origin_ref = str(uuid4()) if self._completion_enabled else None
                record = repo.create(
                    project_id=project_id,
                    thread_id=thread_id,
                    agent_key=agent_key,
                    requested_by=actor_id,
                    idempotency_key=key,
                    request_digest=digest,
                    context_hash=context_hash,
                    context_snapshot=snapshot,
                    config_snapshot=execution_config,
                    parent_run_id=parent_run_id,
                    interrupt_id=interrupt_id,
                    origin_ref=origin_ref,
                    submission_status="submitted",
                )
                if origin_ref is not None:
                    session.add(
                        RunCompletionOriginRecord(
                            origin_ref=origin_ref,
                            project_id=project_id,
                            thread_id=thread_id,
                            agent_key=agent_key,
                            requested_by=actor.user_id
                            if actor.principal_type == "user"
                            else None,
                            state="active",
                            runtime_id="default",
                            source_kind="submission",
                            source_id=record.id,
                        )
                    )
                session.flush()
                return record, False, origin_ref

        try:
            record, reused, origin_ref = await run_in_threadpool(reserve)
        except IntegrityError:
            record, reused, origin_ref = await run_in_threadpool(reserve)
        relation = {
            "submission_id": record.id,
            "thread_id": thread_id,
            "parent_run_id": record.parent_run_id,
            "interrupt_key": record.interrupt_id,
            "reused_submission": reused,
            "operation": "approve" if thread_action == "approve" else "run-create",
            **(
                {"maintenance_type": "conversation_offloading"}
                if record.context_snapshot.get("offload_conversation") is True
                else {}
            ),
        }
        self._emit_correlation("runtime.submission.attempt", **relation)
        await run_in_threadpool(
            self._validate_run_options,
            project_id=project_id,
            payload={"context": record.context_snapshot},
        )
        snapshot_policy = ModelResilienceSettings.model_validate(
            record.config_snapshot.get(
                MODEL_RESILIENCE_KEY,
                ModelResilienceSettings.disabled().model_dump(mode="json"),
            )
        )
        if snapshot_policy.enabled and snapshot_policy.fallback_model_id:
            await run_in_threadpool(
                self._assert_runtime_options_allowed,
                project_id=project_id,
                options={"model_id": snapshot_policy.fallback_model_id},
            )
        if record.run_id:
            self._emit_correlation(
                "runtime.submission.result",
                **relation,
                run_id=record.run_id,
                outcome="deduplicated",
            )
            return record, await self._upstream.get_thread_run(thread_id, record.run_id)

        if completion_config is not None and reused:
            # Recovery is read-only; even a record without bytes may represent an in-flight send.
            raise UpstreamServiceError(
                upstream="langgraph",
                code="run_acceptance_unknown",
                message="Run acceptance requires reconciliation",
            )

        if self._budget_preflight:
            await run_in_threadpool(self._budget_preflight, self._tenant_id, project_id)

        current_context_hash, current_snapshot = _runtime_context_snapshot(
            {"params": {"context": record.context_snapshot}}
        )
        maintenance = current_snapshot.get("offload_conversation") is True
        if maintenance:
            await self._preflight_conversation_offload(
                actor=actor,
                project_id=project_id,
                thread_id=thread_id,
                payload=upstream_payload,
                scheduled_config=scheduled_config,
                check_state=not (
                    reused and record.submission_status in {"validated", "unknown"}
                ),
            )

            def mark_validated():
                with factory.begin() as session:
                    RunRequestsRepository(session).mark(record.id, "validated")

            await run_in_threadpool(mark_validated)

        payload = dict(upstream_payload)
        from platform_api.build_info import STARTUP_MANIFEST

        payload["metadata"] = {
            **ensure_dict(payload.get("metadata")),
            "platform_build": dict(STARTUP_MANIFEST),
            **(
                {"evaluation_target": evaluation_target}
                if evaluation_target is not None
                else {}
            ),
        }
        payload.setdefault("stream_mode", list(_DEFAULT_STREAM_MODES))
        payload.setdefault("version", "v3")
        payload.setdefault("stream_resumable", True)
        payload["multitask_strategy"] = (
            "reject"
            if maintenance
            else str(upstream_payload.get("multitask_strategy") or "reject")
        )
        payload["context"] = current_snapshot
        payload["config"] = dict(record.config_snapshot)
        payload["config"].pop(MODEL_RESILIENCE_KEY, None)
        config_configurable = ensure_dict(payload["config"].get("configurable"))
        if "checkpoint_id" not in payload and "checkpoint_id" in config_configurable:
            payload["checkpoint_id"] = config_configurable["checkpoint_id"]
        if "checkpoint_ns" not in payload and "checkpoint_ns" in config_configurable:
            payload["checkpoint_ns"] = config_configurable["checkpoint_ns"]
        payload = await run_in_threadpool(
            self._attach_runtime_model_reference,
            project_id=project_id,
            payload=payload,
            actor=actor,
            thread_id=thread_id,
            thread_action=thread_action,
            model_resilience=snapshot_policy,
        )
        if completion_config is not None:
            from .background_completion import MARKER, sign_marker

            if not self._runtime_delegation_secret:
                raise ServiceUnavailableError(
                    code="runtime_delegation_not_configured",
                    message="Completion requires authenticated delegation",
                )
            # Bind the trusted marker after the new execution Context is finalized.
            completion_config = {
                MARKER: sign_marker(
                    {
                        **completion_config[MARKER]["values"],
                        "context_hash": current_context_hash,
                    },
                    self._runtime_delegation_secret,
                )
            }
        if scheduled_config is not None or completion_config is not None:
            payload["config"]["configurable"] = {
                **payload["config"].get("configurable", {}),
                **(scheduled_config or completion_config or {}),
            }
            # Public normalization removes scope aliases; restore server-owned scope.
            payload["metadata"] = {
                **ensure_dict(payload.get("metadata")),
                "project_id": project_id,
            }
        # A stable key covers timeout, response loss and API death after server commit.
        payload["idempotency_key"] = (
            "platform:"
            + hashlib.sha256(
                json.dumps([project_id, thread_id, key], separators=(",", ":")).encode()
            ).hexdigest()
        )
        upstream = self._upstream
        acceptance_mode = completion_config is not None
        if acceptance_mode:
            from platform_api.adapters.langgraph.runs_sdk_adapter import (
                LangGraphRunsSdkAdapter,
            )
            from platform_api.core.context import get_current_request_context
            from platform_api.core.security.run_acceptance import receipt_binding

            if self._delegation_headers_factory is None:
                raise ServiceUnavailableError(
                    code="runtime_delegation_not_configured",
                    message="Acceptance requires authenticated delegation",
                )
            context = get_current_request_context()
            tenant_id = context.tenant.tenant_id or "__default"
            subject = actor.user_id or actor.subject
            scope_id, credential_id = receipt_binding(
                tenant_id,
                project_id,
                subject,
                actor.credential_id
                if actor.principal_type == "service_account"
                else None,
            )
            body_bytes = LangGraphRunsSdkAdapter.acceptance_body(payload)
            upstream_digest = "sha256:" + hashlib.sha256(body_bytes).hexdigest()
            grant = {
                "scope_id": scope_id,
                "credential_id": credential_id,
                "operation": "create",
                "thread_id": str(UUID(thread_id)),
                "key_sha256": hashlib.sha256(
                    payload["idempotency_key"].encode()
                ).hexdigest(),
                "request_digest": upstream_digest,
            }
            auth_snapshot = {}
            forwarded = await run_in_threadpool(
                self._delegation_headers_factory,
                project_id=project_id,
                agent_key=agent_key,
                thread_id=thread_id,
                context_hash=current_context_hash,
                origin_ref=origin_ref,
                run_acceptance=grant,
                auth_snapshot=auth_snapshot,
            )

            def bind_acceptance():
                with factory.begin() as session:
                    return RunRequestsRepository(session).bind_acceptance(
                        record.id,
                        upstream_idempotency_key=payload["idempotency_key"],
                        upstream_body=body_bytes,
                        upstream_request_digest=upstream_digest,
                        upstream_receipt_scope_id=scope_id,
                        upstream_receipt_credential_id=credential_id,
                        upstream_auth_snapshot=auth_snapshot,
                    )

            record = await run_in_threadpool(bind_acceptance)
            upstream = upstream.with_forwarded_headers(forwarded)
        elif self._delegation_headers_factory is not None and hasattr(
            upstream, "with_forwarded_headers"
        ):
            upstream = upstream.with_forwarded_headers(
                await run_in_threadpool(
                    self._delegation_headers_factory,
                    project_id=project_id,
                    agent_key=agent_key,
                    thread_id=thread_id,
                    context_hash=current_context_hash,
                    origin_ref=origin_ref,
                )
            )

        def mark(status, run_id=None):
            with factory.begin() as session:
                RunRequestsRepository(session).mark(record.id, status, run_id)

        try:
            if (
                scheduled_config is None
                and completion_config is None
                and not maintenance
            ):
                await self._touch_thread(project_id, thread)
            if acceptance_mode:
                from platform_api.modules.runtime_gateway.application.run_acceptance import (
                    validate_receipt,
                )

                result = await upstream.create_run_with_acceptance(
                    thread_id,
                    record.upstream_body,
                    record.upstream_idempotency_key,
                    record.upstream_request_digest,
                )
                receipt_result = validate_receipt(
                    result,
                    thread_id,
                    record.upstream_idempotency_key,
                    record.upstream_request_digest,
                )
                if receipt_result == "definitively_not_accepted":
                    await run_in_threadpool(mark, "rejected")
                    return record, result
                if receipt_result != "accepted":
                    raise UpstreamServiceError(
                        upstream="langgraph",
                        code="run_acceptance_unknown",
                        message="Run acceptance remains unknown",
                    )
            else:
                result = await upstream.create_thread_run(thread_id, payload)
            run_id = _run_id_from_command_result(result)
            if not run_id:
                raise UpstreamServiceError(
                    code="protocol_run_id_missing",
                    message="Run creation response did not include run_id",
                    upstream="langgraph",
                )
        except PlatformApiError as exc:
            source_status = (
                exc.upstream_status_code
                if isinstance(exc, UpstreamServiceError)
                and exc.upstream_status_code is not None
                else exc.status_code
            )
            outcome = (
                "rejected"
                if not acceptance_mode and 400 <= source_status < 500
                else "unknown"
            )
            self._emit_correlation(
                "runtime.submission.result", **relation, outcome=outcome
            )
            await run_in_threadpool(mark, outcome)
            raise
        except Exception:
            self._emit_correlation(
                "runtime.submission.result", **relation, outcome="unknown"
            )
            await run_in_threadpool(mark, "unknown")
            raise
        self._emit_correlation(
            "runtime.submission.result",
            **relation,
            run_id=run_id,
            outcome="accepted",
        )
        await run_in_threadpool(mark, "accepted", run_id)
        return record, result

    async def get_info(self, *, actor: ActorContext, project_id: str) -> dict[str, Any]:
        await run_in_threadpool(
            self._prepare_project_scope, actor=actor, project_id=project_id, write=False
        )
        return await self._upstream.get_info()

    def suggestions_config(self) -> dict[str, Any]:
        return {
            "enabled": self._suggestions_enabled,
            "max_suggestions": self._suggestions_max,
        }

    async def generate_thread_suggestions(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        thread_id: str,
        messages: list[dict[str, Any]],
        n: int,
        model_id: str | None = None,
    ) -> dict[str, Any]:
        if type(n) is not int or not 1 <= n <= self._suggestions_max:
            raise BadRequestError(
                code="invalid_suggestions_count",
                message=f"n must be between 1 and {self._suggestions_max}",
            )
        if (
            not isinstance(messages, list)
            or not 1 <= len(messages) <= _SUGGESTION_MAX_MESSAGES
        ):
            raise BadRequestError(
                code="invalid_suggestions_messages",
                message="messages must contain 1 to 6 items",
            )
        normalized: list[dict[str, str]] = []
        total_chars = 0
        for item in messages:
            if not isinstance(item, dict) or set(item) != {"role", "content"}:
                raise BadRequestError(
                    code="invalid_suggestions_message",
                    message="Each suggestion message must contain role and content",
                )
            role = clean_str(item.get("role"))
            content = item.get("content")
            if role not in _SUGGESTION_ROLES or not isinstance(content, str):
                raise BadRequestError(
                    code="invalid_suggestions_message",
                    message="Suggestion messages must use user or assistant roles",
                )
            content = content.strip()
            if not content or len(content) > _SUGGESTION_MAX_MESSAGE_CHARS:
                raise BadRequestError(
                    code="invalid_suggestions_message",
                    message="Suggestion message content must be 1 to 4000 characters",
                )
            total_chars += len(content)
            normalized.append({"role": role, "content": content})
        if total_chars > _SUGGESTION_MAX_TOTAL_CHARS:
            raise BadRequestError(
                code="suggestions_payload_too_large",
                message="Suggestion messages exceed the total character limit",
            )

        thread = await self._load_thread(
            actor=actor,
            project_id=project_id,
            thread_id=thread_id,
            write=False,
            action="read",
        )
        graph_id = _thread_graph_id(thread)
        if not graph_id:
            raise BadRequestError(
                code="graph_id_required", message="Thread graph is missing"
            )
        await run_in_threadpool(
            self._assert_runtime_target_allowed,
            project_id=project_id,
            assistant_id=graph_id,
            thread=thread,
        )
        if not self._suggestions_enabled:
            return {"suggestions": []}

        payload: dict[str, Any] = {
            "assistant_id": graph_id,
            "messages": normalized,
            "n": n,
            "context": {"model_id": clean_str(model_id)} if clean_str(model_id) else {},
            "config": {},
            "timeout_seconds": self._suggestions_timeout_seconds,
        }
        payload = await run_in_threadpool(
            self._inject_project_default_model,
            project_id=project_id,
            payload=payload,
        )
        await run_in_threadpool(
            self._validate_run_options, project_id=project_id, payload=payload
        )
        context_hash, _ = _runtime_context_snapshot({"params": payload})
        payload = await run_in_threadpool(
            self._attach_runtime_model_reference,
            project_id=project_id,
            actor=actor,
            thread_id=thread_id,
            thread_action="comment",
            model_resilience=ModelResilienceSettings.disabled(),
            payload=payload,
        )
        upstream = await self._thread_upstream(
            project_id=project_id,
            thread=thread,
            operation="suggestions-generate",
            context_hash=context_hash,
        )
        try:
            result = await upstream.generate_suggestions(thread_id, payload)
        except PlatformApiError as exc:
            source_status = (
                getattr(exc, "upstream_status_code", None) or exc.status_code
            )
            if source_status < 500:
                raise
            self._emit_correlation(
                "runtime.suggestions.result",
                thread_id=thread_id,
                graph_id=graph_id,
                outcome="degraded",
                reason="upstream_failure",
                suggestion_count=0,
            )
            return {"suggestions": []}
        if not isinstance(result, dict) or not isinstance(
            result.get("suggestions"), list
        ):
            suggestions: list[str] = []
        else:
            suggestions = []
            seen: set[str] = set()
            for item in result["suggestions"]:
                if not isinstance(item, str):
                    continue
                item = " ".join(item.split())
                if not item or len(item) > _SUGGESTION_MAX_CHARS or item in seen:
                    continue
                seen.add(item)
                suggestions.append(item)
                if len(suggestions) >= self._suggestions_max:
                    break
        self._emit_correlation(
            "runtime.suggestions.result",
            thread_id=thread_id,
            graph_id=graph_id,
            outcome="completed",
            suggestion_count=len(suggestions),
        )
        return {"suggestions": suggestions[:n]}

    async def search_graphs(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        payload: dict[str, Any] | None,
    ) -> Any:
        await run_in_threadpool(
            self._prepare_project_scope, actor=actor, project_id=project_id, write=False
        )
        return await self._upstream.search_graphs(_normalize_payload(payload))

    async def count_graphs(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        payload: dict[str, Any] | None,
    ) -> Any:
        await run_in_threadpool(
            self._prepare_project_scope, actor=actor, project_id=project_id, write=False
        )
        return await self._upstream.count_graphs(_normalize_payload(payload))

    async def create_thread(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        payload: dict[str, Any] | None,
        reserved_thread_id: str | None = None,
    ) -> Any:
        raw = _normalize_payload(payload)
        opt_in = raw.pop("auto_title", False)
        if not isinstance(opt_in, bool):
            raise BadRequestError(
                code="invalid_auto_title", message="auto_title must be a boolean"
            )
        await run_in_threadpool(
            self._prepare_project_scope, actor=actor, project_id=project_id, write=True
        )
        next_payload = self._inject_project_metadata(project_id=project_id, payload=raw)
        next_payload.pop("ttl", None)
        next_payload["retention"] = {"mode": "idle", "ttl_minutes": 30 * 24 * 60}
        metadata = thread_access.initial_metadata(
            actor, dict(ensure_dict(next_payload.get("metadata")))
        )
        metadata["tenant_id"] = self._tenant_id
        if (
            opt_in
            and self._automatic_titles_enabled()
            and not raw.get("supersteps")
            and not metadata.get("forked_from")
            and raw.get("graph_id") != "platform_assistant"
            and raw.get("assistant_id") != "platform_assistant"
        ):
            initial_title = text_content(metadata.get("title"))[:80] or "新对话"
            metadata.update({"title": initial_title, TITLE_SEED_KEY: initial_title})
        policy = metadata.get(_ACCESS_POLICY_KEY)
        if policy == "full_access":
            thread_access.require_action(actor, project_id, metadata, "full_access")
        if policy in _ACCESS_POLICIES:
            metadata[_ACCESS_POLICY_KEY] = policy
        next_payload["metadata"] = {
            key: value
            for key, value in metadata.items()
            if key not in thread_access.ACL_KEYS
        }
        next_payload["thread_id"] = reserved_thread_id or str(uuid4())
        if "evaluation_grants" in metadata:
            from platform_api.modules.evaluation.workbench_grants import (
                bind_execution_thread,
            )

            await run_in_threadpool(
                bind_execution_thread,
                self._require_session_factory(),
                project_id,
                metadata["evaluation_grants"],
                next_payload["thread_id"],
                metadata.get("agent_id"),
                clean_str(raw.get("graph_id")) or metadata.get("graph_id"),
            )
        from platform_api.modules.knowledge.service import get_project_metadata

        project_name, _ = await run_in_threadpool(
            get_project_metadata, self._session_factory, project_id
        )
        binding = build_knowledge_binding(
            self._knowledge_mcp_bindings,
            self._tenant_id,
            project_id,
            next_payload["thread_id"],
            knowledge_secret=self._knowledge_secret,
            gateway_url=self._knowledge_gateway_url,
            project_name=project_name,
        )
        if binding:
            managed = ensure_dict(
                next_payload["metadata"].get("runtime_resource_bindings")
            )
            next_payload["metadata"]["runtime_resource_bindings"] = {
                **managed,
                "schema": "runtime-resource-bindings/v1",
                **binding,
            }
        next_payload["if_exists"] = "raise"
        next_payload = _promote_thread_graph_id(next_payload)
        upstream = self._upstream
        if self._delegation_headers_factory:
            headers = await run_in_threadpool(
                self._delegation_headers_factory,
                project_id=project_id,
                agent_key=clean_str(next_payload.get("graph_id")) or "",
                thread_id=next_payload["thread_id"],
                context_hash=empty_runtime_context_hash(),
                operation="thread-create",
            )
            upstream = upstream.with_forwarded_headers(headers)
        try:
            access = await run_in_threadpool(
                thread_access.register,
                self._require_session_factory(),
                thread_id=next_payload["thread_id"],
                project_id=project_id,
                actor=actor,
            )
        except IntegrityError:
            if not reserved_thread_id:
                raise
            access = await run_in_threadpool(
                thread_access.get, self._require_session_factory(), reserved_thread_id
            )
            thread_access.require_action(actor, project_id, access, "comment")
            if not await run_in_threadpool(
                thread_access.pending_actor,
                self._require_session_factory(),
                thread_id=reserved_thread_id,
                project_id=project_id,
                actor=actor,
            ):
                return await self.get_thread(
                    actor=actor, project_id=project_id, thread_id=reserved_thread_id
                )
        if reserved_thread_id:
            next_payload["if_exists"] = "do_nothing"
        try:
            thread = await upstream.create_thread(next_payload)
        except UpstreamServiceError as exc:
            source_status = (
                exc.upstream_status_code
                if exc.upstream_status_code is not None
                else exc.status_code
            )
            definite_rejection = 400 <= source_status < 500
            if reserved_thread_id and source_status in {403, 409}:
                # Another authorized request may have finished this reservation.
                try:
                    thread = await self.get_thread(
                        actor=actor, project_id=project_id, thread_id=reserved_thread_id
                    )
                except PlatformApiError:
                    pass
                else:
                    await self._mark_thread_provisioned(reserved_thread_id)
                    return thread
            if definite_rejection:
                try:
                    await run_in_threadpool(
                        thread_access.remove_pending,
                        self._require_session_factory(),
                        project_id=project_id,
                        thread_id=next_payload["thread_id"],
                    )
                except Exception as cleanup_error:
                    raise self._thread_reconcile_error(
                        next_payload["thread_id"]
                    ) from cleanup_error
            else:
                exc.extra.update(
                    self._thread_reconcile_error(next_payload["thread_id"]).extra
                )
            if (
                not definite_rejection
                and self._delegation_headers_factory
                and hasattr(self._upstream, "with_forwarded_headers")
            ):
                try:
                    reconcile = self._upstream.with_forwarded_headers(
                        await run_in_threadpool(
                            self._delegation_headers_factory,
                            project_id=project_id,
                            agent_key=clean_str(next_payload.get("graph_id")) or "",
                            thread_id=next_payload["thread_id"],
                            context_hash=empty_runtime_context_hash(),
                            operation="thread-reconcile",
                        )
                    )
                    thread = await reconcile.get_thread(next_payload["thread_id"])
                except UpstreamServiceError as probe_error:
                    if (
                        probe_error.upstream_status_code
                        if probe_error.upstream_status_code is not None
                        else probe_error.status_code
                    ) != 404:
                        raise exc from probe_error
                except Exception:
                    raise exc from None
                else:
                    if thread.get("thread_id") == next_payload["thread_id"]:
                        self._assert_thread_project_scope(
                            project_id=project_id, thread=thread
                        )
                        await self._mark_thread_provisioned(next_payload["thread_id"])
                        return self._thread_with_access(
                            actor, project_id, thread, access
                        )
            raise
        if thread.get("thread_id") != next_payload["thread_id"]:
            raise PlatformApiError(
                code="invalid_created_thread_id",
                status_code=502,
                message="Runtime did not preserve the requested Thread identity",
            )
        await self._mark_thread_provisioned(next_payload["thread_id"])
        return self._thread_with_access(actor, project_id, thread, access)

    @staticmethod
    def _thread_reconcile_error(thread_id: str) -> PlatformApiError:
        return PlatformApiError(
            code="thread_provisioning_unconfirmed",
            status_code=503,
            message="Thread provisioning is unconfirmed; reconcile before retrying",
            extra={
                "thread_id": thread_id,
                "reconcile_path": f"/api/langgraph/threads/{thread_id}/reconcile",
            },
        )

    async def _mark_thread_provisioned(self, thread_id: str) -> None:
        try:
            confirmed = await run_in_threadpool(
                thread_access.mark_provisioned,
                self._require_session_factory(),
                thread_id,
            )
        except Exception as error:
            raise self._thread_reconcile_error(thread_id) from error
        if not confirmed:
            raise self._thread_reconcile_error(thread_id)

    async def reconcile_pending_thread(
        self, *, actor: ActorContext, project_id: str, thread_id: str
    ) -> dict[str, Any]:
        await run_in_threadpool(
            self._prepare_project_scope, actor=actor, project_id=project_id, write=False
        )
        if not await run_in_threadpool(
            thread_access.pending_actor,
            self._require_session_factory(),
            thread_id=thread_id,
            project_id=project_id,
            actor=actor,
        ):
            raise ForbiddenError(
                code="thread_action_denied", message="Thread is unavailable"
            )
        if not self._delegation_headers_factory:
            raise ServiceUnavailableError(
                code="runtime_delegation_not_configured",
                message="Runtime delegation is not configured",
            )
        upstream = self._upstream.with_forwarded_headers(
            await run_in_threadpool(
                self._delegation_headers_factory,
                project_id=project_id,
                agent_key="",
                thread_id=thread_id,
                context_hash=empty_runtime_context_hash(),
                operation="thread-reconcile",
            )
        )
        try:
            thread = await upstream.get_thread(thread_id)
        except UpstreamServiceError as exc:
            if (
                exc.upstream_status_code
                if exc.upstream_status_code is not None
                else exc.status_code
            ) == 404:
                return {"thread_id": thread_id, "status": "pending"}
            raise
        if thread.get("thread_id") != thread_id:
            raise PlatformApiError(
                code="invalid_reconciled_thread_id",
                status_code=502,
                message="Runtime returned a different Thread identity",
            )
        self._assert_thread_project_scope(project_id=project_id, thread=thread)
        await self._mark_thread_provisioned(thread_id)
        access = await run_in_threadpool(
            thread_access.get, self._require_session_factory(), thread_id
        )
        return {
            "thread_id": thread_id,
            "status": "ready",
            "thread": self._thread_with_access(actor, project_id, thread, access),
        }

    async def _visible_threads(
        self, *, actor: ActorContext, project_id: str, payload: dict
    ) -> list[dict]:
        records = await run_in_threadpool(
            thread_access.visible_records,
            self._require_session_factory(),
            actor=actor,
            project_id=project_id,
        )
        requested_ids = payload.get("ids")
        from platform_api.modules.evaluation.workbench_grants import (
            assistant_thread_ids,
        )

        assistant_ids = await run_in_threadpool(
            assistant_thread_ids, self._require_session_factory(), project_id
        )
        ids = [
            thread_id
            for thread_id in records
            if thread_id not in assistant_ids
            and (requested_ids is None or thread_id in requested_ids)
        ]
        metadata = {
            key: value
            for key, value in ensure_dict(payload.get("metadata")).items()
            if key not in thread_access.ACL_KEYS
        }
        metadata["project_id"] = project_id
        query = {
            key: value
            for key, value in payload.items()
            if key not in {"limit", "offset", "select", "extract", "ids", "metadata"}
        }
        rows: list[dict] = []
        # ponytail: materialize authorized IDs for exact filtered counts; add a local searchable history index if project history becomes large.
        for start in range(0, len(ids), 100):
            batch_ids = ids[start : start + 100]
            for thread_id in batch_ids:
                access = records[thread_id]
                if (
                    thread_access.is_manager(actor, project_id)
                    and not thread_access.is_owner(actor, access)
                    and access.get("visibility") == "private"
                ):
                    await run_in_threadpool(
                        thread_access.audit_takeover_access,
                        self._require_session_factory(),
                        actor=actor,
                        project_id=project_id,
                        thread_id=thread_id,
                    )
            batch = await self._upstream.search_threads(
                {
                    **query,
                    "metadata": metadata,
                    "ids": batch_ids,
                    "limit": 100,
                    "offset": 0,
                }
            )
            if not isinstance(batch, list):
                raise PlatformApiError(
                    code="invalid_thread_search",
                    status_code=502,
                    message="Invalid Thread search response",
                )
            for row in batch:
                thread_id = row.get("thread_id")
                if thread_id not in batch_ids:
                    raise ForbiddenError(
                        code="thread_search_scope_denied",
                        message="Runtime returned an unexpected Thread",
                    )
                self._assert_thread_project_scope(project_id=project_id, thread=row)
                if _thread_graph_id(row) == "platform_assistant":
                    if self._assistant_access_validator is None:
                        continue
                    try:
                        await run_in_threadpool(
                            self._assistant_access_validator,
                            actor,
                            project_id,
                            thread_id,
                            records[thread_id],
                        )
                    except ForbiddenError:
                        continue
                row.pop("values", None)
                rows.append(
                    self._thread_with_access(actor, project_id, row, records[thread_id])
                )
        return rows

    async def search_threads(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        payload: dict[str, Any] | None,
    ) -> Any:
        await run_in_threadpool(
            self._prepare_project_scope, actor=actor, project_id=project_id, write=False
        )
        next_payload = self._inject_project_metadata(
            project_id=project_id, payload=payload
        )
        limit, offset = next_payload.get("limit", 20), next_payload.get("offset", 0)
        sort_by, order = (
            next_payload.get("sort_by", "updated_at"),
            next_payload.get("sort_order", "desc"),
        )
        if (
            type(limit) is not int
            or not 1 <= limit <= 100
            or type(offset) is not int
            or not 0 <= offset <= 10_000
        ):
            raise BadRequestError(
                code="invalid_thread_page",
                message="Thread limit must be 1–100 and offset 0–10000",
            )
        if sort_by not in {"created_at", "updated_at", "thread_id"} or order not in {
            "asc",
            "desc",
        }:
            raise BadRequestError(
                code="invalid_thread_sort", message="Unsupported Thread sort"
            )
        selected = next_payload.pop("select", None)
        next_payload.pop("extract", None)
        rows = await self._visible_threads(
            actor=actor, project_id=project_id, payload=next_payload
        )
        rows.sort(
            key=lambda row: (
                str(row.get(sort_by) or ""),
                str(row.get("thread_id") or ""),
            ),
            reverse=order == "desc",
        )
        page = rows[offset : offset + limit]
        return (
            [
                {key: value for key, value in row.items() if key in selected}
                for row in page
            ]
            if isinstance(selected, list) and selected
            else page
        )

    async def count_threads(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        payload: dict[str, Any] | None,
    ) -> Any:
        await run_in_threadpool(
            self._prepare_project_scope, actor=actor, project_id=project_id, write=False
        )
        next_payload = self._inject_project_metadata(
            project_id=project_id, payload=payload
        )
        rows = await self._visible_threads(
            actor=actor, project_id=project_id, payload=next_payload
        )
        return {"count": len(rows)}

    async def get_thread(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        thread_id: str,
    ) -> dict[str, Any]:
        return await self._load_thread(
            actor=actor,
            project_id=project_id,
            thread_id=thread_id,
            write=False,
        )

    async def delete_thread(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        thread_id: str,
    ) -> Any:
        thread = await self._load_thread(
            actor=actor,
            project_id=project_id,
            thread_id=thread_id,
            write=True,
            action="delete",
        )
        upstream = await self._thread_upstream(
            project_id=project_id, thread=thread, operation="thread-delete"
        )
        result = await upstream.delete_thread(thread_id)
        await run_in_threadpool(
            thread_access.remove,
            self._require_session_factory(),
            actor=actor,
            project_id=project_id,
            thread_id=thread_id,
        )
        return result

    async def record_thread_activity(self, *, actor, project_id, thread_id):
        thread = await self._load_thread(
            actor=actor, project_id=project_id, thread_id=thread_id, write=False
        )
        return await self._touch_thread(project_id, thread)

    async def _touch_thread(self, project_id, thread):
        upstream = await self._thread_upstream(
            project_id=project_id, thread=thread, operation="thread-touch"
        )
        return await upstream.touch_thread(thread["thread_id"])

    async def fork_thread(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        thread_id: str,
        checkpoint_id: str,
        title: str | None,
    ) -> dict[str, Any]:
        checkpoint_id = clean_str(checkpoint_id)
        if not checkpoint_id:
            raise BadRequestError(
                code="invalid_checkpoint_id",
                message="checkpoint_id must be a non-empty string",
            )
        source = await self._load_thread(
            actor=actor, project_id=project_id, thread_id=thread_id, write=True
        )
        graph_id = _thread_graph_id(source)
        if graph_id == "platform_assistant":
            raise ForbiddenError(
                code="assistant_fork_denied",
                message="助手历史与资料授权绑定，请新建助手会话。",
            )
        from platform_api.modules.evaluation.workbench_grants import (
            assistant_thread_ids,
        )

        controlled = await run_in_threadpool(
            assistant_thread_ids, self._require_session_factory(), project_id
        )
        if graph_id == "evaluation_assistant" or thread_id in controlled:
            raise ForbiddenError(
                code="evaluation_fork_denied",
                message="评测助手资料只能在对应工作项内修订，不能复制为普通会话。",
            )
        if not graph_id:
            raise BadRequestError(
                code="graph_id_required", message="Thread graph is missing"
            )
        state = await self._upstream.get_thread_state(
            thread_id, {"checkpoint_id": checkpoint_id}
        )
        values = ensure_dict(ensure_dict(state).get("values"))
        if not values:
            raise PlatformApiError(
                code="runtime_invalid_checkpoint_state",
                status_code=502,
                message="Runtime returned no checkpoint state",
            )
        metadata: dict[str, Any] = {
            "project_id": project_id,
            "graph_id": graph_id,
            _ACCESS_POLICY_KEY: _thread_access_policy(source),
            "forked_from": {"thread_id": thread_id, "checkpoint_id": checkpoint_id},
        }
        source_metadata = _thread_metadata(source)
        if (
            source_metadata.get("plan_bootstrap_required") is True
            or isinstance(values.get("runtime_plan"), dict)
            or any(
                isinstance(item, dict) and item.get("type") == "agent_plan_review"
                for item in interrupt_entries(ensure_dict(state)).values()
            )
        ):
            metadata["plan_bootstrap_required"] = True
        values = {
            key: value
            for key, value in values.items()
            if key not in PRIVATE_RUNTIME_STATE_KEYS
        }
        if agent_id := clean_str(source_metadata.get("agent_id")):
            metadata["agent_id"] = agent_id
        if title := clean_str(title):
            metadata["title"] = title
        if not thread_access.is_owner(actor, source_metadata):
            metadata[_ACCESS_POLICY_KEY] = "review"
        target = await self.create_thread(
            actor=actor,
            project_id=project_id,
            payload={
                "metadata": {
                    key: value
                    for key, value in metadata.items()
                    if key != "plan_bootstrap_required"
                },
                "graph_id": graph_id,
            },
        )
        target_id = clean_str(ensure_dict(target).get("thread_id"))
        if not target_id:
            raise PlatformApiError(
                code="runtime_invalid_fork_thread",
                status_code=502,
                message="Runtime returned no fork thread ID",
            )
        target_upstream = await self._thread_upstream(
            project_id=project_id, thread=target, operation="thread-edit"
        )
        try:
            if metadata.get("plan_bootstrap_required") is True:
                await target_upstream.update_thread(
                    target_id, {"metadata": {"plan_bootstrap_required": True}}
                )
            await target_upstream.update_thread_state(target_id, {"values": values})
        except Exception:
            try:
                delete_upstream = await self._thread_upstream(
                    project_id=project_id, thread=target, operation="thread-delete"
                )
                await delete_upstream.delete_thread(target_id)
                await run_in_threadpool(
                    thread_access.remove,
                    self._require_session_factory(),
                    actor=actor,
                    project_id=project_id,
                    thread_id=target_id,
                )
            except Exception:
                pass
            raise

        if self._delegation_headers_factory:
            try:
                fork_upstream = self._upstream.with_forwarded_headers(
                    await run_in_threadpool(
                        self._delegation_headers_factory,
                        project_id=project_id,
                        agent_key=graph_id,
                        thread_id=target_id,
                        context_hash=empty_runtime_context_hash(),
                        operation="workspace-fork",
                    )
                )
                if hasattr(fork_upstream, "fork_thread_workspace"):
                    await fork_upstream.fork_thread_workspace(
                        target_thread_id=target_id, source_thread_id=thread_id
                    )
            except Exception:
                pass

        return ensure_dict(target)

    async def update_thread_access_policy(
        self, *, actor: ActorContext, project_id: str, thread_id: str, policy: str
    ) -> dict[str, str]:
        if not isinstance(policy, str) or policy not in _ACCESS_POLICIES:
            raise BadRequestError(
                code="invalid_access_policy",
                message="access_policy must be review, workspace_write or full_access",
            )
        thread = await self._load_thread(
            actor=actor, project_id=project_id, thread_id=thread_id, write=True
        )
        metadata = _thread_metadata(thread)
        thread_access.require_action(
            actor,
            project_id,
            metadata,
            "full_access" if policy == "full_access" else "share",
        )
        upstream = await self._thread_upstream(
            project_id=project_id, thread=thread, operation="thread-edit"
        )
        await upstream.update_thread(
            thread_id, {"metadata": {_ACCESS_POLICY_KEY: policy}}
        )
        return {"thread_id": thread_id, _ACCESS_POLICY_KEY: policy}

    async def share_thread(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        thread_id: str,
        user_id: str | None,
        actions: list[str],
    ) -> dict:
        await self._load_thread(
            actor=actor,
            project_id=project_id,
            thread_id=thread_id,
            write=False,
            action="share",
        )
        access = await run_in_threadpool(
            thread_access.share,
            self._require_session_factory(),
            actor=actor,
            project_id=project_id,
            thread_id=thread_id,
            user_id=user_id,
            actions=actions,
        )
        return {
            "thread_id": thread_id,
            "visibility": access["visibility"],
            "shared_actions": access["shared_actions"],
            "project_actions": access["project_actions"],
        }

    async def takeover_thread(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        thread_id: str,
        category: str,
        reason: str,
        reference: str,
        duration_minutes: int,
    ) -> dict:
        if not thread_access.is_manager(actor, project_id):
            self._authorize(actor=actor, project_id=project_id, write=False)
            raise ForbiddenError(
                code="thread_takeover_denied",
                message="Administrator permission required",
            )

        # Validate the object without reading its private contents before granting access.
        def grant():
            with session_scope(self._require_session_factory()) as session:
                self._require_project_exists(session=session, project_id=project_id)
            return thread_access.takeover(
                self._require_session_factory(),
                actor=actor,
                project_id=project_id,
                thread_id=thread_id,
                category=category,
                reason=reason,
                reference=reference,
                duration_minutes=duration_minutes,
            )

        return await run_in_threadpool(grant)

    async def end_thread_takeover(
        self, *, actor: ActorContext, project_id: str, thread_id: str
    ) -> dict:
        if not thread_access.is_manager(actor, project_id):
            self._authorize(actor=actor, project_id=project_id, write=False)
            raise ForbiddenError(
                code="thread_takeover_denied",
                message="Administrator permission required",
            )
        return await run_in_threadpool(
            thread_access.end_takeover,
            self._require_session_factory(),
            actor=actor,
            project_id=project_id,
            thread_id=thread_id,
        )

    async def update_thread(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        thread_id: str,
        metadata_updates: dict[str, Any],
    ) -> dict[str, Any]:
        try:
            reject_private_runtime_state(metadata_updates)
        except ValueError as exc:
            raise BadRequestError(
                code="invalid_runtime_payload", message=str(exc)
            ) from exc
        thread = await self._load_thread(
            actor=actor, project_id=project_id, thread_id=thread_id, write=True
        )
        metadata = _thread_metadata(thread)
        updated_fields: dict[str, Any] = {}
        for key in ("title", "preview"):
            if key in metadata_updates:
                val = metadata_updates[key]
                if val is not None and not isinstance(val, str):
                    raise BadRequestError(
                        code="invalid_metadata", message=f"{key} must be a string"
                    )
                metadata[key] = val
                updated_fields[key] = val
        if not updated_fields:
            raise BadRequestError(
                code="invalid_metadata", message="No supported metadata fields provided"
            )
        if "title" in updated_fields:
            updated_fields[TITLE_SEED_KEY] = None
            metadata[TITLE_SEED_KEY] = None
        upstream = await self._thread_upstream(
            project_id=project_id, thread=thread, operation="thread-edit"
        )
        saved = await upstream.update_thread(thread_id, {"metadata": updated_fields})
        if isinstance(saved, dict) and isinstance(saved.get("metadata"), dict):
            metadata.update(saved["metadata"])
        return {"thread_id": thread_id, "metadata": public_title_metadata(metadata)}

    async def summarize_thread_title(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        thread_id: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        try:
            request = TitleRequest.model_validate(payload or {})
        except ValidationError as exc:
            raise BadRequestError(
                code="invalid_title_payload", message="Invalid title request"
            ) from exc
        if request.mode == "auto":
            parse_uuid(request.run_id, code="invalid_run_id")
        thread = await self._load_thread(
            actor=actor,
            project_id=project_id,
            thread_id=thread_id,
            write=True,
            action="comment",
        )
        metadata = _thread_metadata(thread)
        thread_access.require_action(actor, project_id, metadata, "edit")
        auto = request.mode == "auto"
        if auto:
            reason = self._title_eligibility(thread)
            if reason:
                return self._title_result(thread_id, metadata, "skipped", reason)
        if request.messages is not None:
            messages, files, reason = conversation_materials(
                [item.model_dump() for item in request.messages], first_round=False
            )
        else:
            read_upstream = await self._thread_upstream(
                project_id=project_id, thread=thread, operation="read"
            )
            try:
                if auto:
                    reason = await self._check_title_run(
                        read_upstream, thread, thread_id, request.run_id
                    )
                    if reason:
                        return self._title_result(
                            thread_id, metadata, "skipped", reason
                        )
                state = await read_upstream.get_thread_state(thread_id)
            except PlatformApiError as exc:
                status = getattr(exc, "upstream_status_code", None) or exc.status_code
                if status < 500:
                    raise
                return self._title_result(
                    thread_id, metadata, "skipped", "materials_missing"
                )
            if auto and (_interrupt_ids(state) or ensure_dict(state).get("next")):
                return self._title_result(
                    thread_id, metadata, "skipped", "run_not_ready"
                )
            messages, files, reason = conversation_materials(
                ensure_dict(ensure_dict(state).get("values")).get("messages"),
                first_round=auto,
            )
        if reason:
            return self._title_result(thread_id, metadata, "skipped", reason)
        graph_id = _thread_graph_id(thread)
        if not graph_id:
            raise BadRequestError(
                code="graph_id_required", message="Thread graph is missing"
            )
        upstream_payload = {
            "assistant_id": graph_id,
            "messages": messages,
            "files": files,
            "timeout_seconds": self._title_timeout_seconds,
            "context": {},
            "config": {},
        }
        upstream_payload = await run_in_threadpool(
            self._inject_project_default_model,
            project_id=project_id,
            payload=upstream_payload,
        )
        await run_in_threadpool(
            self._validate_run_options, project_id=project_id, payload=upstream_payload
        )
        context_hash, _ = _runtime_context_snapshot({"params": upstream_payload})
        upstream_payload = await run_in_threadpool(
            self._attach_runtime_model_reference,
            project_id=project_id,
            actor=actor,
            thread_id=thread_id,
            thread_action="comment",
            model_resilience=ModelResilienceSettings.disabled(),
            payload=upstream_payload,
        )
        title_upstream = await self._thread_upstream(
            project_id=project_id,
            thread=thread,
            operation="title-generate",
            context_hash=context_hash,
        )
        try:
            summary_result = await title_upstream.summarize_thread_title(
                thread_id, upstream_payload
            )
        except PlatformApiError as exc:
            if (
                getattr(exc, "upstream_status_code", None) or exc.status_code
            ) < 500 or exc.code == "runtime_delegation_rejected":
                raise
            summary_result = {
                "thread_id": thread_id,
                "title": None,
                "outcome": "degraded",
                "reason": "provider_failure",
            }
        try:
            summary_result = TitleGenerationResult.model_validate(
                summary_result
            ).model_dump()
            if summary_result["thread_id"] != thread_id:
                raise ValueError("title thread mismatch")
        except (ValidationError, ValueError) as exc:
            raise PlatformApiError(
                code="invalid_title_response",
                status_code=502,
                message="Invalid title response",
            ) from exc
        current = await self._load_thread(
            actor=actor,
            project_id=project_id,
            thread_id=thread_id,
            write=True,
            action="comment",
        )
        current_metadata = _thread_metadata(current)
        thread_access.require_action(actor, project_id, current_metadata, "edit")
        if auto:
            reason = self._title_eligibility(current)
            if not reason:
                read_upstream = await self._thread_upstream(
                    project_id=project_id, thread=current, operation="read"
                )
                reason = await self._check_title_run(
                    read_upstream, current, thread_id, request.run_id
                )
                if not reason:
                    latest_state = await read_upstream.get_thread_state(thread_id)
                    latest_messages, latest_files, reason = conversation_materials(
                        ensure_dict(ensure_dict(latest_state).get("values")).get(
                            "messages"
                        ),
                        first_round=True,
                    )
                    if not reason and (
                        _interrupt_ids(latest_state)
                        or ensure_dict(latest_state).get("next")
                    ):
                        reason = "run_not_ready"
                    if not reason and (
                        latest_messages != messages
                        or latest_files != files
                        or ensure_dict(latest_state).get("checkpoint")
                        != ensure_dict(state).get("checkpoint")
                    ):
                        reason = "run_not_ready"
            if reason:
                return self._title_result(
                    thread_id, current_metadata, "skipped", reason
                )
        await run_in_threadpool(
            self._validate_run_options, project_id=project_id, payload=upstream_payload
        )
        outcome = summary_result["outcome"]
        reason = summary_result.get("reason")
        candidate = (
            text_content(summary_result.get("title"))[:10]
            if outcome == "applied"
            else None
        )
        if outcome == "applied" and not candidate:
            outcome, reason = "degraded", "empty_output"
        if outcome == "skipped" or not auto and outcome == "degraded":
            return self._title_result(thread_id, current_metadata, outcome, reason)
        write_upstream = await self._thread_upstream(
            project_id=project_id, thread=current, operation="thread-edit"
        )
        changes = {TITLE_SEED_KEY: None}
        if candidate:
            changes["title"] = candidate
        try:
            saved = await write_upstream.compare_thread_metadata(
                thread_id,
                metadata=changes,
                expected={
                    "title": metadata.get("title"),
                    TITLE_SEED_KEY: metadata.get(TITLE_SEED_KEY),
                },
            )
        except PlatformApiError as exc:
            status = getattr(exc, "upstream_status_code", None) or exc.status_code
            if status in {404, 405}:
                raise ServiceUnavailableError(
                    code="title_cas_unavailable",
                    message="Runtime metadata CAS is unavailable",
                ) from exc
            if status >= 500:
                raise ServiceUnavailableError(
                    code="title_write_unconfirmed",
                    message="Title write is unconfirmed; read Thread before retrying",
                ) from exc
            if status != 409:
                raise
            current = await self._load_thread(
                actor=actor, project_id=project_id, thread_id=thread_id, write=False
            )
            return self._title_result(
                thread_id, _thread_metadata(current), "skipped", "conflict"
            )
        if (
            not isinstance(saved, dict)
            or saved.get("thread_id") != thread_id
            or not isinstance(saved.get("metadata"), dict)
            or any(
                saved["metadata"].get(key) != value for key, value in changes.items()
            )
        ):
            raise PlatformApiError(
                code="title_write_unconfirmed",
                status_code=503,
                message="Title write is unconfirmed; read Thread before retrying",
            )
        return self._title_result(
            thread_id, {**current_metadata, **saved["metadata"]}, outcome, reason
        )

    @staticmethod
    def _title_result(
        thread_id: str, metadata: dict, outcome: str, reason: str | None
    ) -> dict:
        return {
            "thread_id": thread_id,
            "title": metadata.get("title") or "新对话",
            "metadata": public_title_metadata(metadata),
            "outcome": outcome,
            "reason": reason,
        }

    def _title_eligibility(self, thread: dict) -> str | None:
        metadata = _thread_metadata(thread)
        if not self._automatic_titles_enabled():
            return "disabled"
        if (
            not metadata.get(TITLE_SEED_KEY)
            or metadata.get(TITLE_SEED_KEY) != metadata.get("title")
            or metadata.get("forked_from")
        ):
            return "not_pending"
        if thread.get("status") != "idle" or thread.get("interrupts"):
            return "run_not_ready"
        return None

    @staticmethod
    async def _check_title_run(
        upstream, thread: dict, thread_id: str, run_id: str
    ) -> str | None:
        run = await upstream.get_thread_run(thread_id, run_id)
        graph_id = _thread_graph_id(thread)
        if (
            not isinstance(run, dict)
            or run.get("thread_id") != thread_id
            or run.get("run_id") != run_id
            or run.get("assistant_id")
            not in {graph_id, str(uuid5(NAMESPACE_URL, graph_id or ""))}
        ):
            return "run_not_ready"
        kwargs = ensure_dict(run.get("kwargs"))
        if (
            run.get("status") != "success"
            or kwargs.get("command")
            or kwargs.get("checkpoint_id")
            or kwargs.get("checkpoint")
            or ensure_dict(kwargs.get("context")).get("offload_conversation")
        ):
            return "run_not_ready"
        for status in ("pending", "running"):
            active = await upstream.list_thread_runs(
                thread_id, {"limit": 1, "status": status}
            )
            if not isinstance(active, list) or active:
                return "run_not_ready"
        return None

    async def get_thread_state(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        thread_id: str,
        params: dict[str, Any] | None,
    ) -> Any:
        thread = await self._load_thread(
            actor=actor,
            project_id=project_id,
            thread_id=thread_id,
            write=False,
        )
        upstream = await self._thread_upstream(
            project_id=project_id, thread=thread, operation="read"
        )
        state = await upstream.get_thread_state(thread_id, _normalize_payload(params))
        return _redact_runtime_private_fields(state)

    async def update_thread_state(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        thread_id: str,
        payload: dict[str, Any] | None,
    ) -> Any:
        thread = await self._load_thread(
            actor=actor,
            project_id=project_id,
            thread_id=thread_id,
            write=True,
        )
        try:
            reject_private_runtime_state(ensure_dict(payload).get("values"))
        except ValueError as exc:
            raise BadRequestError(
                code="invalid_runtime_payload", message=str(exc)
            ) from exc
        reader = await self._thread_upstream(
            project_id=project_id, thread=thread, operation="read"
        )
        state = await reader.get_thread_state(thread_id, {})
        if any(
            isinstance(item, dict) and item.get("type") == "agent_plan_review"
            for item in interrupt_entries(ensure_dict(state)).values()
        ):
            raise ConflictError(
                code="plan_review_pending",
                message="Resolve the active plan review first",
            )
        plan = ensure_dict(ensure_dict(state).get("values")).get("runtime_plan")
        if (
            plan is not None
            and (project_agent_plan(plan) is None or plan.get("active") is True)
            or _thread_metadata(thread).get("plan_bootstrap_required") is True
        ):
            raise ConflictError(
                code="plan_state_update_denied",
                message="State edits are unavailable while planning is active",
            )
        upstream = await self._thread_upstream(
            project_id=project_id, thread=thread, operation="thread-edit"
        )
        return await upstream.update_thread_state(
            thread_id, _normalize_payload(payload)
        )

    async def get_thread_state_at_checkpoint(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        thread_id: str,
        checkpoint_id: str,
    ) -> Any:
        return await self.get_thread_state(
            actor=actor,
            project_id=project_id,
            thread_id=thread_id,
            params={"checkpoint_id": checkpoint_id},
        )

    async def get_thread_history(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        thread_id: str,
        payload: dict[str, Any] | None,
    ) -> Any:
        thread = await self._load_thread(
            actor=actor,
            project_id=project_id,
            thread_id=thread_id,
            write=False,
        )
        upstream = await self._thread_upstream(
            project_id=project_id, thread=thread, operation="read"
        )
        history = await upstream.get_thread_history(
            thread_id, _normalize_payload(payload)
        )
        return _redact_runtime_private_fields(history)

    async def create_thread_run(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        thread_id: str,
        payload: dict[str, Any] | None,
        idempotency_key: str | None = None,
        scheduled_config: dict[str, Any] | None = None,
        evaluation_target: dict[str, Any] | None = None,
    ) -> Any:
        raw = _normalize_payload(payload)
        if "command" in raw:
            command = raw["command"]
            if not isinstance(command, dict) or set(command) != {"resume"}:
                raise BadRequestError(
                    code="invalid_resume", message="Only command.resume is supported"
                )
            if set(raw) - {"assistant_id", "command"}:
                raise BadRequestError(
                    code="resume_configuration_override",
                    message="Resume cannot override input or configuration",
                )
            result = await self.send_thread_command(
                actor=actor,
                project_id=project_id,
                thread_id=thread_id,
                payload={
                    "id": 0,
                    "method": "input.respond",
                    "params": {
                        "resume": command["resume"],
                        "assistant_id": raw.get("assistant_id"),
                    },
                },
                evaluation_target=evaluation_target,
            )
            # Approval does not grant access to the resumed Run's private input/config.
            return {"thread_id": thread_id, "run_id": result["result"]["run_id"]}
        thread = await self._load_thread(
            actor=actor,
            project_id=project_id,
            thread_id=thread_id,
            write=True,
            action="comment",
        )
        next_payload = self._inject_project_scope(
            project_id=project_id, payload=payload
        )
        assistant_id = clean_str(next_payload.get("assistant_id")) or ""
        caps = (
            await self._static_graph_capabilities(
                project_id=project_id,
                graph_id=assistant_id,
                thread_id=thread_id,
            )
            if assistant_id
            else {}
        )
        next_payload = await run_in_threadpool(
            self._inject_project_default_model,
            project_id=project_id,
            payload=next_payload,
            default_execution_mode=caps.get("default_execution_mode"),
        )
        next_payload = self._inject_thread_access_policy(
            thread=thread, payload=next_payload, actor=actor
        )
        await run_in_threadpool(
            self._assert_runtime_target_allowed,
            project_id=project_id,
            assistant_id=assistant_id,
            thread=thread,
        )
        # New Run requests default to v3; explicit v2 remains compatible.
        next_payload.setdefault("stream_mode", list(_DEFAULT_STREAM_MODES))
        next_payload.setdefault("version", "v3")
        next_payload.setdefault("stream_resumable", True)
        next_payload.setdefault("multitask_strategy", "interrupt")
        command = {"method": "run.start", "params": next_payload}
        _, result = await self.launch_runtime_run(
            actor=actor,
            scheduled_config=scheduled_config,
            project_id=project_id,
            thread_id=thread_id,
            command=command,
            upstream_payload=next_payload,
            idempotency_key=idempotency_key or str(uuid4()),
            evaluation_target=evaluation_target,
            graph_capabilities=caps if assistant_id else None,
        )
        return result

    async def stream_thread_run(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        thread_id: str,
        payload: dict[str, Any] | None,
        idempotency_key: str | None = None,
    ) -> Any:
        await self._load_thread(
            actor=actor, project_id=project_id, thread_id=thread_id, write=False
        )
        next_payload = _normalize_payload(payload)
        result = await self.create_thread_run(
            actor=actor,
            project_id=project_id,
            thread_id=thread_id,
            payload=next_payload,
            idempotency_key=idempotency_key,
        )
        run_id = _run_id_from_command_result(result)
        if not run_id:
            raise UpstreamServiceError(
                code="protocol_run_id_missing",
                message="Run creation response did not include run_id",
                upstream="langgraph",
            )
        stream_params = {
            key: next_payload[key]
            for key in (
                "stream_mode",
                "stream_subgraphs",
                "stream_resumable",
                "on_disconnect",
            )
            if key in next_payload
        }
        return await self._upstream.join_thread_run_stream(
            thread_id, run_id, stream_params
        )

    async def send_thread_command(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        thread_id: str,
        payload: dict[str, Any],
        idempotency_key: str | None = None,
        evaluation_target: dict[str, Any] | None = None,
    ) -> Any:
        thread = await self._load_thread(
            actor=actor,
            project_id=project_id,
            thread_id=thread_id,
            write=True,
            action="approve" if payload.get("method") == "input.respond" else "comment",
        )
        raw_payload = _normalize_payload(payload)
        raw_params = ensure_dict(raw_payload.get("params"))
        run_caps: Mapping[str, Any] | None = None
        if raw_payload.get("method") == "run.start":
            assistant_id = clean_str(raw_params.get("assistant_id")) or ""
            run_caps = (
                await self._static_graph_capabilities(
                    project_id=project_id,
                    graph_id=assistant_id,
                    thread_id=thread_id,
                )
                if assistant_id
                else {}
            )
            raw_params = await run_in_threadpool(
                self._inject_project_default_model,
                project_id=project_id,
                payload=raw_params,
                default_execution_mode=run_caps.get("default_execution_mode"),
            )
            raw_params = self._inject_thread_access_policy(
                thread=thread, payload=raw_params, actor=actor
            )
        raw_payload["params"] = raw_params
        default_model_id = clean_str(
            ensure_dict(raw_params.get("context")).get("model_id")
        )
        try:
            command = normalize_protocol_v2_command(
                payload=raw_payload,
                default_model_id=default_model_id,
            )
        except ValueError as exc:
            raise BadRequestError(
                code="invalid_protocol_command",
                message=str(exc),
            ) from exc

        if command["method"] == "run.start":
            assistant_id = clean_str(command["params"].get("assistant_id"))
            await run_in_threadpool(
                self._assert_runtime_target_allowed,
                project_id=project_id,
                assistant_id=assistant_id or "",
                thread=thread,
            )
            promoted_payload = _promote_protocol_run_start(command["params"])
            _, result = await self.launch_runtime_run(
                actor=actor,
                project_id=project_id,
                thread_id=thread_id,
                command=payload,
                upstream_payload=promoted_payload,
                idempotency_key=_normalize_idempotency_key(idempotency_key),
                graph_capabilities=run_caps if assistant_id else None,
            )
            run_id = _run_id_from_command_result(result)
            return {
                "type": "success",
                "id": command["id"],
                "result": {"run_id": run_id, "thread_id": thread_id},
            }
        if command["method"] == "input.respond":
            params = ensure_dict(command["params"])
            if set(params) - {
                "interrupt_id",
                "response",
                "resume",
                "assistant_id",
                "responses",
                "namespace",
            }:
                raise BadRequestError(
                    code="resume_configuration_override",
                    message="Resume cannot change execution configuration",
                )
            resumes = params.get("resume")
            if resumes is None:
                if isinstance(params.get("responses"), list):
                    resumes = {
                        clean_str(item.get("interrupt_id") or item.get("id")): item.get(
                            "response"
                        )
                        for item in params["responses"]
                        if isinstance(item, dict)
                        and clean_str(item.get("interrupt_id") or item.get("id"))
                        and "response" in item
                    }
                else:
                    interrupt_id = clean_str(params.get("interrupt_id"))
                    resumes = (
                        {interrupt_id: params.get("response")} if interrupt_id else {}
                    )
            if (
                not isinstance(resumes, dict)
                or not resumes
                or any(not isinstance(key, str) or not key.strip() for key in resumes)
            ):
                raise BadRequestError(
                    code="interrupt_id_required",
                    message="Resume requires interrupt IDs",
                )
            interrupt_ids = sorted(resumes)
            interrupt_id = (
                interrupt_ids[0]
                if len(interrupt_ids) == 1
                else hashlib.sha256(json.dumps(interrupt_ids).encode()).hexdigest()
            )
            resume_key = "resume:" + interrupt_id

            def load_request(run_id=None):
                with self._require_session_factory()() as session:
                    repo = RunRequestsRepository(session)
                    if run_id:
                        return repo.for_run(
                            project_id=project_id, thread_id=thread_id, run_id=run_id
                        )
                    return repo.get(
                        project_id=project_id,
                        thread_id=thread_id,
                        idempotency_key=resume_key,
                    )

            previous = await run_in_threadpool(load_request)
            if previous is not None and previous.request_digest != _request_digest(
                {"method": "input.respond", "params": {"resume": resumes}}
            ):
                raise ConflictError(
                    code="idempotency_key_conflict",
                    message="Key already used for a different request",
                )
            parent = previous
            if previous is None:
                state = await self._upstream.get_thread_state(thread_id, {})
                active_ids = _interrupt_ids(state) | _interrupt_ids(thread)
                if not set(interrupt_ids) <= active_ids:
                    raise ConflictError(
                        code="interrupt_not_active",
                        message="Interrupt is no longer active",
                    )
                checkpoint_run_id = clean_str(
                    ensure_dict(state.get("metadata")).get("run_id")
                )
                if not checkpoint_run_id:
                    raise ConflictError(
                        code="interrupt_run_missing",
                        message="Checkpoint has no originating Run",
                    )
                parent = await run_in_threadpool(load_request, checkpoint_run_id)
                validation_state = (
                    state
                    if _interrupt_ids(state)
                    else {**ensure_dict(state), "interrupts": thread.get("interrupts")}
                )
                validate_clarification_resumes(validation_state, resumes)
                validate_plan_resumes(validation_state, resumes, actor)
            if parent is None:
                raise ConflictError(
                    code="run_request_missing",
                    message="Original authorized request is required",
                )
            if parent.context_snapshot.get("offload_conversation") is True:
                raise BadRequestError(
                    code="context_offload_input_invalid",
                    message="Maintenance cannot be resumed through input.respond",
                )
            source_run_id = previous.parent_run_id if previous else parent.run_id
            parent_run = await self._upstream.get_thread_run(thread_id, source_run_id)
            parent_target = ensure_dict(parent_run.get("metadata")).get(
                "evaluation_target"
            )
            if evaluation_target is not None and (
                not isinstance(parent_target, dict)
                or parent_target.get("config_hash")
                != evaluation_target.get("config_hash")
            ):
                raise ConflictError(
                    code="evaluation_target_changed",
                    message="审批恢复必须沿用原评测目标。",
                )
            if previous is None:
                if (
                    not isinstance(parent_run, dict)
                    or parent_run.get("status") != "interrupted"
                ):
                    raise ConflictError(
                        code="interrupt_run_mismatch",
                        message="Original run is not interrupted",
                    )
            await run_in_threadpool(
                self._assert_runtime_target_allowed,
                project_id=project_id,
                assistant_id=parent.agent_key,
                thread=thread,
            )
            if (
                params.get("assistant_id")
                and params["assistant_id"] != parent.agent_key
            ):
                raise ForbiddenError(
                    code="runtime_target_denied",
                    message="Resume Agent does not match original Run",
                )
            resume_payload = {
                "assistant_id": parent.agent_key,
                "metadata": {
                    key: value
                    for key, value in ensure_dict(parent_run.get("metadata")).items()
                    if key
                    in {
                        "evaluation_run_id",
                        "evaluation_case_id",
                        "evaluation_attempt_id",
                    }
                },
                "command": {"resume": resumes},
                "version": ensure_dict(ensure_dict(parent_run).get("kwargs")).get(
                    "version", "v3"
                ),
                "context": dict(parent.context_snapshot),
                "config": dict(parent.config_snapshot),
                "multitask_strategy": "reject",
            }
            resume_policy = ModelResilienceSettings.model_validate(
                resume_payload["config"].pop(
                    MODEL_RESILIENCE_KEY,
                    ModelResilienceSettings.disabled().model_dump(mode="json"),
                )
            )
            await run_in_threadpool(
                self._validate_run_options,
                project_id=project_id,
                payload=resume_payload,
            )
            plan_replies = [
                reply
                for reply in resumes.values()
                if isinstance(reply, dict)
                and reply.get("type") == "agent_plan_response"
            ]
            for reply in plan_replies:
                self._emit_correlation(
                    "runtime.plan.response_received",
                    thread_id=thread_id,
                    parent_run_id=source_run_id,
                    plan_id=reply["plan_id"],
                    revision=reply["revision"],
                    content_hash=reply["content_hash"],
                    actor_id=actor.user_id,
                    decision=reply["decision"],
                    outcome="received",
                )
            _, result = await self.launch_runtime_run(
                actor=actor,
                project_id=project_id,
                thread_id=thread_id,
                command={"method": "input.respond", "params": {"resume": resumes}},
                upstream_payload=resume_payload,
                idempotency_key=resume_key,
                parent_run_id=previous.parent_run_id if previous else parent.run_id,
                interrupt_id=interrupt_id,
                model_resilience_snapshot=resume_policy,
                evaluation_target=parent_target,
            )
            for reply in plan_replies:
                self._emit_correlation(
                    "runtime.plan.response_submitted",
                    thread_id=thread_id,
                    parent_run_id=source_run_id,
                    run_id=_run_id_from_command_result(result),
                    plan_id=reply["plan_id"],
                    revision=reply["revision"],
                    content_hash=reply["content_hash"],
                    actor_id=actor.user_id,
                    decision=reply["decision"],
                    outcome="submitted",
                )
            return _protocol_command_response(
                command,
                {"run_id": _run_id_from_command_result(result), "thread_id": thread_id},
            )
        return _protocol_command_response(
            command,
            await self._upstream.send_thread_command(thread_id, command),
        )

    async def stream_thread_events(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        thread_id: str,
        payload: dict[str, Any],
    ) -> Any:
        await self._load_thread(
            actor=actor,
            project_id=project_id,
            thread_id=thread_id,
            write=False,
        )
        try:
            subscription = normalize_protocol_v2_event_request(payload)
        except ValueError as exc:
            raise BadRequestError(
                code="invalid_protocol_event_subscription",
                message=str(exc),
            ) from exc
        stream = await self._upstream.stream_thread_events(thread_id, subscription)

        return stream

    async def get_thread_run(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        thread_id: str,
        run_id: str,
    ) -> Any:
        await self._load_thread(
            actor=actor,
            project_id=project_id,
            thread_id=thread_id,
            write=False,
        )
        snapshot = await self._upstream.get_thread_run(thread_id, run_id)
        return snapshot

    async def get_thread_execution_evidence(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        thread_id: str,
        run_id: str,
    ) -> dict[str, Any]:
        thread_id = str(parse_uuid(thread_id, code="invalid_thread_id"))
        run_id = str(parse_uuid(run_id, code="invalid_run_id"))
        thread = await self._load_thread(
            actor=actor,
            project_id=project_id,
            thread_id=thread_id,
            write=False,
        )
        reader = await self._thread_upstream(
            project_id=project_id, thread=thread, operation="read"
        )
        snapshot = await reader.get_thread_run(thread_id, run_id)
        if (
            not isinstance(snapshot, dict)
            or snapshot.get("thread_id") != thread_id
            or snapshot.get("run_id") != run_id
        ):
            raise NotFoundError(code="run_not_found", message="Run not found")
        upstream = await self._thread_upstream(
            project_id=project_id,
            thread=thread,
            operation="diagnostics-read",
        )
        return await upstream.get_execution_evidence(thread_id, run_id)

    async def get_thread_run_diagnostics(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        thread_id: str,
        run_id: str,
        request_id: str,
    ) -> dict[str, Any]:
        thread_id = str(parse_uuid(thread_id, code="invalid_thread_id"))
        run_id = str(parse_uuid(run_id, code="invalid_run_id"))
        thread = await self._load_thread(
            actor=actor,
            project_id=project_id,
            thread_id=thread_id,
            write=False,
        )
        snapshot = await self._upstream.get_thread_run(thread_id, run_id)
        if (
            not isinstance(snapshot, dict)
            or snapshot.get("thread_id") != thread_id
            or snapshot.get("run_id") != run_id
        ):
            raise NotFoundError(code="run_not_found", message="Run not found")
        if not isinstance(snapshot.get("status"), str) or len(snapshot["status"]) > 128:
            raise PlatformApiError(
                code="langgraph_upstream_invalid_response",
                status_code=502,
                message="Invalid Runtime response",
            )
        upstream = await self._thread_upstream(
            project_id=project_id,
            thread=thread,
            operation="diagnostics-read",
        )
        payload = await upstream.get_run_diagnostics(thread_id, run_id)
        try:
            summary = RuntimeDiagnostics.model_validate(payload).model_dump(mode="json")
        except (ValidationError, TypeError, ValueError) as exc:
            raise PlatformApiError(
                code="langgraph_upstream_invalid_response",
                status_code=502,
                message="Invalid Runtime diagnostics",
            ) from exc
        return {
            **summary,
            "thread_id": thread_id,
            "run_id": run_id,
            "run_status": snapshot["status"],
            "request_id": request_id,
        }

    async def get_thread_traces(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        thread_id: str,
    ) -> dict[str, Any]:
        thread_id = str(parse_uuid(thread_id, code="invalid_thread_id"))
        thread = await self._load_thread(
            actor=actor,
            project_id=project_id,
            thread_id=thread_id,
            write=False,
        )
        upstream = await self._thread_upstream(
            project_id=project_id,
            thread=thread,
            operation="diagnostics-read",
        )
        return await upstream.get_thread_traces(thread_id)

    async def get_thread_run_trace_spans(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        thread_id: str,
        run_id: str,
        focus: str = "waterfall",
        span_id: str = "",
        offset: int = 0,
        limit: int = 12000,
    ) -> dict[str, Any]:
        thread_id = str(parse_uuid(thread_id, code="invalid_thread_id"))
        run_id = str(parse_uuid(run_id, code="invalid_run_id"))
        thread = await self._load_thread(
            actor=actor,
            project_id=project_id,
            thread_id=thread_id,
            write=False,
        )
        snapshot = await self._upstream.get_thread_run(thread_id, run_id)
        if (
            not isinstance(snapshot, dict)
            or snapshot.get("thread_id") != thread_id
            or snapshot.get("run_id") != run_id
        ):
            raise NotFoundError(code="run_not_found", message="Run not found")
        upstream = await self._thread_upstream(
            project_id=project_id,
            thread=thread,
            operation="diagnostics-read",
        )
        return await upstream.get_run_trace_spans(
            thread_id,
            run_id,
            focus=focus,
            span_id=span_id,
            offset=offset,
            limit=limit,
        )

    async def get_thread_run_usage(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        thread_id: str,
        run_id: str,
        request_id: str,
        limit=50,
        cursor=None,
    ) -> dict[str, Any]:
        thread_id = str(parse_uuid(thread_id, code="invalid_thread_id"))
        run_id = str(parse_uuid(run_id, code="invalid_run_id"))
        params = validate_run_query(limit, cursor)
        thread = await self._load_thread(
            actor=actor, project_id=project_id, thread_id=thread_id, write=False
        )
        snapshot = await self._upstream.get_thread_run(thread_id, run_id)
        if (
            not isinstance(snapshot, dict)
            or snapshot.get("thread_id") != thread_id
            or snapshot.get("run_id") != run_id
        ):
            raise NotFoundError(code="run_not_found", message="Run not found")
        status = snapshot.get("status")
        if not isinstance(status, str) or not status or len(status) > 128:
            raise PlatformApiError(
                code="langgraph_upstream_invalid_response",
                status_code=502,
                message="Invalid Runtime response",
            )
        upstream = await self._thread_upstream(
            project_id=project_id, thread=thread, operation="usage-read"
        )
        payload = await upstream.get_run_usage(thread_id, run_id, params)
        summary = self._validated_usage(payload, RuntimeRunUsage, thread_id, run_id)
        if status in {"running", "pending"} and summary["availability"] in {
            "available",
            "partial",
        }:
            summary.update(
                finalized=False,
                availability="partial",
                tokens=dict.fromkeys(summary["tokens"]),
            )
            summary["cost"]["status"] = (
                "partial"
                if summary["cost"]["known_cost_usd"] is not None
                else "unknown"
            )
            summary["cost"]["estimated_cost_usd"] = None
        return {**summary, "run_status": status, "request_id": request_id}

    async def get_thread_usage(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        thread_id: str,
        request_id: str,
        created_from=None,
        created_to=None,
    ) -> dict[str, Any]:
        thread_id = str(parse_uuid(thread_id, code="invalid_thread_id"))
        params = validate_thread_query(created_from, created_to)
        thread = await self._load_thread(
            actor=actor, project_id=project_id, thread_id=thread_id, write=False
        )
        upstream = await self._thread_upstream(
            project_id=project_id, thread=thread, operation="usage-read"
        )
        payload = await upstream.get_thread_usage(thread_id, params)
        return {
            **self._validated_usage(payload, RuntimeThreadUsage, thread_id),
            "request_id": request_id,
        }

    @staticmethod
    def _validated_usage(payload, schema, thread_id, run_id=None):
        try:
            summary = schema.model_validate(payload).model_dump(mode="json")
            if (
                summary["thread_id"] != thread_id
                or run_id is not None
                and summary["run_id"] != run_id
            ):
                raise ValueError("usage_scope_mismatch")
            return summary
        except (ValidationError, TypeError, ValueError) as exc:
            raise PlatformApiError(
                code="langgraph_upstream_invalid_response",
                status_code=502,
                message="Invalid Runtime usage",
            ) from exc

    async def thread_stop_action(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        thread_id: str,
        request_id: str,
        key: str | None = None,
        stop_id: str | None = None,
        params: dict | None = None,
    ) -> dict:
        from platform_api.modules.runtime_gateway.application.run_control import (
            StopRequest,
            StopRequestList,
        )

        thread_id = str(parse_uuid(thread_id, code="invalid_thread_id"))
        thread = await self._load_thread(
            actor=actor,
            project_id=project_id,
            thread_id=thread_id,
            write=key is not None,
        )
        upstream = await self._thread_upstream(
            project_id=project_id,
            thread=thread,
            operation="thread-stop" if key is not None else "thread-stop-read",
        )
        try:
            if key is not None:
                payload = await upstream.stop_thread(thread_id, key)
            elif stop_id is not None:
                payload = await upstream.get_stop_request(thread_id, stop_id)
            else:
                payload = await upstream.list_stop_requests(thread_id, params or {})
            model = StopRequestList if key is None and stop_id is None else StopRequest
            result = model.model_validate(payload).model_dump(mode="json")
            items = result.get("items", [result])
            for item in items:
                if item["thread_id"] != thread_id or (
                    stop_id is not None and item["stop_id"] != stop_id
                ):
                    raise ValueError("stop ownership mismatch")
                item["request_id"] = request_id
        except (ValidationError, TypeError, ValueError) as exc:
            raise PlatformApiError(
                code="langgraph_upstream_invalid_response",
                status_code=502,
                message="Invalid Runtime stop response",
            ) from exc
        except PlatformApiError as exc:
            if key is not None:
                self._emit_correlation(
                    "runtime.stop.result",
                    thread_id=thread_id,
                    outcome="rejected" if 400 <= exc.status_code < 500 else "unknown",
                )
            raise
        if key is not None:
            self._emit_correlation(
                "runtime.stop.result",
                thread_id=thread_id,
                stop_id=result["stop_id"],
                outcome=result["phase"],
                target_count=result["target_count"],
            )
        return result

    async def background_task_action(self, **kwargs):
        from platform_api.modules.runtime_gateway.application.background_tasks import (
            background_task_action,
        )

        return await background_task_action(self, **kwargs)

    async def list_thread_runs(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        thread_id: str,
        params: dict[str, Any] | None,
    ) -> Any:
        thread = await self._load_thread(
            actor=actor,
            project_id=project_id,
            thread_id=thread_id,
            write=False,
        )
        upstream = await self._thread_upstream(
            project_id=project_id, thread=thread, operation="read"
        )
        return await upstream.list_thread_runs(thread_id, _normalize_payload(params))

    async def manage_thread_run_queue(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        thread_id: str,
        payload: dict[str, Any],
    ) -> Any:
        thread = await self._load_thread(
            actor=actor,
            project_id=project_id,
            thread_id=thread_id,
            write=True,
        )
        upstream = await self._thread_upstream(
            project_id=project_id,
            thread=thread,
            operation="thread-edit",
        )
        return await upstream.manage_thread_run_queue(
            thread_id, _normalize_payload(payload)
        )

    async def delete_thread_run(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        thread_id: str,
        run_id: str,
    ) -> Any:
        thread = await self._load_thread(
            actor=actor,
            project_id=project_id,
            thread_id=thread_id,
            write=True,
            action="delete",
        )
        upstream = await self._thread_upstream(
            project_id=project_id, thread=thread, operation="run-delete"
        )
        result = await upstream.delete_thread_run(thread_id, run_id)
        if self._completion_enabled:
            from platform_api.modules.runtime_gateway.infra.sqlalchemy.completion_repository import (
                suppress,
            )

            def suppress_completion():
                with session_scope(self._require_session_factory()) as session:
                    suppress(
                        session,
                        project_id=project_id,
                        thread_id=thread_id,
                        run_id=run_id,
                    )

            await run_in_threadpool(suppress_completion)
        return result

    async def join_thread_run(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        thread_id: str,
        run_id: str,
    ) -> Any:
        await self._load_thread(
            actor=actor,
            project_id=project_id,
            thread_id=thread_id,
            write=False,
        )
        return await self._upstream.join_thread_run(thread_id, run_id)

    async def join_thread_run_stream(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        thread_id: str,
        run_id: str,
        params: dict[str, Any] | None,
    ) -> Any:
        await self._load_thread(
            actor=actor,
            project_id=project_id,
            thread_id=thread_id,
            write=False,
        )
        stream_params = _normalize_payload(params)
        if stream_params.get("cancel_on_disconnect") is True:
            raise BadRequestError(
                code="cancel_on_disconnect_not_supported",
                message="SSE disconnect must not cancel a run; use the explicit cancel endpoint",
            )
        stream_params["cancel_on_disconnect"] = False
        return await self._upstream.join_thread_run_stream(
            thread_id,
            run_id,
            stream_params,
        )

    async def cancel_thread_run(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        thread_id: str,
        run_id: str,
        payload: dict[str, Any] | None,
    ) -> Any:
        thread = await self._load_thread(
            actor=actor,
            project_id=project_id,
            thread_id=thread_id,
            write=True,
        )
        upstream = await self._thread_upstream(
            project_id=project_id, thread=thread, operation="run-cancel"
        )
        try:
            result = await upstream.cancel_thread_run(
                thread_id,
                run_id,
                _normalize_payload(payload),
            )
        except Exception as exc:
            outcome = (
                "rejected"
                if isinstance(exc, PlatformApiError) and 400 <= exc.status_code < 500
                else "unknown"
            )
            self._emit_correlation(
                "runtime.cancel.result",
                thread_id=thread_id,
                target_run_id=run_id,
                operation="run-cancel",
                outcome=outcome,
            )
            raise
        self._emit_correlation(
            "runtime.cancel.result",
            thread_id=thread_id,
            target_run_id=run_id,
            operation="run-cancel",
            outcome="accepted",
        )
        return result

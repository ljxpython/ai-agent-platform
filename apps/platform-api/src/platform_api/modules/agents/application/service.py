from __future__ import annotations

from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from starlette.concurrency import run_in_threadpool

from platform_api.core.context.models import ActorContext
from platform_api.core.db import session_scope
from platform_api.core.errors import (
    BadRequestError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ServiceUnavailableError,
)
from platform_api.core.identifiers import parse_actor_user_id, parse_uuid
from platform_api.core.runtime_contract import (
    normalize_runtime_object,
    validate_runtime_option_values,
)
from platform_api.modules.agents.application.contracts import (
    CreateAssistantCommand,
    ListAssistantsQuery,
    UpdateAssistantCommand,
)
from platform_api.modules.agents.application.ports import (
    AssistantParameterSchemaProviderProtocol,
    StoredAssistantAggregate,
)
from platform_api.modules.agents.domain import (
    AssistantItem,
    AssistantPage,
    AssistantStatus,
)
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
from platform_api.modules.runtime_policies.application.service import enabled_model_ids


def _normalize_object(value: dict[str, Any] | None) -> dict[str, Any]:
    return normalize_runtime_object(value)


def _normalize_agent_context(
    context: dict[str, Any] | None, project_id: str
) -> dict[str, Any]:
    normalized = _normalize_object(context)
    allowed = {"model_id", "temperature", "max_tokens", "top_p", "execution_mode"}
    if set(normalized) - allowed:
        raise BadRequestError(
            code="invalid_agent_context", message="Unsupported Agent default"
        )
    try:
        validate_runtime_option_values(normalized)
    except ValueError as exc:
        raise BadRequestError(code="invalid_agent_context", message=str(exc)) from exc
    return normalized


class AssistantsService:
    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session] | None,
        schema_provider: AssistantParameterSchemaProviderProtocol,
        policy_engine: IamPolicyEngine | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._schema_provider = schema_provider
        self._policy_engine = policy_engine or IamPolicyEngine()

    def _require_session_factory(self) -> sessionmaker[Session]:
        if self._session_factory is None:
            raise ServiceUnavailableError(
                code="platform_database_not_enabled",
                message="Platform database is not enabled",
            )
        return self._session_factory

    def _assistant_item(self, item: StoredAssistantAggregate) -> AssistantItem:
        try:
            status = AssistantStatus(item.status)
        except ValueError:
            status = AssistantStatus.ACTIVE
        return AssistantItem(
            id=str(item.id),
            project_id=str(item.project_id),
            name=item.name,
            description=item.description,
            graph_id=item.graph_id,
            status=status,
            context={
                key: value
                for key, value in item.context.items()
                if key != MODEL_RESILIENCE_KEY
            },
            model_resilience=model_resilience_from_context(item.context),
            created_by=str(item.created_by) if item.created_by else None,
            updated_by=str(item.updated_by) if item.updated_by else None,
            created_at=item.created_at,
            updated_at=item.updated_at,
        )

    def _require_project_exists(
        self,
        *,
        session: Session,
        project_id: str,
    ) -> None:
        project_uuid = parse_uuid(project_id, code="invalid_project_id")
        projects_repository = SqlAlchemyProjectsRepository(session)
        project = projects_repository.get_project_by_id(project_uuid)
        if project is None or project.status == "deleted":
            raise NotFoundError(message="Project not found", code="project_not_found")

    @staticmethod
    def _with_model_resilience(
        *,
        session: Session,
        project_id: str,
        supports_model_resilience: bool,
        context: dict[str, Any],
        settings: ModelResilienceSettings | None,
    ) -> dict[str, Any]:
        result = {
            key: value for key, value in context.items() if key != MODEL_RESILIENCE_KEY
        }
        if settings is None or not settings.enabled:
            return result
        if not supports_model_resilience:
            raise BadRequestError(
                code="model_resilience_not_supported",
                message="Graph does not support model resilience",
            )
        allowed = enabled_model_ids(
            session, project_id=parse_uuid(project_id, code="invalid_project_id")
        )
        for model_id in (context.get("model_id"), settings.fallback_model_id):
            if model_id is not None and model_id not in allowed:
                raise ForbiddenError(
                    code="runtime_model_denied",
                    message="Model is not enabled for this project",
                )
        if settings.fallback_model_id and settings.fallback_model_id == context.get(
            "model_id"
        ):
            raise BadRequestError(
                code="model_resilience_duplicate_model",
                message="Fallback must differ from the primary model",
            )
        result[MODEL_RESILIENCE_KEY] = settings.model_dump(mode="json")
        return result

    def list_assistants(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        query: ListAssistantsQuery,
    ) -> AssistantPage:
        session_factory = self._require_session_factory()
        self._policy_engine.require(
            actor=actor,
            authorization=AuthorizationRequest(
                permission=PermissionCode.PROJECT_ASSISTANT_READ,
                project_id=project_id,
            ),
        )
        with session_scope(session_factory) as session:
            self._require_project_exists(session=session, project_id=project_id)
            repository = SqlAlchemyAssistantsRepository(session)
            authorized_graph_ids = repository.align_authorized_graphs(
                project_id=parse_uuid(project_id, code="invalid_project_id"),
                actor_user_id=parse_actor_user_id(actor),
            )
            items, total = repository.list_project_assistants(
                project_id=parse_uuid(project_id, code="invalid_project_id"),
                limit=query.limit,
                offset=query.offset,
                query=query.query,
                graph_id=query.graph_id,
                authorized_graph_ids=authorized_graph_ids,
            )
            return AssistantPage(
                items=[self._assistant_item(item) for item in items],
                total=total,
            )

    async def create_assistant(
        self,
        *,
        actor: ActorContext,
        project_id: str,
        command: CreateAssistantCommand,
    ) -> AssistantItem:
        session_factory = self._require_session_factory()
        actor_user_id = parse_actor_user_id(actor)
        self._policy_engine.require(
            actor=actor,
            authorization=AuthorizationRequest(
                permission=PermissionCode.PROJECT_ASSISTANT_WRITE,
                project_id=project_id,
            ),
        )
        user_context = _normalize_agent_context(command.context, project_id)
        schema = await self.get_parameter_schema(
            actor=actor, graph_id=command.graph_id, project_id=project_id
        )
        capabilities = schema.get("capabilities") or {}
        supports_resilience = bool(capabilities.get("model_resilience"))

        try:

            def persist():
                with session_scope(session_factory) as session:
                    self._require_project_exists(session=session, project_id=project_id)
                    repository = SqlAlchemyAssistantsRepository(session)
                    stored_context = self._with_model_resilience(
                        session=session,
                        project_id=project_id,
                        supports_model_resilience=supports_resilience,
                        context=user_context,
                        settings=command.model_resilience,
                    )
                    item = repository.create_assistant(
                        project_id=parse_uuid(project_id, code="invalid_project_id"),
                        name=command.name.strip(),
                        description=command.description.strip(),
                        graph_id=command.graph_id.strip(),
                        context=stored_context,
                        actor_user_id=actor_user_id,
                    )
                    return self._assistant_item(item)

            return await run_in_threadpool(persist)
        except IntegrityError as exc:
            raise ConflictError(
                code="assistant_name_conflict",
                message="Assistant name already exists in this project",
            ) from exc

    def get_assistant(
        self,
        *,
        actor: ActorContext,
        assistant_id: str,
    ) -> AssistantItem:
        session_factory = self._require_session_factory()
        assistant_uuid = parse_uuid(assistant_id, code="invalid_assistant_id")
        with session_scope(session_factory) as session:
            repository = SqlAlchemyAssistantsRepository(session)
            item = repository.get_assistant_by_id(assistant_uuid)
            if item is None:
                raise NotFoundError(
                    message="Assistant not found",
                    code="assistant_not_found",
                )
            project_id = str(item.project_id)
            self._policy_engine.require(
                actor=actor,
                authorization=AuthorizationRequest(
                    permission=PermissionCode.PROJECT_ASSISTANT_READ,
                    project_id=project_id,
                ),
            )
            return self._assistant_item(item)

    async def update_assistant(
        self,
        *,
        actor: ActorContext,
        assistant_id: str,
        command: UpdateAssistantCommand,
    ) -> AssistantItem:
        session_factory = self._require_session_factory()
        actor_user_id = parse_actor_user_id(actor)
        assistant_uuid = parse_uuid(assistant_id, code="invalid_assistant_id")

        def load_and_authorize() -> StoredAssistantAggregate:
            with session_scope(session_factory) as session:
                repository = SqlAlchemyAssistantsRepository(session)
                current = repository.get_assistant_by_id(assistant_uuid)
                if current is None:
                    raise NotFoundError(
                        message="Assistant not found",
                        code="assistant_not_found",
                    )
                self._policy_engine.require(
                    actor=actor,
                    authorization=AuthorizationRequest(
                        permission=PermissionCode.PROJECT_ASSISTANT_WRITE,
                        project_id=str(current.project_id),
                    ),
                )
                return current

        current = await run_in_threadpool(load_and_authorize)
        project_id = str(current.project_id)
        fields_set = command.model_fields_set
        next_graph_id = current.graph_id
        next_name = (
            command.name.strip()
            if "name" in fields_set and isinstance(command.name, str)
            else current.name
        )
        next_description = (
            command.description.strip()
            if "description" in fields_set and isinstance(command.description, str)
            else current.description
        )
        next_status = (
            command.status.value
            if "status" in fields_set and command.status is not None
            else current.status
        )
        next_context = _normalize_agent_context(
            command.context
            if "context" in fields_set
            else {
                key: value
                for key, value in current.context.items()
                if key != MODEL_RESILIENCE_KEY
            },
            project_id,
        )
        target_resilience = (
            command.model_resilience
            if "model_resilience" in fields_set
            else model_resilience_from_context(current.context)
        )
        supports_resilience = False
        if target_resilience is not None and target_resilience.enabled:
            caps = await self.get_graph_capabilities(
                actor=actor, graph_id=next_graph_id, project_id=project_id
            )
            supports_resilience = bool(caps.get("model_resilience"))

        def persist() -> AssistantItem:
            with session_scope(session_factory) as session:
                repository = SqlAlchemyAssistantsRepository(session)
                resolved_context = self._with_model_resilience(
                    session=session,
                    project_id=project_id,
                    supports_model_resilience=supports_resilience,
                    context=next_context,
                    settings=target_resilience,
                )
                repository.update_assistant_runtime_fields(
                    assistant_id=assistant_uuid,
                    graph_id=next_graph_id,
                    name=next_name,
                    description=next_description,
                )
                item = repository.update_assistant_configuration(
                    assistant_id=assistant_uuid,
                    status=next_status,
                    context=resolved_context,
                    actor_user_id=actor_user_id,
                )
                return self._assistant_item(item)

        return await run_in_threadpool(persist)

    def delete_assistant(
        self,
        *,
        actor: ActorContext,
        assistant_id: str,
    ) -> str:
        session_factory = self._require_session_factory()
        assistant_uuid = parse_uuid(assistant_id, code="invalid_assistant_id")
        with session_scope(session_factory) as session:
            repository = SqlAlchemyAssistantsRepository(session)
            current = repository.get_assistant_by_id(assistant_uuid)
            if current is None:
                raise NotFoundError(
                    message="Assistant not found",
                    code="assistant_not_found",
                )
            project_id = str(current.project_id)
            self._policy_engine.require(
                actor=actor,
                authorization=AuthorizationRequest(
                    permission=PermissionCode.PROJECT_ASSISTANT_WRITE,
                    project_id=project_id,
                ),
            )
            repository.delete_assistant(assistant_id=assistant_uuid)
            return project_id

    async def get_graph_capabilities(
        self,
        *,
        actor: ActorContext,
        graph_id: str,
        project_id: str | None,
    ) -> dict[str, Any]:
        normalized_graph_id = graph_id.strip()
        if not normalized_graph_id:
            raise BadRequestError(
                code="invalid_graph_id",
                message="Graph id is invalid",
            )
        if not project_id:
            raise BadRequestError(
                code="project_scope_required",
                message="project_id is required for assistant capability access",
            )
        self._policy_engine.require(
            actor=actor,
            authorization=AuthorizationRequest(
                permission=PermissionCode.PROJECT_ASSISTANT_READ,
                project_id=project_id,
            ),
        )
        caps = await self._schema_provider.get_graph_capabilities(
            normalized_graph_id,
            actor=actor,
            project_id=project_id,
        )
        return dict(caps) if isinstance(caps, dict) else {}

    async def get_parameter_schema(
        self,
        *,
        actor: ActorContext,
        graph_id: str,
        project_id: str | None,
    ) -> dict[str, Any]:
        normalized_graph_id = graph_id.strip()
        if not normalized_graph_id:
            raise BadRequestError(
                code="invalid_graph_id",
                message="Graph id is invalid",
            )

        if project_id:
            self._policy_engine.require(
                actor=actor,
                authorization=AuthorizationRequest(
                    permission=PermissionCode.PROJECT_ASSISTANT_READ,
                    project_id=project_id,
                ),
            )
        else:
            raise BadRequestError(
                code="project_scope_required",
                message="project_id is required for assistant schema access",
            )

        schema = await self._schema_provider.build_schema(
            normalized_graph_id,
            actor=actor,
            project_id=project_id,
        )
        capabilities = await self._schema_provider.get_graph_capabilities(
            normalized_graph_id,
            actor=actor,
            project_id=project_id,
        )
        caps_dict = dict(capabilities) if isinstance(capabilities, dict) else {}
        return {
            **schema,
            "capabilities": caps_dict,
            "sections": [
                *schema.get("sections", []),
                {
                    "key": "model_resilience",
                    "type": "object",
                    "required": False,
                    "supported": bool(caps_dict.get("model_resilience")),
                    "default": ModelResilienceSettings.disabled().model_dump(
                        mode="json"
                    ),
                    "properties": ModelResilienceSettings.model_json_schema()[
                        "properties"
                    ],
                },
            ],
        }

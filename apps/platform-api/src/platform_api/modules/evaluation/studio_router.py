"""Control-plane HTTP routes for native evaluation studio and internal HMAC bridges."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import mimetypes
import time
from types import SimpleNamespace
from typing import Any, Literal
from uuid import UUID, uuid4

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    Query,
    Request,
    Response,
    status,
)
from starlette.concurrency import run_in_threadpool

from platform_api.core.context.models import ActorContext
from platform_api.core.errors import (
    BadRequestError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
    PlatformApiError,
    ServiceUnavailableError,
)
from platform_api.entrypoints.http.dependencies import get_actor_context
from platform_api.modules.evaluation import (
    patrol_service,
    session_conversion,
    studio_service,
    targets,
)
from platform_api.modules.evaluation.studio_schemas import (
    CaseImportRequest,
    CaseUpsert,
    CronPreviewRequest,
    ExpertRespondRequest,
    ExpertThreadCreateRequest,
    ExpertTurnCancelRequest,
    ExpertTurnStreamRequest,
    FewShotExamplesUpdate,
    HumanReviewCreate,
    ImportCasesFromSuiteRequest,
    MatrixCreate,
    PatrolCreate,
    PatrolUpdate,
    PromoteFewShotRequest,
    PublishVersionRequest,
    ReadinessRequest,
    RunControlRequest,
    RunCreate,
    SandboxFlagRequest,
    SessionsToCasesRequest,
    SessionsToSuiteRequest,
    SourceSessionQuery,
    SuiteCreate,
    SuiteUpdate,
)
from platform_api.modules.iam.application import (
    AuthorizationRequest,
    IamPolicyEngine,
    PermissionCode,
)
from platform_api.modules.identity.actors import load_user_actor
from platform_api.modules.runtime_catalog.application import RuntimeCatalogService
from platform_api.modules.runtime_catalog.infra import (
    SqlAlchemyRuntimeCatalogRepository,
)
from platform_api.modules.runtime_catalog.presentation.http import (
    get_runtime_catalog_service,
)
from platform_api.modules.runtime_gateway.application.service import (
    RuntimeGatewayService,
)
from platform_api.modules.runtime_gateway.presentation.http import (
    _require_project_id,
    _runtime_sse_response,
    build_runtime_gateway_service,
    get_runtime_gateway_service,
)

router = APIRouter(prefix="/api/evaluation", tags=["evaluation-studio"])


def _authorize_project(
    request: Request,
    actor: ActorContext,
    permission: str,
    *,
    project_id: str | None = None,
) -> str:
    pid = project_id or _require_project_id(request)
    IamPolicyEngine().require(
        actor=actor,
        authorization=AuthorizationRequest(permission=permission, project_id=pid),
    )
    return pid


def _verify_internal_hmac(request: Request, purpose: str, raw_body: bytes) -> None:
    secret = request.app.state.settings.runtime_delegation_secret
    stamp = request.headers.get("x-eval-time", "")
    signature = request.headers.get("x-eval-signature", "")
    try:
        timely = abs(time.time() - int(stamp)) <= 60
    except ValueError:
        timely = False
    message = b"\n".join([purpose.encode(), stamp.encode(), raw_body])
    expected = hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()
    if not secret or not timely or not hmac.compare_digest(signature, expected):
        raise ForbiddenError(
            code="evaluation_internal_signature_invalid",
            message="Invalid evaluation internal signature",
        )


@router.get("/studio/suites")
def list_suites(
    request: Request,
    include_archived: bool = False,
    actor: ActorContext = Depends(get_actor_context),
) -> dict[str, Any]:
    pid = _authorize_project(request, actor, PermissionCode.PROJECT_EVALUATION_READ)
    return studio_service.list_suites(
        request.app.state.db_session_factory,
        project_id=pid,
        include_archived=include_archived,
    )


@router.post("/studio/suites", status_code=201)
def create_suite(
    request: Request,
    body: SuiteCreate,
    actor: ActorContext = Depends(get_actor_context),
) -> dict[str, Any]:
    pid = _authorize_project(request, actor, PermissionCode.PROJECT_EVALUATION_MANAGE)
    return studio_service.create_suite(
        request.app.state.db_session_factory,
        project_id=pid,
        actor_id=actor.user_id or "unknown",
        body=body,
    )


@router.patch("/studio/suites/{suite_id}")
def update_suite(
    request: Request,
    suite_id: UUID,
    body: SuiteUpdate,
    actor: ActorContext = Depends(get_actor_context),
) -> dict[str, Any]:
    pid = _authorize_project(request, actor, PermissionCode.PROJECT_EVALUATION_MANAGE)
    return studio_service.update_suite(
        request.app.state.db_session_factory,
        project_id=pid,
        suite_id=str(suite_id),
        body=body,
    )


@router.delete("/studio/suites/{suite_id}")
def delete_suite(
    request: Request,
    suite_id: UUID,
    actor: ActorContext = Depends(get_actor_context),
) -> dict[str, Any]:
    pid = _authorize_project(request, actor, PermissionCode.PROJECT_EVALUATION_MANAGE)
    return studio_service.archive_suite(
        request.app.state.db_session_factory,
        project_id=pid,
        suite_id=str(suite_id),
    )


def _pick_default_copilot_model_id(session_factory: Any) -> str | None:
    from sqlalchemy import select

    from platform_api.modules.runtime_catalog.infra.sqlalchemy.models import (
        RuntimeCatalogModelRecord,
    )

    with session_factory() as session:
        rows = session.scalars(
            select(RuntimeCatalogModelRecord).where(
                RuntimeCatalogModelRecord.enabled.is_(True)
            )
        ).all()
    safe = [r for r in rows if "broken" not in (r.model_name or "").lower()]
    pick = (
        next(
            (
                r
                for r in safe
                if (r.provider or "").lower() == "chickener"
                and "deepseek" in (r.model_name or "").lower()
            ),
            None,
        )
        or next(
            (
                r
                for r in safe
                if (r.provider or "").lower() == "xiaok"
                and "deepseek" in (r.model_name or "").lower()
            ),
            None,
        )
        or (safe[0] if safe else None)
    )
    return str(pick.id) if pick else None


def _build_internal_gateway(
    app: Any,
    actor: ActorContext,
    project_id: str,
    fallback_gateway: RuntimeGatewayService | None = None,
    *,
    tenant_id: str | None = None,
) -> RuntimeGatewayService:
    if get_runtime_gateway_service in app.dependency_overrides:
        if fallback_gateway is not None:
            return fallback_gateway
        return app.dependency_overrides[get_runtime_gateway_service]()
    resolved_tenant = tenant_id or getattr(actor, "tenant_id", None) or "__default"
    req_proxy = SimpleNamespace(
        app=app,
        path_params={},
        state=SimpleNamespace(
            platform_context=SimpleNamespace(
                tenant=SimpleNamespace(tenant_id=resolved_tenant),
                request=SimpleNamespace(
                    request_id=f"eval-bg-{uuid4().hex[:12]}",
                    trace_id=f"eval-bg-{uuid4().hex[:12]}",
                ),
            )
        ),
    )
    return build_runtime_gateway_service(req_proxy, actor, project_id)


def _resolve_project_actor(
    request: Request,
    actor: ActorContext,
    target_project_id: str,
) -> ActorContext:
    if actor.project_role_set(target_project_id):
        return actor
    if actor.principal_type == "user" and actor.user_id:
        factory = getattr(request.app.state, "db_session_factory", None)
        if factory is not None:
            try:
                target_uuid = UUID(str(target_project_id))
                user_uuid = UUID(str(actor.user_id))
            except (ValueError, TypeError):
                target_uuid = None
                user_uuid = None
            if target_uuid is not None and user_uuid is not None:
                from dataclasses import replace

                from platform_api.modules.projects.repository import (
                    SqlAlchemyProjectsRepository,
                )

                with factory() as session:
                    role = SqlAlchemyProjectsRepository(
                        session
                    ).get_project_member_role(
                        project_id=target_uuid,
                        user_id=user_uuid,
                    )
                    if role is not None:
                        return replace(
                            actor,
                            project_roles={
                                **actor.project_roles,
                                target_project_id: (role.value,),
                            },
                        )
    if actor.has_platform_role("platform_super_admin"):
        from dataclasses import replace

        return replace(
            actor,
            project_roles={
                **actor.project_roles,
                target_project_id: ("project_admin",),
            },
        )
    raise ForbiddenError(
        code="project_role_missing",
        message="无权访问目标项目的会话或执行资源。",
    )


def _resolve_project_gateway(
    request: Request,
    actor: ActorContext,
    target_project_id: str,
    default_gateway: RuntimeGatewayService | None = None,
) -> RuntimeGatewayService:
    resolved_actor = _resolve_project_actor(request, actor, target_project_id)
    if (
        get_runtime_gateway_service in request.app.dependency_overrides
        and default_gateway is not None
    ):
        return default_gateway
    return build_runtime_gateway_service(request, resolved_actor, target_project_id)


@router.post("/studio/source-sessions")
async def list_studio_source_sessions(
    request: Request,
    body: SourceSessionQuery,
    actor: ActorContext = Depends(get_actor_context),
    gateway: RuntimeGatewayService = Depends(get_runtime_gateway_service),
) -> dict[str, Any]:
    pid = _authorize_project(request, actor, PermissionCode.PROJECT_EVALUATION_MANAGE)
    source_pid = body.source_project_id or pid
    source_gateway = (
        gateway
        if source_pid == pid
        else _resolve_project_gateway(request, actor, source_pid, gateway)
    )
    return await session_conversion.search_source_sessions(
        source_gateway,
        actor=actor,
        project_id=source_pid,
        agent_id=str(body.agent_id) if body.agent_id else None,
        since=body.since,
        until=body.until,
        status=body.status,
        offset=body.offset,
    )


@router.get("/studio/bad-case-candidates")
async def list_bad_case_candidates(
    request: Request,
    source_project_id: str | None = None,
    days: int = Query(default=7, ge=1, le=90),
    include_converted: bool = Query(default=False),
    actor: ActorContext = Depends(get_actor_context),
    gateway: RuntimeGatewayService = Depends(get_runtime_gateway_service),
) -> dict[str, Any]:
    pid = _authorize_project(request, actor, PermissionCode.PROJECT_EVALUATION_MANAGE)
    source_pid = (source_project_id or "").strip() or pid
    source_gateway = (
        gateway
        if source_pid == pid
        else _resolve_project_gateway(request, actor, source_pid, gateway)
    )
    known = await run_in_threadpool(
        studio_service.list_known_eval_thread_ids,
        request.app.state.db_session_factory,
        project_id=pid,
    )
    return await session_conversion.find_bad_case_candidates(
        source_gateway,
        actor=actor,
        project_id=source_pid,
        days=days,
        converted_thread_ids=known["converted_thread_ids"],
        eval_run_thread_ids=known["eval_run_thread_ids"],
        include_converted=include_converted,
    )


async def _execute_sessions_conversion(
    request: Request,
    response: Response,
    background_tasks: BackgroundTasks,
    actor: ActorContext,
    gateway: RuntimeGatewayService,
    *,
    project_id: str,
    source_project_id: str,
    suite: dict[str, Any],
    thread_ids: list[str],
    mode: str,
    on_conflict: str,
    model_id: str | None,
    request_id: UUID | None,
    data_class: str,
    instruction: str,
    success_status_code: int,
) -> dict[str, Any]:
    source_gateway = (
        gateway
        if source_project_id == project_id
        else _resolve_project_gateway(request, actor, source_project_id, gateway)
    )
    suite_id = str(suite["id"])
    suite_name = str(suite["name"])
    default_graph_id = str(suite.get("default_graph_id") or "dearflow_agent")

    if mode == "ai_copilot":
        resolved_model_id = model_id or await run_in_threadpool(
            _pick_default_copilot_model_id, request.app.state.db_session_factory
        )
        copilot_gateway = _resolve_project_gateway(request, actor, project_id, gateway)
        task_store = session_conversion.get_conversion_task_store(request.app.state)
        task, reused = task_store.create_or_get(
            project_id=project_id,
            actor_id=actor.user_id or "unknown",
            suite_id=suite_id,
            suite_name=suite_name,
            thread_ids=thread_ids,
            request_id=str(request_id) if request_id else None,
        )
        if not reused:
            app_ref = request.app
            ctx_tenant = getattr(
                getattr(
                    getattr(request.state, "platform_context", None), "tenant", None
                ),
                "tenant_id",
                None,
            )
            background_tasks.add_task(
                session_conversion.run_ai_copilot_conversion_background,
                session_factory=request.app.state.db_session_factory,
                task_store=task_store,
                task_id=task["task_id"],
                actor=actor,
                project_id=project_id,
                source_project_id=source_pid
                if (source_pid := source_project_id)
                else project_id,
                suite_id=suite_id,
                suite_name=suite_name,
                default_graph_id=default_graph_id,
                thread_ids=thread_ids,
                source_gateway=source_gateway,
                copilot_gateway=copilot_gateway,
                gateway_refresher=lambda: _build_internal_gateway(
                    app_ref,
                    actor,
                    project_id,
                    copilot_gateway,
                    tenant_id=ctx_tenant,
                ),
                model_id=resolved_model_id,
                data_class=data_class,
                instruction=instruction,
            )
        response.status_code = status.HTTP_202_ACCEPTED
        return {
            "status": "accepted",
            "mode": "ai_copilot",
            "reused": reused,
            "task_id": task["task_id"],
            "suite_id": suite_id,
            "suite_name": suite_name,
            "poll_url": f"/api/evaluation/studio/session-conversions/{task['task_id']}",
            "action_url": f"/workspace/projects/{project_id}/evaluation/{suite_id}",
            "message": "AI 出题专家正在后台脱敏整理会话并生成测试用例，完成后将通过通知中心提醒您。",
        }

    snapshots, failures = await session_conversion.snapshot_and_sanitize_sessions(
        source_gateway,
        actor=actor,
        source_project_id=source_project_id,
        thread_ids=thread_ids,
        data_class=data_class,
    )
    existing_detail = await run_in_threadpool(
        studio_service.get_suite_detail,
        request.app.state.db_session_factory,
        project_id=project_id,
        suite_id=suite_id,
    )
    existing_keys = {c["case_key"] for c in existing_detail.get("cases") or []}
    imported_cases, skipped_keys = session_conversion.build_quick_cases_from_snapshots(
        snapshots,
        source_project_id=source_project_id,
        existing_keys=existing_keys,
        on_conflict=on_conflict,
    )
    if imported_cases:
        await run_in_threadpool(
            studio_service.import_cases,
            request.app.state.db_session_factory,
            project_id=project_id,
            suite_id=suite_id,
            items=imported_cases,
        )
    detail = await run_in_threadpool(
        studio_service.get_suite_detail,
        request.app.state.db_session_factory,
        project_id=project_id,
        suite_id=suite_id,
    )
    response.status_code = success_status_code
    return {
        **detail,
        "imported": len(imported_cases),
        "skipped": skipped_keys,
        "failures": failures,
        "imported_keys": [c.case_key for c in imported_cases],
    }


@router.post("/studio/suites/from-sessions", status_code=201)
async def create_suite_from_sessions(
    request: Request,
    response: Response,
    body: SessionsToSuiteRequest,
    background_tasks: BackgroundTasks,
    actor: ActorContext = Depends(get_actor_context),
    gateway: RuntimeGatewayService = Depends(get_runtime_gateway_service),
) -> dict[str, Any]:
    pid = _authorize_project(request, actor, PermissionCode.PROJECT_EVALUATION_MANAGE)
    source_pid = body.source_project_id or pid
    suite = await run_in_threadpool(
        studio_service.create_suite,
        request.app.state.db_session_factory,
        project_id=pid,
        actor_id=actor.user_id or "unknown",
        body=SuiteCreate(
            name=body.name,
            description=body.description or f"由 {len(body.thread_ids)} 条会话脱敏沉淀",
            suite_type=body.suite_type,
            source_project_id=source_pid,
            default_graph_id=body.default_graph_id,
        ),
    )
    return await _execute_sessions_conversion(
        request,
        response,
        background_tasks,
        actor,
        gateway,
        project_id=pid,
        source_project_id=source_pid,
        suite=suite,
        thread_ids=body.thread_ids,
        mode=body.mode,
        on_conflict="rename",
        model_id=body.model_id,
        request_id=body.request_id,
        data_class=body.data_class,
        instruction=body.instruction,
        success_status_code=status.HTTP_201_CREATED,
    )


@router.post("/studio/suites/{suite_id}/cases/from-sessions")
async def append_cases_from_sessions(
    request: Request,
    response: Response,
    suite_id: UUID,
    body: SessionsToCasesRequest,
    background_tasks: BackgroundTasks,
    actor: ActorContext = Depends(get_actor_context),
    gateway: RuntimeGatewayService = Depends(get_runtime_gateway_service),
) -> dict[str, Any]:
    pid = _authorize_project(request, actor, PermissionCode.PROJECT_EVALUATION_MANAGE)
    detail = await run_in_threadpool(
        studio_service.get_suite_detail,
        request.app.state.db_session_factory,
        project_id=pid,
        suite_id=str(suite_id),
    )
    source_pid = body.source_project_id or pid
    return await _execute_sessions_conversion(
        request,
        response,
        background_tasks,
        actor,
        gateway,
        project_id=pid,
        source_project_id=source_pid,
        suite=detail["suite"],
        thread_ids=body.thread_ids,
        mode=body.mode,
        on_conflict=body.on_conflict,
        model_id=body.model_id,
        request_id=body.request_id,
        data_class=body.data_class,
        instruction=body.instruction,
        success_status_code=status.HTTP_200_OK,
    )


@router.get("/studio/session-conversions/{task_id}")
def get_session_conversion_status(
    request: Request,
    task_id: str,
    actor: ActorContext = Depends(get_actor_context),
) -> dict[str, Any]:
    pid = _authorize_project(request, actor, PermissionCode.PROJECT_EVALUATION_READ)
    task = session_conversion.get_conversion_task_store(request.app.state).get(
        task_id, project_id=pid
    )
    if task is None:
        raise NotFoundError(
            code="eval_conversion_task_not_found",
            message="未找到该会话转换任务（可能已过期，请直接查看评测集或通知中心）。",
        )
    return task


@router.post("/studio/suites/{suite_id}/cases/import")
def import_suite_cases(
    request: Request,
    suite_id: UUID,
    body: CaseImportRequest,
    actor: ActorContext = Depends(get_actor_context),
) -> dict[str, Any]:
    pid = _authorize_project(request, actor, PermissionCode.PROJECT_EVALUATION_MANAGE)
    return studio_service.import_cases(
        request.app.state.db_session_factory,
        project_id=pid,
        suite_id=str(suite_id),
        items=body.items,
    )


@router.post("/studio/suites/{suite_id}/cases/import-from-suite")
def import_cases_from_suite(
    request: Request,
    suite_id: UUID,
    body: ImportCasesFromSuiteRequest,
    actor: ActorContext = Depends(get_actor_context),
) -> dict[str, Any]:
    pid = _authorize_project(request, actor, PermissionCode.PROJECT_EVALUATION_MANAGE)
    return studio_service.import_cases_from_suite(
        request.app.state.db_session_factory,
        project_id=pid,
        suite_id=str(suite_id),
        source_suite_id=str(body.source_suite_id),
        case_keys=body.case_keys,
        on_conflict=body.on_conflict,
    )


@router.get("/studio/suites/{suite_id}")
def get_suite(
    request: Request,
    suite_id: UUID,
    actor: ActorContext = Depends(get_actor_context),
) -> dict[str, Any]:
    pid = _authorize_project(request, actor, PermissionCode.PROJECT_EVALUATION_READ)
    return studio_service.get_suite_detail(
        request.app.state.db_session_factory,
        project_id=pid,
        suite_id=str(suite_id),
    )


@router.put("/studio/suites/{suite_id}/cases")
def upsert_case(
    request: Request,
    suite_id: UUID,
    body: CaseUpsert,
    actor: ActorContext = Depends(get_actor_context),
) -> dict[str, Any]:
    pid = _authorize_project(request, actor, PermissionCode.PROJECT_EVALUATION_MANAGE)
    return studio_service.upsert_case(
        request.app.state.db_session_factory,
        project_id=pid,
        suite_id=str(suite_id),
        body=body,
    )


@router.delete("/studio/suites/{suite_id}/cases/{case_key}")
def delete_case(
    request: Request,
    suite_id: UUID,
    case_key: str,
    actor: ActorContext = Depends(get_actor_context),
) -> dict[str, Any]:
    pid = _authorize_project(request, actor, PermissionCode.PROJECT_EVALUATION_MANAGE)
    return studio_service.delete_case(
        request.app.state.db_session_factory,
        project_id=pid,
        suite_id=str(suite_id),
        case_key=case_key,
    )


@router.post("/studio/suites/{suite_id}/publish", status_code=201)
def publish_suite(
    request: Request,
    suite_id: UUID,
    _body: PublishVersionRequest,
    actor: ActorContext = Depends(get_actor_context),
) -> dict[str, Any]:
    pid = _authorize_project(request, actor, PermissionCode.PROJECT_EVALUATION_MANAGE)
    return studio_service.publish_suite_version(
        request.app.state.db_session_factory,
        project_id=pid,
        suite_id=str(suite_id),
        actor_id=actor.user_id or "unknown",
    )


@router.post("/studio/readiness")
async def readiness_check(
    request: Request,
    body: ReadinessRequest,
    actor: ActorContext = Depends(get_actor_context),
    gateway: RuntimeGatewayService = Depends(get_runtime_gateway_service),
) -> dict[str, Any]:
    pid = _authorize_project(request, actor, PermissionCode.PROJECT_EVALUATION_EXECUTE)
    detail = await run_in_threadpool(
        studio_service.get_suite_detail,
        request.app.state.db_session_factory,
        project_id=pid,
        suite_id=str(body.suite_id),
    )
    cases = studio_service.filter_cases_by_scope(
        detail["cases"],
        case_keys=body.case_keys,
        split_filter=body.split_filter,
    )
    target_actor = _resolve_project_actor(request, actor, body.target_project_id)
    target_gateway = _resolve_project_gateway(
        request, target_actor, body.target_project_id, gateway
    )
    return await targets.check_readiness(
        target_gateway,
        request.app.state.db_session_factory,
        actor=target_actor,
        target_project_id=body.target_project_id,
        agent_id=body.agent_id,
        model_id=body.model_id,
        judge_model_id=body.judge_model_id,
        embedding_model_id=body.embedding_model_id,
        suite_cases=cases,
        eval_project_id=request.app.state.settings.evaluation_project_id,
    )


async def _prepare_and_create_eval_run(
    request: Request,
    *,
    owner_project_id: str,
    actor: ActorContext,
    gateway: RuntimeGatewayService,
    body: RunCreate,
    trigger_type: str = "manual",
    patrol_schedule_id: str | None = None,
) -> dict[str, Any]:
    detail = await run_in_threadpool(
        studio_service.get_suite_detail,
        request.app.state.db_session_factory,
        project_id=owner_project_id,
        suite_id=str(body.suite_id),
    )
    suite_cases = studio_service.filter_cases_by_scope(
        detail["cases"],
        case_keys=body.case_keys,
        split_filter=getattr(body, "split_filter", "all") or "all",
    )
    target_actor = _resolve_project_actor(request, actor, body.target_project_id)
    target_gateway = _resolve_project_gateway(
        request, target_actor, body.target_project_id, gateway
    )
    readiness = await targets.check_readiness(
        target_gateway,
        request.app.state.db_session_factory,
        actor=target_actor,
        target_project_id=body.target_project_id,
        agent_id=body.agent_id,
        model_id=body.model_id,
        judge_model_id=body.judge_model_id,
        embedding_model_id=body.embedding_model_id,
        suite_cases=suite_cases,
        eval_project_id=request.app.state.settings.evaluation_project_id,
    )
    if not readiness.get("contract_ok", True):
        raise ServiceUnavailableError(
            code="evaluation_contract_unavailable",
            message=readiness.get("contract_warning")
            or "执行环境缺少可用的评测版本与证据契约。",
        )
    if not readiness["is_sandbox"] and not body.confirm_non_sandbox:
        raise BadRequestError(
            code="eval_non_sandbox_confirmation_required",
            message=readiness["sandbox_warning"] or "请确认在非专用靶场项目执行评测。",
        )
    if readiness["missing_models"]:
        raise BadRequestError(
            code="eval_model_unavailable",
            message="所选裁判或向量模型不可用。",
        )
    incompatible_keys = {c["case_key"] for c in readiness["incompatible_cases"]}
    if incompatible_keys and not body.skip_incompatible:
        raise BadRequestError(
            code="eval_graph_capability_mismatch",
            message="存在与目标Agent能力不兼容的用例，请确认跳过或切换Agent。",
        )
    snap = await targets.snapshot(
        target_gateway,
        target_actor,
        body.target_project_id,
        targets.TargetRequest(agent_id=body.agent_id, model_id=body.model_id),
    )
    snap["judge_position_swap"] = bool(getattr(body, "judge_position_swap", False))
    snap["judge_reason_language"] = getattr(body, "judge_reason_language", "zh")
    return await run_in_threadpool(
        studio_service.create_run_record,
        request.app.state.db_session_factory,
        owner_project_id=owner_project_id,
        actor_id=actor.user_id or "unknown",
        body=body,
        target_snapshot=snap,
        incompatible_keys=incompatible_keys if body.skip_incompatible else None,
        trigger_type=trigger_type,
        patrol_schedule_id=patrol_schedule_id,
    )


@router.post("/studio/runs", status_code=201)
async def create_run(
    request: Request,
    body: RunCreate,
    actor: ActorContext = Depends(get_actor_context),
    gateway: RuntimeGatewayService = Depends(get_runtime_gateway_service),
) -> dict[str, Any]:
    pid = _authorize_project(request, actor, PermissionCode.PROJECT_EVALUATION_EXECUTE)
    return await _prepare_and_create_eval_run(
        request,
        owner_project_id=pid,
        actor=actor,
        gateway=gateway,
        body=body,
        trigger_type="manual",
    )


@router.post("/studio/runs/matrix", status_code=201)
async def create_matrix_runs(
    request: Request,
    body: MatrixCreate,
    actor: ActorContext = Depends(get_actor_context),
    gateway: RuntimeGatewayService = Depends(get_runtime_gateway_service),
) -> dict[str, Any]:
    pid = _authorize_project(request, actor, PermissionCode.PROJECT_EVALUATION_EXECUTE)
    target_actor = _resolve_project_actor(request, actor, body.target_project_id)
    target_gateway = _resolve_project_gateway(
        request, target_actor, body.target_project_id, gateway
    )
    group_id = str(uuid4())
    runs = []
    for variant in body.variants:
        single = RunCreate(
            suite_id=body.suite_id,
            version_id=body.version_id,
            target_project_id=body.target_project_id,
            agent_id=variant.agent_id,
            model_id=variant.model_id,
            judge_model_id=body.judge_model_id,
            embedding_model_id=body.embedding_model_id,
            mode="matrix",
            concurrency=body.concurrency,
            repeat_k=body.repeat_k,
            confirm_non_sandbox=body.confirm_non_sandbox,
            skip_incompatible=True,
            judge_position_swap=body.judge_position_swap,
            judge_reason_language=body.judge_reason_language,
            case_keys=body.case_keys,
            split_filter=body.split_filter,
        )
        snap = await targets.snapshot(
            target_gateway,
            target_actor,
            body.target_project_id,
            targets.TargetRequest(agent_id=variant.agent_id, model_id=variant.model_id),
        )
        snap["judge_position_swap"] = bool(body.judge_position_swap)
        snap["judge_reason_language"] = body.judge_reason_language
        run = await run_in_threadpool(
            studio_service.create_run_record,
            request.app.state.db_session_factory,
            owner_project_id=pid,
            actor_id=actor.user_id or "unknown",
            body=single,
            target_snapshot=snap,
            matrix_group_id=group_id,
        )
        runs.append(run)
    return {"matrix_group_id": group_id, "runs": runs}


@router.get("/studio/runs")
def list_runs(
    request: Request,
    suite_id: UUID | None = None,
    actor: ActorContext = Depends(get_actor_context),
) -> dict[str, Any]:
    pid = _authorize_project(request, actor, PermissionCode.PROJECT_EVALUATION_READ)
    return studio_service.list_runs(
        request.app.state.db_session_factory,
        project_id=pid,
        suite_id=str(suite_id) if suite_id else None,
    )


@router.get("/studio/runs/compare")
def compare_runs(
    request: Request,
    baseline_id: UUID,
    candidate_id: UUID,
    actor: ActorContext = Depends(get_actor_context),
) -> dict[str, Any]:
    pid = _authorize_project(request, actor, PermissionCode.PROJECT_EVALUATION_READ)
    return studio_service.compare_runs(
        request.app.state.db_session_factory,
        project_id=pid,
        baseline_id=str(baseline_id),
        candidate_id=str(candidate_id),
    )


@router.get("/studio/runs/{run_id}")
def get_run(
    request: Request,
    run_id: UUID,
    actor: ActorContext = Depends(get_actor_context),
) -> dict[str, Any]:
    pid = _authorize_project(request, actor, PermissionCode.PROJECT_EVALUATION_READ)
    return studio_service.get_run_detail(
        request.app.state.db_session_factory,
        project_id=pid,
        run_id=str(run_id),
    )


@router.delete("/studio/runs/{run_id}")
async def delete_run(
    request: Request,
    run_id: UUID,
    actor: ActorContext = Depends(get_actor_context),
) -> dict[str, Any]:
    pid = _authorize_project(request, actor, PermissionCode.PROJECT_EVALUATION_MANAGE)
    result = await run_in_threadpool(
        studio_service.delete_run,
        request.app.state.db_session_factory,
        project_id=pid,
        run_id=str(run_id),
    )
    target_pid = str(result.pop("target_project_id", "") or pid)
    thread_ids = result.pop("thread_ids", None) or []
    if thread_ids:
        target_actor = await run_in_threadpool(
            load_user_actor,
            session_factory=request.app.state.db_session_factory,
            user_id=actor.user_id,
            project_id=target_pid,
        )
        if target_actor is not None:
            gateway = build_runtime_gateway_service(request, target_actor, target_pid)
            for tid in thread_ids:
                try:
                    await gateway.delete_thread(
                        actor=target_actor,
                        project_id=target_pid,
                        thread_id=str(tid),
                    )
                except Exception:  # noqa: BLE001
                    pass
    return result


@router.get("/studio/runs/{run_id}/logs")
def get_run_logs(
    request: Request,
    run_id: UUID,
    after_seq: int = 0,
    limit: int = 200,
    case_key: str | None = None,
    level: Literal["INFO", "WARN", "ERROR"] | None = None,
    actor: ActorContext = Depends(get_actor_context),
) -> dict[str, Any]:
    pid = _authorize_project(request, actor, PermissionCode.PROJECT_EVALUATION_READ)
    return studio_service.get_run_logs(
        request.app.state.db_session_factory,
        project_id=pid,
        run_id=str(run_id),
        after_seq=after_seq,
        limit=limit,
        case_key=case_key,
        level=level,
    )


@router.post("/studio/runs/{run_id}/control")
def control_run(
    request: Request,
    run_id: UUID,
    body: RunControlRequest,
    actor: ActorContext = Depends(get_actor_context),
) -> dict[str, Any]:
    pid = _authorize_project(request, actor, PermissionCode.PROJECT_EVALUATION_EXECUTE)
    return studio_service.control_run(
        request.app.state.db_session_factory,
        project_id=pid,
        run_id=str(run_id),
        action=body.action,
    )


@router.get("/studio/runs/{run_id}/review-sample")
def sample_run_reviews(
    request: Request,
    run_id: UUID,
    ratio: float = Query(default=0.15, ge=0.05, le=1.0),
    blind: bool = Query(default=True),
    include_reviewed: bool = Query(default=False),
    actor: ActorContext = Depends(get_actor_context),
) -> dict[str, Any]:
    pid = _authorize_project(request, actor, PermissionCode.PROJECT_EVALUATION_REVIEW)
    return studio_service.sample_reviews_for_run(
        request.app.state.db_session_factory,
        project_id=pid,
        run_id=str(run_id),
        ratio=ratio,
        blind=blind,
        include_reviewed=include_reviewed,
    )


@router.get("/studio/reviews")
def list_reviews(
    request: Request,
    suite_id: UUID | None = None,
    run_id: UUID | None = None,
    verdict: Literal["pass", "fail"] | None = None,
    override_only: bool = False,
    actor: ActorContext = Depends(get_actor_context),
) -> dict[str, Any]:
    pid = _authorize_project(request, actor, PermissionCode.PROJECT_EVALUATION_READ)
    return studio_service.list_human_reviews(
        request.app.state.db_session_factory,
        project_id=pid,
        suite_id=str(suite_id) if suite_id else None,
        run_id=str(run_id) if run_id else None,
        verdict=verdict,
        override_only=override_only,
    )


@router.get("/studio/suites/{suite_id}/few-shots")
def list_suite_few_shots(
    request: Request,
    suite_id: UUID,
    actor: ActorContext = Depends(get_actor_context),
) -> dict[str, Any]:
    pid = _authorize_project(request, actor, PermissionCode.PROJECT_EVALUATION_READ)
    return studio_service.list_suite_few_shots(
        request.app.state.db_session_factory,
        project_id=pid,
        suite_id=str(suite_id),
    )


@router.patch("/studio/suites/{suite_id}/cases/{case_key}/few-shots")
def update_case_few_shots(
    request: Request,
    suite_id: UUID,
    case_key: str,
    body: FewShotExamplesUpdate,
    actor: ActorContext = Depends(get_actor_context),
) -> dict[str, Any]:
    pid = _authorize_project(request, actor, PermissionCode.PROJECT_EVALUATION_MANAGE)
    return studio_service.update_case_few_shots(
        request.app.state.db_session_factory,
        project_id=pid,
        suite_id=str(suite_id),
        case_key=case_key,
        body=body,
    )


@router.post("/studio/run-cases/{run_case_id}/review", status_code=201)
def review_run_case(
    request: Request,
    run_case_id: UUID,
    body: HumanReviewCreate,
    actor: ActorContext = Depends(get_actor_context),
) -> dict[str, Any]:
    pid = _authorize_project(request, actor, PermissionCode.PROJECT_EVALUATION_REVIEW)
    return studio_service.submit_human_review(
        request.app.state.db_session_factory,
        project_id=pid,
        run_case_id=str(run_case_id),
        actor_id=actor.user_id or "unknown",
        body=body,
    )


@router.patch("/studio/reviews/{review_id}")
def update_review(
    request: Request,
    review_id: UUID,
    body: HumanReviewCreate,
    actor: ActorContext = Depends(get_actor_context),
) -> dict[str, Any]:
    pid = _authorize_project(request, actor, PermissionCode.PROJECT_EVALUATION_REVIEW)
    return studio_service.update_human_review(
        request.app.state.db_session_factory,
        project_id=pid,
        review_id=str(review_id),
        actor_id=actor.user_id or "unknown",
        body=body,
    )


@router.delete("/studio/reviews/{review_id}")
def delete_review(
    request: Request,
    review_id: UUID,
    actor: ActorContext = Depends(get_actor_context),
) -> dict[str, Any]:
    pid = _authorize_project(request, actor, PermissionCode.PROJECT_EVALUATION_REVIEW)
    return studio_service.delete_human_review(
        request.app.state.db_session_factory,
        project_id=pid,
        review_id=str(review_id),
    )


@router.post("/studio/run-cases/{run_case_id}/promote-few-shot")
def promote_run_case_few_shot(
    request: Request,
    run_case_id: UUID,
    body: PromoteFewShotRequest,
    actor: ActorContext = Depends(get_actor_context),
) -> dict[str, Any]:
    pid = _authorize_project(request, actor, PermissionCode.PROJECT_EVALUATION_MANAGE)
    return studio_service.promote_few_shot_example(
        request.app.state.db_session_factory,
        project_id=pid,
        run_case_id=str(run_case_id),
        body=body,
    )


@router.put("/studio/sandbox")
def set_sandbox(
    request: Request,
    body: SandboxFlagRequest,
    actor: ActorContext = Depends(get_actor_context),
) -> dict[str, Any]:
    pid = _authorize_project(request, actor, PermissionCode.PROJECT_EVALUATION_MANAGE)
    return studio_service.set_sandbox_flag(
        request.app.state.db_session_factory,
        project_id=pid,
        actor_id=actor.user_id or "unknown",
        is_sandbox=body.is_sandbox,
    )


@router.get("/studio/patrols")
def list_patrols(
    request: Request,
    actor: ActorContext = Depends(get_actor_context),
) -> dict[str, Any]:
    pid = _authorize_project(request, actor, PermissionCode.PROJECT_EVALUATION_READ)
    return patrol_service.list_patrols(
        request.app.state.db_session_factory, project_id=pid
    )


@router.post("/studio/patrols", status_code=201)
def create_patrol(
    request: Request,
    body: PatrolCreate,
    actor: ActorContext = Depends(get_actor_context),
) -> dict[str, Any]:
    pid = _authorize_project(request, actor, PermissionCode.PROJECT_EVALUATION_MANAGE)
    return patrol_service.create_patrol(
        request.app.state.db_session_factory,
        project_id=pid,
        actor_id=actor.user_id or "unknown",
        body=body,
    )


@router.post("/studio/patrols/cron-preview")
def preview_patrol_cron(
    request: Request,
    body: CronPreviewRequest,
    actor: ActorContext = Depends(get_actor_context),
) -> dict[str, Any]:
    _authorize_project(request, actor, PermissionCode.PROJECT_EVALUATION_READ)
    return patrol_service.preview_cron_runs(
        body.cron_expr, body.timezone, count=body.count
    )


@router.patch("/studio/patrols/{schedule_id}")
def update_patrol(
    request: Request,
    schedule_id: UUID,
    body: PatrolUpdate,
    actor: ActorContext = Depends(get_actor_context),
) -> dict[str, Any]:
    pid = _authorize_project(request, actor, PermissionCode.PROJECT_EVALUATION_MANAGE)
    return patrol_service.update_patrol(
        request.app.state.db_session_factory,
        project_id=pid,
        schedule_id=str(schedule_id),
        body=body,
    )


@router.delete("/studio/patrols/{schedule_id}")
def delete_patrol(
    request: Request,
    schedule_id: UUID,
    actor: ActorContext = Depends(get_actor_context),
) -> dict[str, Any]:
    pid = _authorize_project(request, actor, PermissionCode.PROJECT_EVALUATION_MANAGE)
    return patrol_service.delete_patrol(
        request.app.state.db_session_factory,
        project_id=pid,
        schedule_id=str(schedule_id),
    )


async def _dispatch_patrol_schedule(
    request: Request,
    *,
    schedule_id: str,
    owner_project_id: str | None,
    actor: ActorContext,
    advance_schedule: bool,
    gateway: RuntimeGatewayService | None = None,
) -> dict[str, Any]:
    prep = await run_in_threadpool(
        patrol_service.load_patrol_dispatch_context,
        request.app.state.db_session_factory,
        schedule_id=schedule_id,
        project_id=owner_project_id,
        advance_schedule=advance_schedule,
    )
    if prep.get("overlap_skipped"):
        return {
            "status": "skipped_overlap",
            "active_run_id": prep["active_run_id"],
            "schedule": prep["schedule"],
        }
    sched = prep["schedule"]
    resolved_gateway = gateway or build_runtime_gateway_service(
        request, actor, sched["target_project_id"]
    )
    run_body = RunCreate(
        suite_id=UUID(sched["suite_id"]),
        version_id=UUID(prep["resolved_version_id"]),
        target_project_id=sched["target_project_id"],
        agent_id=UUID(sched["target_agent_id"]),
        model_id=UUID(sched["target_model_id"]),
        judge_model_id=(
            UUID(sched["judge_model_id"]) if sched.get("judge_model_id") else None
        ),
        embedding_model_id=(
            UUID(sched["embedding_model_id"])
            if sched.get("embedding_model_id")
            else None
        ),
        mode="regression",
        concurrency=int(sched.get("concurrency") or 2),
        repeat_k=int(sched.get("repeat_k") or 1),
        confirm_non_sandbox=bool(sched.get("confirm_non_sandbox", False)),
        skip_incompatible=bool(sched.get("skip_incompatible", True)),
        case_keys=list(sched.get("case_keys") or []) or None,
        split_filter=(
            sched.get("split_filter")
            if sched.get("split_filter") in {"all", "dev", "holdout"}
            else "all"
        ),
    )
    run = await _prepare_and_create_eval_run(
        request,
        owner_project_id=sched["owner_project_id"],
        actor=actor,
        gateway=resolved_gateway,
        body=run_body,
        trigger_type="patrol",
        patrol_schedule_id=sched["id"],
    )
    updated_sched = await run_in_threadpool(
        patrol_service.mark_patrol_dispatched,
        request.app.state.db_session_factory,
        schedule_id=sched["id"],
        run_id=run["id"],
        note=(
            f"v{prep['resolved_version_num']} 巡检已入队 #{run['id'][:8]}"
            if advance_schedule
            else f"已手动触发 v{prep['resolved_version_num']} 巡检 #{run['id'][:8]}"
        ),
    )
    return {"status": "dispatched", "run": run, "schedule": updated_sched}


@router.post("/studio/patrols/{schedule_id}/trigger", status_code=201)
async def trigger_patrol(
    request: Request,
    schedule_id: UUID,
    actor: ActorContext = Depends(get_actor_context),
    gateway: RuntimeGatewayService = Depends(get_runtime_gateway_service),
) -> dict[str, Any]:
    pid = _authorize_project(request, actor, PermissionCode.PROJECT_EVALUATION_MANAGE)
    return await _dispatch_patrol_schedule(
        request,
        schedule_id=str(schedule_id),
        owner_project_id=pid,
        actor=actor,
        advance_schedule=False,
        gateway=gateway,
    )


@router.post("/internal/judge-model-config")
async def internal_judge_model_config(
    request: Request,
    catalog: RuntimeCatalogService = Depends(get_runtime_catalog_service),
) -> dict[str, Any]:
    raw = await request.body()
    _verify_internal_hmac(request, "judge-model-config", raw)
    payload = json.loads(raw or b"{}")
    project_id = str(payload.get("project_id") or "")
    model_id = str(payload.get("model_id") or "")
    if not project_id or not model_id:
        raise BadRequestError(
            code="eval_model_params_required",
            message="project_id and model_id required",
        )

    def _resolve():
        with request.app.state.db_session_factory() as session:
            repo = SqlAlchemyRuntimeCatalogRepository(session)
            return catalog._model_connection(repo, model_id, project_id)

    return await run_in_threadpool(_resolve)


@router.post("/internal/copilot-context")
async def internal_copilot_context(request: Request) -> dict[str, Any]:
    raw = await request.body()
    _verify_internal_hmac(request, "copilot-context", raw)
    payload = json.loads(raw or b"{}")
    detail = await run_in_threadpool(
        studio_service.get_suite_detail,
        request.app.state.db_session_factory,
        project_id=str(payload["project_id"]),
        suite_id=str(payload["suite_id"]),
    )
    filter_keys = set(str(k) for k in (payload.get("case_keys") or []) if k)
    if filter_keys:
        detail["cases"] = [
            c for c in detail["cases"] if c.get("case_key") in filter_keys
        ]
    return detail


@router.post("/internal/copilot-suites")
async def internal_copilot_suites(request: Request) -> dict[str, Any]:
    raw = await request.body()
    _verify_internal_hmac(request, "copilot-suites", raw)
    payload = json.loads(raw or b"{}")
    return await run_in_threadpool(
        studio_service.copilot_list_suites,
        request.app.state.db_session_factory,
        project_id=str(payload["project_id"]),
    )


@router.post("/internal/copilot-capabilities")
async def internal_copilot_capabilities(request: Request) -> dict[str, Any]:
    raw = await request.body()
    _verify_internal_hmac(request, "copilot-capabilities", raw)
    payload = json.loads(raw or b"{}")
    return await run_in_threadpool(
        studio_service.copilot_list_capabilities,
        request.app.state.db_session_factory,
        project_id=str(payload["project_id"]),
    )


@router.post("/internal/copilot-failures")
async def internal_copilot_failures(request: Request) -> dict[str, Any]:
    raw = await request.body()
    _verify_internal_hmac(request, "copilot-failures", raw)
    payload = json.loads(raw or b"{}")
    return await run_in_threadpool(
        studio_service.copilot_list_failures,
        request.app.state.db_session_factory,
        project_id=str(payload["project_id"]),
        suite_id=payload.get("suite_id"),
        run_id=payload.get("run_id"),
        limit=min(50, max(1, int(payload.get("limit") or 20))),
    )


@router.post("/internal/copilot-save-cases")
async def internal_copilot_save_cases(request: Request) -> dict[str, Any]:
    raw = await request.body()
    _verify_internal_hmac(request, "copilot-save-cases", raw)
    payload = json.loads(raw or b"{}")
    mode = str(payload.get("mode") or "create_only")
    items = list(payload.get("items") or [])
    if mode == "create_only":
        # 新建 Case 时禁止 AI 凭空捏造 L2 裁判标尺（few_shot_examples 仅由人工在结果页沉淀）
        for item in items:
            if isinstance(item, dict) and isinstance(item.get("metrics"), list):
                for m in item["metrics"]:
                    if isinstance(m, dict) and isinstance(m.get("params"), dict):
                        m["params"].pop("few_shot_examples", None)
    return await run_in_threadpool(
        studio_service.copilot_save_cases,
        request.app.state.db_session_factory,
        project_id=str(payload["project_id"]),
        suite_id=str(payload["suite_id"]),
        items=items,
        mode=mode,
    )


@router.post("/internal/copilot-session-snapshot")
async def internal_copilot_session_snapshot(request: Request) -> dict[str, Any]:
    raw = await request.body()
    _verify_internal_hmac(request, "copilot-session-snapshot", raw)
    payload = json.loads(raw or b"{}")
    project_id = str(payload["project_id"])
    source_project_id = str(payload.get("source_project_id") or project_id)
    actor_id = str(payload.get("actor_id") or "")
    raw_tids = [
        str(t).strip() for t in (payload.get("thread_ids") or []) if str(t).strip()
    ]
    if not raw_tids or len(raw_tids) > 10:
        raise BadRequestError(
            code="copilot_thread_ids_invalid",
            message="请提供 1 到 10 个有效的会话 thread_id。",
        )
    actor = await run_in_threadpool(
        load_user_actor,
        session_factory=request.app.state.db_session_factory,
        user_id=actor_id,
        project_id=source_project_id,
    )
    if actor is None or (
        not actor.project_role_set(source_project_id)
        and not actor.has_platform_role("platform_super_admin")
    ):
        raise ForbiddenError(
            code="copilot_source_access_denied",
            message="操作用户无权读取来源项目的会话内容。",
        )

    gateway = _build_internal_gateway(request.app, actor, source_project_id)

    snapshots, failures = await session_conversion.snapshot_and_sanitize_sessions(
        gateway,
        actor=actor,
        source_project_id=source_project_id,
        thread_ids=raw_tids,
        data_class=str(payload.get("data_class") or "business"),
    )
    return {
        "source_project_id": source_project_id,
        "snapshots": snapshots,
        "failures": failures,
    }


@router.post("/internal/copilot-trial-targets")
async def internal_copilot_trial_targets(
    request: Request,
) -> dict[str, Any]:
    raw = await request.body()
    _verify_internal_hmac(request, "copilot-trial-targets", raw)
    payload = json.loads(raw or b"{}")
    return await run_in_threadpool(
        studio_service.list_copilot_trial_targets,
        request.app.state.db_session_factory,
        project_id=str(payload["project_id"]),
        suite_id=payload.get("suite_id"),
    )


@router.post("/internal/copilot-trial-run")
async def internal_copilot_trial_run(
    request: Request,
) -> dict[str, Any]:
    raw = await request.body()
    _verify_internal_hmac(request, "copilot-trial-run", raw)
    payload = json.loads(raw or b"{}")
    project_id = str(payload["project_id"])
    actor_id = str(payload.get("actor_id") or "copilot")
    suite_id = str(payload["suite_id"])
    case_keys = [str(k) for k in (payload.get("case_keys") or []) if k]
    if not case_keys or len(case_keys) > 5:
        raise BadRequestError(
            code="copilot_trial_case_limit",
            message="单次授权试跑必须指定 1 到 5 道题目。",
        )
    prep = await run_in_threadpool(
        studio_service.copilot_prepare_trial_version,
        request.app.state.db_session_factory,
        project_id=project_id,
        suite_id=suite_id,
        actor_id=actor_id,
        case_keys=case_keys,
        target_project_id=payload.get("target_project_id"),
        agent_id=payload.get("agent_id"),
        model_id=payload.get("model_id"),
        judge_model_id=payload.get("judge_model_id"),
    )
    actor = await run_in_threadpool(
        load_user_actor,
        session_factory=request.app.state.db_session_factory,
        user_id=actor_id,
        project_id=prep["target_project_id"],
    )
    if actor is None:
        raise ForbiddenError(code="copilot_actor_not_found", message="操作用户不存在。")
    gateway = build_runtime_gateway_service(request, actor, prep["target_project_id"])
    snap = await targets.snapshot(
        gateway,
        actor,
        prep["target_project_id"],
        targets.TargetRequest(
            agent_id=UUID(prep["agent_id"]),
            model_id=UUID(prep["model_id"]),
        ),
    )
    if payload.get("copilot_thread_id"):
        snap["copilot_thread_id"] = str(payload["copilot_thread_id"])
    snap["copilot_trial"] = True
    run_body = RunCreate(
        suite_id=UUID(suite_id),
        version_id=UUID(prep["version"]["id"]),
        target_project_id=prep["target_project_id"],
        agent_id=UUID(prep["agent_id"]),
        model_id=UUID(prep["model_id"]),
        judge_model_id=UUID(prep["judge_model_id"]),
        mode="regression",
        concurrency=1,
        repeat_k=1,
        confirm_non_sandbox=True,
        skip_incompatible=True,
        case_keys=case_keys,
    )
    return await run_in_threadpool(
        studio_service.create_run_record,
        request.app.state.db_session_factory,
        owner_project_id=project_id,
        actor_id=actor_id,
        body=run_body,
        target_snapshot=snap,
    )


@router.post("/internal/copilot-run-status")
async def internal_copilot_run_status(request: Request) -> dict[str, Any]:
    raw = await request.body()
    _verify_internal_hmac(request, "copilot-run-status", raw)
    payload = json.loads(raw or b"{}")
    return await run_in_threadpool(
        studio_service.copilot_run_status,
        request.app.state.db_session_factory,
        project_id=str(payload["project_id"]),
        run_id=str(payload["run_id"]),
        case_key=payload.get("case_key"),
    )


@router.post("/internal/copilot-control-run")
async def internal_copilot_control_run(request: Request) -> dict[str, Any]:
    raw = await request.body()
    _verify_internal_hmac(request, "copilot-control-run", raw)
    payload = json.loads(raw or b"{}")
    action = str(payload.get("action") or "cancel")
    if action not in {"cancel", "pause"}:
        raise BadRequestError(
            code="copilot_control_action_invalid",
            message="仅支持 cancel 或 pause 操作。",
        )
    return await run_in_threadpool(
        studio_service.copilot_control_run,
        request.app.state.db_session_factory,
        project_id=str(payload["project_id"]),
        run_id=str(payload["run_id"]),
        action=action,
        copilot_thread_id=payload.get("copilot_thread_id"),
        require_own=bool(payload.get("require_own", False)),
    )


@router.post("/internal/diagnosis-evidence")
async def internal_diagnosis_evidence(request: Request) -> dict[str, Any]:
    raw = await request.body()
    _verify_internal_hmac(request, "diagnosis-evidence", raw)
    payload = json.loads(raw or b"{}")
    return await run_in_threadpool(
        studio_service.read_diagnosis_evidence_slice,
        request.app.state.db_session_factory,
        project_id=str(payload["project_id"]),
        run_id=str(payload["run_id"]),
        ref=str(payload.get("ref") or "overview"),
        offset=int(payload.get("offset") or 0),
        status_filter=payload.get("status_filter"),
        error_category_filter=payload.get("error_category_filter"),
    )


@router.post("/internal/diagnosis-cluster")
async def internal_diagnosis_cluster(request: Request) -> dict[str, Any]:
    raw = await request.body()
    _verify_internal_hmac(request, "diagnosis-cluster", raw)
    payload = json.loads(raw or b"{}")
    return await run_in_threadpool(
        studio_service.get_diagnosis_cluster,
        request.app.state.db_session_factory,
        project_id=str(payload["project_id"]),
        run_id=str(payload["run_id"]),
    )


@router.post("/internal/diagnosis-group-summary")
async def internal_diagnosis_group_summary(request: Request) -> dict[str, Any]:
    raw = await request.body()
    _verify_internal_hmac(request, "diagnosis-group-summary", raw)
    payload = json.loads(raw or b"{}")
    raw_ids = payload.get("run_ids") or []
    if isinstance(raw_ids, str):
        run_ids = [s.strip() for s in raw_ids.split(",") if s.strip()]
    else:
        run_ids = [str(s).strip() for s in raw_ids if str(s).strip()]
    return await run_in_threadpool(
        studio_service.get_diagnosis_group_summary,
        request.app.state.db_session_factory,
        project_id=str(payload["project_id"]),
        run_ids=run_ids,
    )


@router.post("/internal/diagnosis-compare")
async def internal_diagnosis_compare(request: Request) -> dict[str, Any]:
    raw = await request.body()
    _verify_internal_hmac(request, "diagnosis-compare", raw)
    payload = json.loads(raw or b"{}")
    return await run_in_threadpool(
        studio_service.get_diagnosis_compare,
        request.app.state.db_session_factory,
        project_id=str(payload["project_id"]),
        baseline_run_id=str(payload["baseline_run_id"]),
        candidate_run_id=str(payload["candidate_run_id"]),
    )


@router.post("/internal/diagnosis-history")
async def internal_diagnosis_history(request: Request) -> dict[str, Any]:
    raw = await request.body()
    _verify_internal_hmac(request, "diagnosis-history", raw)
    payload = json.loads(raw or b"{}")
    return await run_in_threadpool(
        studio_service.get_diagnosis_history,
        request.app.state.db_session_factory,
        project_id=str(payload["project_id"]),
        run_id_or_suite_id=str(payload["run_id_or_suite_id"]),
        limit=int(payload.get("limit") or 10),
    )


@router.post("/internal/diagnosis-case-context")
async def internal_diagnosis_case_context(request: Request) -> dict[str, Any]:
    raw = await request.body()
    _verify_internal_hmac(request, "diagnosis-case-context", raw)
    payload = json.loads(raw or b"{}")
    return await run_in_threadpool(
        studio_service.get_diagnosis_case_context,
        request.app.state.db_session_factory,
        project_id=str(payload["project_id"]),
        run_id=str(payload["run_id"]),
        case_key=str(payload.get("case_key") or ""),
    )


@router.post("/internal/diagnosis-trace")
async def internal_diagnosis_trace(request: Request) -> dict[str, Any]:
    from platform_api.modules.evaluation.diagnosis_cleaner import (
        merge_cleaned_case_trace,
    )

    raw = await request.body()
    _verify_internal_hmac(request, "diagnosis-trace", raw)
    payload = json.loads(raw or b"{}")
    project_id = str(payload["project_id"])
    run_id = str(payload["run_id"])
    case_key = str(payload["case_key"])
    attempt_idx = int(payload.get("attempt_idx") or 1)
    focus = str(payload.get("focus") or "waterfall")
    if focus not in {"waterfall", "errors", "span_detail"}:
        focus = "waterfall"
    span_id = str(payload.get("span_id") or "")
    offset = int(payload.get("offset") or 0)

    detail = await run_in_threadpool(
        studio_service.get_run_detail,
        request.app.state.db_session_factory,
        project_id=project_id,
        run_id=run_id,
    )
    matches = [c for c in detail["cases"] if c["case_key"] == case_key]
    case_rec = next(
        (c for c in matches if int(c.get("attempt_idx") or 1) == attempt_idx), None
    ) or (matches[0] if matches else None)
    if case_rec is None:
        raise NotFoundError(
            code="eval_case_not_found", message=f"未找到用例 {case_key}。"
        )

    mlflow_results: list[dict[str, Any]] = []
    runtime_diagnostics: list[dict[str, Any]] = []
    thread_id = case_rec.get("thread_id")
    trace_ids = [str(x) for x in (case_rec.get("trace_ids") or []) if x]
    if thread_id and trace_ids:
        try:
            _run_info, target_pid, actor, gateway = await _load_eval_execution_context(
                request, run_id
            )

            async def _fetch_one_trace(
                rid: str,
            ) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
                spans_res: dict[str, Any] | None = None
                diag_res: dict[str, Any] | None = None

                async def _get_spans() -> dict[str, Any] | None:
                    try:
                        res = await gateway.get_thread_run_trace_spans(
                            actor=actor,
                            project_id=target_pid,
                            thread_id=str(thread_id),
                            run_id=rid,
                            focus=focus,
                            span_id=span_id,
                            offset=offset if focus == "span_detail" else 0,
                            limit=12000,
                        )
                        return res if isinstance(res, dict) else None
                    except Exception:  # noqa: BLE001
                        return None

                async def _get_diag() -> dict[str, Any] | None:
                    if focus == "span_detail":
                        return None
                    try:
                        res = await gateway.get_thread_run_diagnostics(
                            actor=actor,
                            project_id=target_pid,
                            thread_id=str(thread_id),
                            run_id=rid,
                            request_id=f"diag-trace:{run_id}:{rid}",
                        )
                        return res if isinstance(res, dict) else None
                    except Exception:  # noqa: BLE001
                        return None

                spans_res, diag_res = await asyncio.gather(_get_spans(), _get_diag())
                return spans_res, diag_res

            gathered = await asyncio.gather(
                *(_fetch_one_trace(rid) for rid in trace_ids[:3])
            )
            for sp_res, dg_res in gathered:
                if sp_res is not None:
                    mlflow_results.append(sp_res)
                if dg_res is not None:
                    runtime_diagnostics.append(dg_res)
        except Exception:  # noqa: BLE001
            pass

    merged = merge_cleaned_case_trace(
        case_record=case_rec,
        mlflow_results=mlflow_results,
        runtime_diagnostics=runtime_diagnostics,
        focus=focus,
    )
    ref_label = f"trace:{case_key}#{case_rec.get('attempt_idx', 1)}:{focus}"
    return studio_service._paginate_diagnosis_payload(
        ref_label,
        merged,
        offset=0 if focus == "span_detail" else offset,
        limit=14000,
    )


async def _collect_diagnosis_logs(
    request: Request,
    *,
    project_id: str,
    run_id: str,
    case_key: str | None,
    detail: dict[str, Any],
    source: str = "all",
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str]:
    """Fetch raw eval_run_logs and Loki/file logs for a run or specific case."""
    from datetime import UTC, datetime, timedelta

    from platform_api.modules.observability.service import ObservabilityService

    eval_logs: list[dict[str, Any]] = []
    if source in {"all", "eval_run_logs"}:
        logs_resp = await run_in_threadpool(
            studio_service.get_run_logs,
            request.app.state.db_session_factory,
            project_id=project_id,
            run_id=run_id,
            after_seq=0,
            limit=300,
            case_key=case_key,
        )
        eval_logs = list(logs_resp.get("logs") or [])

    loki_logs: list[dict[str, Any]] = []
    loki_availability = "skipped"
    if source in {"all", "loki"}:
        settings = request.app.state.settings
        run_info = detail["run"]
        target_pid = str(run_info.get("target_project_id") or "")
        # Resolve correlation IDs from target case thread_id or runtime diagnostics.
        search_ids: list[str] = []
        target_cases = (
            [c for c in detail["cases"] if c["case_key"] == case_key]
            if case_key
            else detail["cases"][:5]
        )
        for c in target_cases:
            if c.get("thread_id"):
                search_ids.append(str(c["thread_id"]))
        if search_ids:
            try:
                created_raw = run_info.get("created_at")
                finished_raw = run_info.get("finished_at")
                start_dt = (
                    datetime.fromisoformat(str(created_raw)) - timedelta(minutes=2)
                    if created_raw
                    else datetime.now(UTC) - timedelta(hours=1)
                )
                end_dt = (
                    datetime.fromisoformat(str(finished_raw)) + timedelta(minutes=2)
                    if finished_raw
                    else datetime.now(UTC)
                )
                if start_dt.tzinfo is None:
                    start_dt = start_dt.replace(tzinfo=UTC)
                if end_dt.tzinfo is None:
                    end_dt = end_dt.replace(tzinfo=UTC)
                if end_dt - start_dt > timedelta(hours=24):
                    start_dt = end_dt - timedelta(hours=24)
                if getattr(settings, "assistant_log_files", None):
                    from platform_api.modules.platform_assistant.logs import file_logs

                    res = await run_in_threadpool(
                        file_logs, settings.assistant_log_files, search_ids[0]
                    )
                    loki_availability = "error" if res.error else "available"
                    for e in res.logs:
                        p = e.payload if isinstance(e.payload, dict) else {}
                        if not target_pid or p.get("project_id") in {None, target_pid}:
                            loki_logs.append(e.model_dump(mode="json"))
                elif getattr(settings, "loki_url", ""):
                    obs = ObservabilityService(settings)
                    res = await obs.get_trace_logs(
                        search_ids[0],
                        start=start_dt.timestamp(),
                        end=end_dt.timestamp(),
                    )
                    loki_availability = res.error or (
                        "available" if res.logs else "empty"
                    )
                    for e in res.logs:
                        p = e.payload if isinstance(e.payload, dict) else {}
                        if not target_pid or p.get("project_id") in {None, target_pid}:
                            loki_logs.append(e.model_dump(mode="json"))
                else:
                    loki_availability = "not_configured"
            except Exception as exc:  # noqa: BLE001
                loki_availability = f"unavailable:{type(exc).__name__}"
    return eval_logs, loki_logs, loki_availability


@router.post("/internal/diagnosis-logs")
async def internal_diagnosis_logs(request: Request) -> dict[str, Any]:
    from platform_api.modules.evaluation.diagnosis_cleaner import clean_runtime_logs

    raw = await request.body()
    _verify_internal_hmac(request, "diagnosis-logs", raw)
    payload = json.loads(raw or b"{}")
    project_id = str(payload["project_id"])
    run_id = str(payload["run_id"])
    case_key = str(payload.get("case_key") or "").strip() or None
    level = str(payload.get("level") or "WARN_ERROR")
    source = str(payload.get("source") or "all")
    offset = int(payload.get("offset") or 0)

    detail = await run_in_threadpool(
        studio_service.get_run_detail,
        request.app.state.db_session_factory,
        project_id=project_id,
        run_id=run_id,
    )
    eval_logs, loki_logs, loki_availability = await _collect_diagnosis_logs(
        request,
        project_id=project_id,
        run_id=run_id,
        case_key=case_key,
        detail=detail,
        source=source,
    )

    cleaned = clean_runtime_logs(eval_logs, loki_logs, level=level, max_entries=100)
    cleaned["run_id"] = run_id
    cleaned["case_key"] = case_key
    cleaned["loki_availability"] = loki_availability
    ref_label = f"logs:{case_key or 'run'}:{level}"
    return studio_service._paginate_diagnosis_payload(
        ref_label, cleaned, offset=offset, limit=14000
    )


@router.post("/internal/diagnosis-case-packet")
async def internal_diagnosis_case_packet(request: Request) -> dict[str, Any]:
    from platform_api.modules.evaluation.diagnosis_cleaner import (
        build_case_diagnosis_packet,
    )

    raw = await request.body()
    _verify_internal_hmac(request, "diagnosis-case-packet", raw)
    payload = json.loads(raw or b"{}")
    project_id = str(payload["project_id"])
    run_id = str(payload["run_id"])
    case_key = str(payload["case_key"])
    attempt_idx = int(payload.get("attempt_idx") or 1)
    max_tool_output_chars = max(
        600, min(2000, int(payload.get("max_tool_output_chars") or 1400))
    )
    max_packet_chars = max(
        6000, min(24000, int(payload.get("max_packet_chars") or 24000))
    )

    detail = await run_in_threadpool(
        studio_service.get_run_detail,
        request.app.state.db_session_factory,
        project_id=project_id,
        run_id=run_id,
    )
    matches = [c for c in detail["cases"] if c["case_key"] == case_key]
    case_rec = next(
        (c for c in matches if int(c.get("attempt_idx") or 1) == attempt_idx), None
    ) or (matches[0] if matches else None)
    if case_rec is None:
        raise NotFoundError(
            code="eval_case_not_found", message=f"未找到用例 {case_key}。"
        )

    case_spec: dict[str, Any] | None = None
    target_graph_id: str | None = detail["run"].get("target_graph_id")
    target_graph_tools: list[str] = []
    try:
        ctx = await run_in_threadpool(
            studio_service.get_diagnosis_case_context,
            request.app.state.db_session_factory,
            project_id=project_id,
            run_id=run_id,
            case_key=case_key,
        )
        target_graph_id = ctx.get("target_graph_id") or target_graph_id
        target_graph_tools = list(ctx.get("target_graph_tools") or [])
        if ctx.get("cases"):
            case_spec = ctx["cases"][0]
    except NotFoundError:
        case_spec = None

    async def _fetch_runtime_diags() -> list[dict[str, Any]]:
        diags: list[dict[str, Any]] = []
        thread_id = case_rec.get("thread_id")
        trace_ids = [str(x) for x in (case_rec.get("trace_ids") or []) if x]
        if not (thread_id and trace_ids):
            return diags
        try:
            _run_info, target_pid, actor, gateway = await _load_eval_execution_context(
                request, run_id
            )

            async def _get_one(rid: str) -> dict[str, Any] | None:
                try:
                    res = await gateway.get_thread_run_diagnostics(
                        actor=actor,
                        project_id=target_pid,
                        thread_id=str(thread_id),
                        run_id=rid,
                        request_id=f"diag-pkt:{run_id}:{rid}",
                    )
                    return res if isinstance(res, dict) else None
                except Exception:  # noqa: BLE001
                    return None

            gathered = await asyncio.gather(*(_get_one(rid) for rid in trace_ids[:3]))
            diags.extend(res for res in gathered if res is not None)
        except Exception:  # noqa: BLE001
            pass
        return diags

    (
        runtime_diagnostics,
        (eval_logs, loki_logs, loki_availability),
    ) = await asyncio.gather(
        _fetch_runtime_diags(),
        _collect_diagnosis_logs(
            request,
            project_id=project_id,
            run_id=run_id,
            case_key=case_key,
            detail=detail,
            source="all",
        ),
    )

    return build_case_diagnosis_packet(
        case_spec=case_spec,
        case_record=case_rec,
        target_graph_id=target_graph_id,
        target_graph_tools=target_graph_tools,
        eval_logs=eval_logs,
        loki_logs=loki_logs,
        runtime_diagnostics=runtime_diagnostics,
        loki_availability=loki_availability,
        max_tool_output_chars=max_tool_output_chars,
        max_packet_chars=max_packet_chars,
    )


@router.get("/studio/experts/threads")
async def list_expert_threads(
    request: Request,
    graph_id: Literal["eval_copilot", "eval_diagnosis"] = "eval_copilot",
    ref_id: str | None = None,
    limit: int = 20,
    actor: ActorContext = Depends(get_actor_context),
    gateway: RuntimeGatewayService = Depends(get_runtime_gateway_service),
) -> dict[str, Any]:
    perm = (
        PermissionCode.PROJECT_EVALUATION_MANAGE
        if graph_id == "eval_copilot"
        else PermissionCode.PROJECT_EVALUATION_READ
    )
    pid = _authorize_project(request, actor, perm)
    capped = max(1, min(limit, 50))
    rows = await gateway.search_threads(
        actor=actor,
        project_id=pid,
        payload={
            "limit": capped,
            "offset": 0,
            "sort_by": "updated_at",
            "sort_order": "desc",
            "metadata": {"graph_id": graph_id, "eval_expert": True},
            "select": ["thread_id", "metadata", "status", "created_at", "updated_at"],
        },
    )
    items = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        meta = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
        if meta.get("auto_conversion"):
            continue
        row_ref = meta.get("ref_id")
        if ref_id and row_ref and str(row_ref) != str(ref_id):
            continue
        items.append(
            {
                "thread_id": str(row.get("thread_id") or ""),
                "title": str(meta.get("title") or f"{graph_id} 会话"),
                "ref_id": str(row_ref) if row_ref else None,
                "status": str(row.get("status") or "idle"),
                "created_at": row.get("created_at"),
                "updated_at": row.get("updated_at"),
            }
        )
    return {"items": items}


@router.post("/studio/experts/threads", status_code=201)
async def create_expert_thread(
    request: Request,
    body: ExpertThreadCreateRequest,
    actor: ActorContext = Depends(get_actor_context),
    gateway: RuntimeGatewayService = Depends(get_runtime_gateway_service),
) -> Any:
    perm = (
        PermissionCode.PROJECT_EVALUATION_MANAGE
        if body.graph_id == "eval_copilot"
        else PermissionCode.PROJECT_EVALUATION_READ
    )
    pid = _authorize_project(request, actor, perm)
    meta: dict[str, Any] = {
        "graph_id": body.graph_id,
        "title": body.title or f"{body.graph_id} 会话",
        "eval_expert": True,
    }
    if body.ref_id:
        meta["ref_id"] = body.ref_id
    return await gateway.create_thread(
        actor=actor,
        project_id=pid,
        payload={
            "graph_id": body.graph_id,
            "metadata": meta,
        },
    )


def _extract_expert_message_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for blk in content:
            if (
                isinstance(blk, dict)
                and blk.get("type") == "text"
                and isinstance(blk.get("text"), str)
            ):
                parts.append(blk["text"])
        return "".join(parts)
    return ""


def _extract_expert_tool_call_names(msg: dict[str, Any]) -> list[str]:
    names: list[str] = []
    raw_calls = msg.get("tool_calls")
    if isinstance(raw_calls, list):
        for tc in raw_calls:
            if isinstance(tc, dict):
                name = str(tc.get("name") or "").strip()
                if name and name not in names:
                    names.append(name)
    additional = msg.get("additional_kwargs")
    if isinstance(additional, dict) and isinstance(additional.get("tool_calls"), list):
        for tc in additional["tool_calls"]:
            if isinstance(tc, dict):
                fn = tc.get("function")
                name = str(
                    (fn.get("name") if isinstance(fn, dict) else None)
                    or tc.get("name")
                    or ""
                ).strip()
                if name and name not in names:
                    names.append(name)
    return names


def _serialize_expert_messages(raw_messages: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_messages, list):
        return []
    out: list[dict[str, Any]] = []
    pending_tools: list[str] = []
    for idx, msg in enumerate(raw_messages):
        if not isinstance(msg, dict):
            continue
        raw_role = str(msg.get("role") or msg.get("type") or "").lower()
        if raw_role in {"human", "user"}:
            role = "user"
        elif raw_role in {"ai", "assistant"}:
            role = "assistant"
        elif raw_role == "tool":
            tool_name = str(msg.get("name") or "").strip()
            if tool_name and tool_name not in pending_tools:
                pending_tools.append(tool_name)
            continue
        else:
            continue

        if role == "assistant":
            for tname in _extract_expert_tool_call_names(msg):
                if tname not in pending_tools:
                    pending_tools.append(tname)

        text = _extract_expert_message_text(msg.get("content")).strip()
        if role == "user":
            pending_tools.clear()
            if not text:
                continue
            # 去掉自动注入的上下文关联与附件提示头，还原用户原始输入展示
            cleaned_lines = [
                line
                for line in text.splitlines()
                if not line.startswith("[上下文关联ID:")
                and not line.startswith("[诊断作用域:")
                and not line.startswith("[已挂载本轮参考资料")
                and not line.startswith("- ")
            ]
            text = "\n".join(cleaned_lines).strip() or text
            out.append(
                {
                    "id": str(msg.get("id") or f"hist-{idx}"),
                    "role": role,
                    "content": text,
                }
            )
            continue

        # assistant: 合并同一回合内的多条连续 assistant 消息，避免一句一个气泡
        if out and out[-1]["role"] == "assistant":
            if text:
                prev_content = out[-1]["content"]
                out[-1]["content"] = (
                    f"{prev_content}\n\n{text}" if prev_content else text
                )
            if pending_tools:
                merged_tools = list(out[-1].get("tool_calls") or [])
                for tname in pending_tools:
                    if tname not in merged_tools:
                        merged_tools.append(tname)
                out[-1]["tool_calls"] = merged_tools
                pending_tools.clear()
        elif text or pending_tools:
            entry: dict[str, Any] = {
                "id": str(msg.get("id") or f"hist-{idx}"),
                "role": "assistant",
                "content": text,
            }
            if pending_tools:
                entry["tool_calls"] = list(pending_tools)
                pending_tools.clear()
            out.append(entry)
    return out


async def _load_expert_interrupts(
    gateway: RuntimeGatewayService,
    *,
    actor: ActorContext,
    project_id: str,
    thread_id: str,
) -> tuple[str | None, Any, list[dict[str, Any]]]:
    state = await gateway.get_thread_state(
        actor=actor,
        project_id=project_id,
        thread_id=thread_id,
        params={"subgraphs": False},
    )
    status = state.get("status") if isinstance(state, dict) else None
    values = state.get("values") if isinstance(state, dict) else {}
    messages = _serialize_expert_messages(
        values.get("messages") if isinstance(values, dict) else []
    )
    raw_ints: Any = state.get("interrupts") if isinstance(state, dict) else None
    if not raw_ints and isinstance(state, dict):
        task_ints: list[Any] = []
        for task in state.get("tasks") or []:
            if isinstance(task, dict) and task.get("interrupts"):
                task_ints.extend(task["interrupts"])
        if task_ints:
            raw_ints = task_ints
    if not raw_ints:
        try:
            thread_row = await gateway.get_thread(
                actor=actor, project_id=project_id, thread_id=thread_id
            )
            if isinstance(thread_row, dict):
                status = status or thread_row.get("status")
                if thread_row.get("interrupts"):
                    raw_ints = thread_row.get("interrupts")
        except Exception:  # noqa: BLE001
            pass
    return status, raw_ints or [], messages


@router.get("/studio/experts/threads/{thread_id}/state")
async def get_expert_thread_state(
    request: Request,
    thread_id: str,
    actor: ActorContext = Depends(get_actor_context),
    gateway: RuntimeGatewayService = Depends(get_runtime_gateway_service),
) -> dict[str, Any]:
    pid = _authorize_project(request, actor, PermissionCode.PROJECT_EVALUATION_READ)
    status, interrupts, messages = await _load_expert_interrupts(
        gateway, actor=actor, project_id=pid, thread_id=thread_id
    )
    active_run_id: str | None = None
    last_error: str | None = None
    if status in {"busy", "error"}:
        try:
            runs = await gateway.list_thread_runs(
                actor=actor,
                project_id=pid,
                thread_id=thread_id,
                params={"limit": 5},
            )
            if isinstance(runs, list):
                for run in runs:
                    if not isinstance(run, dict):
                        continue
                    run_status = str(run.get("status") or "").lower()
                    if run_status in {"pending", "running"} and not active_run_id:
                        rid = str(run.get("run_id") or "").strip()
                        if rid:
                            active_run_id = rid
                    elif run_status == "error" and not last_error:
                        raw_err = (
                            run.get("safe_error_summary")
                            or run.get("error_message")
                            or run.get("error")
                        )
                        if isinstance(raw_err, dict):
                            raw_err = raw_err.get("message") or raw_err.get("code")
                        if isinstance(raw_err, str) and raw_err.strip():
                            last_error = raw_err.strip()[:300]
        except Exception:  # noqa: BLE001
            pass
        if status == "error" and not last_error:
            last_error = "最近一次执行失败（例如上游模型服务暂时不可用），请重试。"
    trial_run_id: str | None = None
    try:
        trial_run_id = await run_in_threadpool(
            studio_service.find_latest_trial_run_id,
            request.app.state.db_session_factory,
            project_id=pid,
            thread_id=thread_id,
        )
    except Exception:  # noqa: BLE001
        pass
    return {
        "thread_id": thread_id,
        "status": status,
        "interrupts": interrupts,
        "messages": messages,
        "active_run_id": active_run_id,
        "last_error": last_error,
        "active_trial_run_id": trial_run_id,
    }


@router.get("/studio/experts/trial-targets")
async def get_expert_trial_targets(
    request: Request,
    suite_id: str | None = None,
    actor: ActorContext = Depends(get_actor_context),
) -> dict[str, Any]:
    pid = _authorize_project(request, actor, PermissionCode.PROJECT_EVALUATION_READ)
    return await run_in_threadpool(
        studio_service.list_copilot_trial_targets,
        request.app.state.db_session_factory,
        project_id=pid,
        suite_id=suite_id,
        user_id=actor.user_id,
        is_super_admin=actor.has_platform_role("platform_super_admin"),
    )


@router.get("/studio/experts/threads/{thread_id}/runs/{run_id}/stream")
async def join_expert_run_stream(
    request: Request,
    thread_id: str,
    run_id: str,
    actor: ActorContext = Depends(get_actor_context),
    gateway: RuntimeGatewayService = Depends(get_runtime_gateway_service),
) -> Any:
    pid = _authorize_project(request, actor, PermissionCode.PROJECT_EVALUATION_READ)
    stream = await gateway.join_thread_run_stream(
        actor=actor,
        project_id=pid,
        thread_id=thread_id,
        run_id=run_id,
        params={
            "stream_mode": ["messages", "values", "updates"],
            "stream_resumable": True,
        },
    )
    return _runtime_sse_response(
        request,
        stream,
        thread_id=thread_id,
        run_id=run_id,
        stream_kind="run",
        protocol=False,
    )


@router.post("/studio/experts/threads/{thread_id}/stream")
async def stream_expert_turn(
    request: Request,
    thread_id: str,
    body: ExpertTurnStreamRequest,
    actor: ActorContext = Depends(get_actor_context),
    gateway: RuntimeGatewayService = Depends(get_runtime_gateway_service),
) -> Any:
    perm = (
        PermissionCode.PROJECT_EVALUATION_MANAGE
        if body.graph_id == "eval_copilot"
        else PermissionCode.PROJECT_EVALUATION_READ
    )
    pid = _authorize_project(request, actor, perm)
    try:
        _status, pending_ints, _msgs = await _load_expert_interrupts(
            gateway, actor=actor, project_id=pid, thread_id=thread_id
        )
        if pending_ints:
            raise ConflictError(
                code="expert_interrupt_pending",
                message="当前会话存在待处理的人工授权确认，请先点击「允许执行」或「拒绝」。",
            )
    except ConflictError:
        raise
    except Exception:  # noqa: BLE001
        pass
    resolved_model_id = body.model_id
    if not resolved_model_id:
        resolved_model_id = await run_in_threadpool(
            _pick_default_copilot_model_id, request.app.state.db_session_factory
        )

    payload: dict[str, Any] = {
        "assistant_id": body.graph_id,
        "input": {"messages": [{"role": "user", "content": body.content}]},
        "stream_mode": ["messages", "values", "updates"],
    }
    context_payload: dict[str, Any] = {}
    if resolved_model_id:
        context_payload["model_id"] = resolved_model_id
    if body.execution_mode:
        context_payload["execution_mode"] = body.execution_mode
    if context_payload:
        payload["context"] = context_payload
    stream = await gateway.stream_thread_run(
        actor=actor,
        project_id=pid,
        thread_id=thread_id,
        payload=payload,
        idempotency_key=request.headers.get("Idempotency-Key") or str(uuid4()),
    )
    return _runtime_sse_response(
        request, stream, thread_id=thread_id, stream_kind="run", protocol=False
    )


@router.post("/studio/experts/threads/{thread_id}/respond")
async def respond_expert_interrupt(
    request: Request,
    thread_id: str,
    body: ExpertRespondRequest,
    actor: ActorContext = Depends(get_actor_context),
    gateway: RuntimeGatewayService = Depends(get_runtime_gateway_service),
) -> Any:
    perm = (
        PermissionCode.PROJECT_EVALUATION_MANAGE
        if body.graph_id == "eval_copilot"
        else PermissionCode.PROJECT_EVALUATION_READ
    )
    pid = _authorize_project(request, actor, perm)
    idem_key = request.headers.get("Idempotency-Key") or str(uuid4())
    resume_map = (
        body.command.get("resume")
        if isinstance(body.command, dict) and "resume" in body.command
        else body.command
    )
    resumed = await gateway.send_thread_command(
        actor=actor,
        project_id=pid,
        thread_id=thread_id,
        payload={
            "id": 0,
            "method": "input.respond",
            "params": {
                "resume": resume_map,
                "assistant_id": body.graph_id,
            },
        },
        idempotency_key=idem_key,
    )
    resumed_run_id = str((resumed.get("result") or {}).get("run_id") or "")
    stream = await gateway.join_thread_run_stream(
        actor=actor,
        project_id=pid,
        thread_id=thread_id,
        run_id=resumed_run_id,
        params={
            "stream_mode": ["messages", "values", "updates"],
            "stream_resumable": True,
        },
    )
    return _runtime_sse_response(
        request, stream, thread_id=thread_id, stream_kind="run", protocol=False
    )


@router.post("/studio/experts/threads/{thread_id}/cancel")
async def cancel_expert_turn(
    request: Request,
    thread_id: str,
    body: ExpertTurnCancelRequest,
    actor: ActorContext = Depends(get_actor_context),
    gateway: RuntimeGatewayService = Depends(get_runtime_gateway_service),
) -> dict[str, Any]:
    perm = (
        PermissionCode.PROJECT_EVALUATION_MANAGE
        if body.graph_id == "eval_copilot"
        else PermissionCode.PROJECT_EVALUATION_READ
    )
    pid = _authorize_project(request, actor, perm)
    target_run_ids: list[str] = []
    if body.run_id:
        target_run_ids.append(body.run_id)
    else:
        for run_status in ("running", "pending"):
            raw = await gateway.list_thread_runs(
                actor=actor,
                project_id=pid,
                thread_id=thread_id,
                params={"limit": 5, "status": run_status},
            )
            rows = (
                raw
                if isinstance(raw, list)
                else (raw.get("runs", []) if isinstance(raw, dict) else [])
            )
            for row in rows:
                if isinstance(row, dict):
                    rid = str(row.get("run_id") or row.get("id") or "").strip()
                    if rid and rid not in target_run_ids:
                        target_run_ids.append(rid)

    cancelled: list[str] = []
    for rid in target_run_ids:
        try:
            await gateway.cancel_thread_run(
                actor=actor,
                project_id=pid,
                thread_id=thread_id,
                run_id=rid,
                payload={"action": "cancel"},
            )
            cancelled.append(rid)
        except Exception:  # noqa: BLE001
            continue
    return {"cancelled": True, "thread_id": thread_id, "run_ids": cancelled}


@router.delete("/studio/experts/threads/{thread_id}")
async def delete_expert_thread(
    request: Request,
    thread_id: str,
    graph_id: Literal["eval_copilot", "eval_diagnosis"] | None = None,
    actor: ActorContext = Depends(get_actor_context),
    gateway: RuntimeGatewayService = Depends(get_runtime_gateway_service),
) -> dict[str, Any]:
    perm = (
        PermissionCode.PROJECT_EVALUATION_MANAGE
        if graph_id == "eval_copilot"
        else PermissionCode.PROJECT_EVALUATION_READ
    )
    pid = _authorize_project(request, actor, perm)
    await gateway.delete_thread(
        actor=actor,
        project_id=pid,
        thread_id=thread_id,
    )
    return {"deleted": True, "thread_id": thread_id}


@router.post("/studio/experts/threads/{thread_id}/upload")
async def upload_expert_material(
    request: Request,
    thread_id: str,
    file_name: str = "material.txt",
    actor: ActorContext = Depends(get_actor_context),
    gateway: RuntimeGatewayService = Depends(get_runtime_gateway_service),
) -> dict[str, Any]:
    pid = _authorize_project(request, actor, PermissionCode.PROJECT_EVALUATION_MANAGE)
    data = await request.body()
    if not data:
        raise BadRequestError(
            code="eval_upload_empty", message="上传的参考资料不能为空。"
        )
    if len(data) > 10 * 1024 * 1024:
        raise BadRequestError(
            code="eval_upload_too_large", message="单份参考资料不能超过 10MB。"
        )
    digest = hashlib.sha256(data).hexdigest()
    safe_name = (file_name or "material.txt").strip() or "material.txt"
    lower_name = safe_name.lower()
    raw_ct = (
        (request.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
    )
    matched_ext_mime = next(
        (
            mime
            for ext, mime in _EXACT_TEXT_EXT_MIMES.items()
            if lower_name.endswith(ext)
        ),
        "application/zip" if lower_name.endswith(".zip") else None,
    )
    # 浏览器对 .py/.yaml/.ts 等常上报非标 MIME（如 text/x-python-script），已知后缀一律以服务端精确映射为准
    content_type = matched_ext_mime or (
        raw_ct
        if raw_ct and raw_ct != "application/octet-stream"
        else _fixture_content_type(safe_name)
    )

    async def _body(chunk: bytes = data):
        yield chunk

    return await gateway.upload_thread_file(
        actor=actor,
        project_id=pid,
        thread_id=thread_id,
        sha256=digest,
        content_type=content_type,
        content_length=len(data),
        body=_body(),
        file_name=safe_name,
    )


async def _load_eval_execution_context(request: Request, run_id: str):
    run_info = await run_in_threadpool(
        studio_service.get_run_execution_target,
        request.app.state.db_session_factory,
        run_id=run_id,
    )
    target_pid = str(run_info["target_project_id"])
    actor = await run_in_threadpool(
        load_user_actor,
        session_factory=request.app.state.db_session_factory,
        user_id=str(run_info["created_by"]),
        project_id=target_pid,
    )
    if actor is None:
        raise ForbiddenError(
            code="eval_actor_unavailable", message="评测创建者已无目标项目运行权限。"
        )
    gateway = build_runtime_gateway_service(request, actor, target_pid)
    return run_info, target_pid, actor, gateway


_ALLOWED_UPLOAD_TEXT_MIMES = frozenset(
    {
        "text/plain",
        "text/csv",
        "text/markdown",
        "text/html",
        "text/css",
        "text/javascript",
        "application/json",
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
)
_EXACT_TEXT_EXT_MIMES = {
    ".csv": "text/csv",
    ".json": "application/json",
    ".jsonl": "application/x-ndjson",
    ".md": "text/markdown",
    ".py": "text/x-python",
    ".yaml": "application/yaml",
    ".yml": "text/yaml",
    ".ts": "text/typescript",
    ".tsx": "text/tsx",
    ".jsx": "text/jsx",
    ".vue": "text/x-vue",
    ".sql": "application/sql",
    ".sh": "application/x-sh",
    ".xml": "application/xml",
    ".toml": "application/toml",
    ".ini": "text/x-ini",
    ".log": "text/x-log",
}
_IMAGE_FIXTURE_MIMES = frozenset({"image/png", "image/jpeg", "image/webp"})


def _fixture_content_type(name: str, *, is_binary: bool = False) -> str:
    lower = name.lower()
    for ext, mime in _EXACT_TEXT_EXT_MIMES.items():
        if lower.endswith(ext):
            return mime
    if lower.endswith(".zip"):
        return "application/zip"
    guessed, _ = mimetypes.guess_type(name)
    if guessed:
        if not is_binary and guessed not in _ALLOWED_UPLOAD_TEXT_MIMES:
            return "text/plain"
        return guessed
    return "application/octet-stream" if is_binary else "text/plain"


def _decode_fixture_payload(name: str, raw_content: Any) -> tuple[bytes, str, bool]:
    """Decode UTF-8 text or `base64:` binary fixture payload for thread upload."""
    if isinstance(raw_content, str) and raw_content.startswith("base64:"):
        data = base64.b64decode(raw_content[len("base64:") :], validate=True)
        return data, _fixture_content_type(name, is_binary=True), True
    data = str(raw_content).encode("utf-8")
    return data, _fixture_content_type(name, is_binary=False), False


def _build_eval_thread_title(
    run_info: dict[str, Any], *, case_key: str | None = None
) -> str:
    prefix = "巡检" if run_info.get("trigger_type") == "patrol" else "评测"
    suite_name = str(run_info.get("suite_name") or "").strip()
    key = str(case_key or "").strip()
    if suite_name and key:
        return f"[{prefix}] {suite_name} · {key}"
    if suite_name:
        return f"[{prefix}] {suite_name}"
    if key:
        return f"[{prefix}] {key}"
    return f"[{prefix}] {str(run_info.get('id') or '')[:8]}"


async def _create_eval_thread(
    gateway: Any,
    *,
    actor: ActorContext,
    project_id: str,
    run_info: dict[str, Any],
    run_id: str,
    case_key: str | None = None,
) -> str:
    created = await gateway.create_thread(
        actor=actor,
        project_id=project_id,
        payload={
            "graph_id": run_info["target_graph_id"],
            "metadata": {
                "graph_id": run_info["target_graph_id"],
                "eval_run_id": run_id,
                "title": _build_eval_thread_title(run_info, case_key=case_key),
            },
        },
    )
    return str(created["thread_id"])


@router.post("/internal/execute-turn")
async def internal_execute_turn(request: Request) -> Any:
    raw = await request.body()
    _verify_internal_hmac(request, "execute-turn", raw)
    payload = json.loads(raw or b"{}")
    run_id = str(payload.get("run_id") or "")
    content = str(payload.get("content") or "")
    command = payload.get("command")
    context_overrides = payload.get("context")
    thread_id = payload.get("thread_id")
    case_key = payload.get("case_key")
    idem_key = str(payload.get("idempotency_key") or f"eval:{run_id}:{uuid4()}")
    if not run_id or (not content and command is None):
        raise BadRequestError(
            code="eval_execute_turn_invalid",
            message="run_id and (content or command) are required",
        )
    run_info, target_pid, actor, gateway = await _load_eval_execution_context(
        request, run_id
    )
    resolved_thread_id = str(thread_id) if thread_id else ""
    if not resolved_thread_id:
        resolved_thread_id = await _create_eval_thread(
            gateway,
            actor=actor,
            project_id=target_pid,
            run_info=run_info,
            run_id=run_id,
            case_key=str(case_key) if case_key else None,
        )
    ctx: dict[str, Any] = {"model_id": str(run_info["target_model_id"])}
    if isinstance(context_overrides, dict):
        ctx.update(context_overrides)
    if command is not None:
        if not resolved_thread_id:
            raise BadRequestError(
                code="eval_resume_thread_required",
                message="thread_id is required when resuming an interrupt",
            )
        resume_map = (
            command.get("resume")
            if isinstance(command, dict) and "resume" in command
            else command
        )
        resumed = await gateway.send_thread_command(
            actor=actor,
            project_id=target_pid,
            thread_id=resolved_thread_id,
            payload={
                "id": 0,
                "method": "input.respond",
                "params": {
                    "resume": resume_map,
                    "assistant_id": run_info["target_graph_id"],
                },
            },
            idempotency_key=idem_key,
        )
        resumed_run_id = str((resumed.get("result") or {}).get("run_id") or "")
        stream = await gateway.join_thread_run_stream(
            actor=actor,
            project_id=target_pid,
            thread_id=resolved_thread_id,
            run_id=resumed_run_id,
            params={
                "stream_mode": ["messages", "values", "updates"],
                "stream_resumable": True,
            },
        )
    else:
        run_payload: dict[str, Any] = {
            "assistant_id": run_info["target_graph_id"],
            "context": ctx,
            "stream_mode": ["messages", "values", "updates"],
        }
        if content:
            run_payload["input"] = {"messages": [{"role": "user", "content": content}]}
        stream = await gateway.stream_thread_run(
            actor=actor,
            project_id=target_pid,
            thread_id=resolved_thread_id,
            payload=run_payload,
            idempotency_key=idem_key,
        )
    return _runtime_sse_response(
        request,
        stream,
        thread_id=resolved_thread_id,
        stream_kind="run",
        protocol=False,
        extra_headers={
            "x-eval-thread-id": resolved_thread_id,
            "x-eval-idempotency-key": idem_key,
        },
    )


@router.post("/internal/thread-setup")
async def internal_thread_setup(request: Request) -> dict[str, Any]:
    raw = await request.body()
    _verify_internal_hmac(request, "thread-setup", raw)
    payload = json.loads(raw or b"{}")
    run_id = str(payload.get("run_id") or "")
    thread_id = payload.get("thread_id")
    case_key = payload.get("case_key")
    fixtures = payload.get("fixtures") or {}
    ensure_workspace = bool(payload.get("ensure_workspace", False))
    if not run_id:
        raise BadRequestError(code="eval_setup_invalid", message="run_id is required")
    run_info, target_pid, actor, gateway = await _load_eval_execution_context(
        request, run_id
    )
    resolved_thread_id = str(thread_id) if thread_id else ""
    if not resolved_thread_id:
        resolved_thread_id = await _create_eval_thread(
            gateway,
            actor=actor,
            project_id=target_pid,
            run_info=run_info,
            run_id=run_id,
            case_key=str(case_key) if case_key else None,
        )
    upload_map = dict(fixtures) if isinstance(fixtures, dict) else {}
    if not upload_map and ensure_workspace:
        upload_map["evaluation-workspace.txt"] = "Synthetic evaluation workspace.\n"
    fixture_paths: dict[str, str] = {}
    initial_artifacts: dict[str, str] = {}
    failed_fixtures: list[dict[str, Any]] = []
    for name, raw_content in upload_map.items():
        try:
            data, content_type, is_binary = _decode_fixture_payload(
                str(name), raw_content
            )
        except Exception as exc:  # noqa: BLE001
            failed_fixtures.append(
                {
                    "file_name": str(name),
                    "stage": "decode",
                    "status_code": 400,
                    "code": "invalid_fixture_payload",
                    "message": str(exc),
                }
            )
            continue
        digest = hashlib.sha256(data).hexdigest()

        async def _body(chunk: bytes = data):
            yield chunk

        try:
            if content_type in _IMAGE_FIXTURE_MIMES:
                ref = await gateway.upload_thread_image(
                    actor=actor,
                    project_id=target_pid,
                    thread_id=resolved_thread_id,
                    sha256=digest,
                    content_type=content_type,
                    content_length=len(data),
                    body=_body(),
                    file_name=str(name),
                )
            else:
                ref = await gateway.upload_thread_file(
                    actor=actor,
                    project_id=target_pid,
                    thread_id=resolved_thread_id,
                    sha256=digest,
                    content_type=content_type,
                    content_length=len(data),
                    body=_body(),
                    file_name=str(name),
                    raw=True,
                )
            path = str(ref.get("path") or ref.get("file_path") or "")
            if not path:
                failed_fixtures.append(
                    {
                        "file_name": str(name),
                        "stage": "upload",
                        "status_code": 502,
                        "code": "fixture_path_missing",
                        "message": "upload succeeded without workspace path",
                    }
                )
                continue
            fixture_paths[str(name)] = path
            if not is_binary:
                initial_artifacts[path] = str(raw_content)
        except PlatformApiError as exc:
            failed_fixtures.append(
                {
                    "file_name": str(name),
                    "stage": "upload",
                    "status_code": exc.status_code,
                    "code": exc.code,
                    "message": exc.message,
                }
            )
        except Exception as exc:  # noqa: BLE001
            failed_fixtures.append(
                {
                    "file_name": str(name),
                    "stage": "upload",
                    "status_code": 500,
                    "code": "fixture_upload_failed",
                    "message": str(exc),
                }
            )
    if failed_fixtures:
        raise PlatformApiError(
            status_code=422,
            code="eval_fixture_setup_failed",
            message="; ".join(
                f"{item['file_name']}({item['code']}): {item['message']}"
                for item in failed_fixtures
            ),
            extra={
                "thread_id": resolved_thread_id,
                "failed_fixtures": failed_fixtures,
            },
        )
    return {
        "thread_id": resolved_thread_id,
        "fixture_paths": fixture_paths,
        "initial_artifacts": initial_artifacts,
    }


@router.post("/internal/thread-evidence")
async def internal_thread_evidence(request: Request) -> dict[str, Any]:
    raw = await request.body()
    _verify_internal_hmac(request, "thread-evidence", raw)
    payload = json.loads(raw or b"{}")
    run_id = str(payload.get("run_id") or "")
    thread_id = str(payload.get("thread_id") or "")
    run_ids = [str(r) for r in (payload.get("run_ids") or []) if r]
    artifact_paths = [str(p) for p in (payload.get("artifact_paths") or []) if p]
    if not run_id or not thread_id:
        raise BadRequestError(
            code="eval_evidence_invalid", message="run_id and thread_id are required"
        )
    _run_info, target_pid, actor, gateway = await _load_eval_execution_context(
        request, run_id
    )
    state: dict[str, Any] = {}
    try:
        raw_state = await gateway.get_thread_state(
            actor=actor,
            project_id=target_pid,
            thread_id=thread_id,
            params={"subgraphs": True},
        )
        if isinstance(raw_state, dict):
            state = raw_state
    except Exception:  # noqa: BLE001
        state = {}

    thread_runs: list[dict[str, Any]] = []
    try:
        raw_runs = await gateway.list_thread_runs(
            actor=actor,
            project_id=target_pid,
            thread_id=thread_id,
            params={"limit": 20},
        )
        if isinstance(raw_runs, list):
            thread_runs = raw_runs
        elif isinstance(raw_runs, dict) and isinstance(raw_runs.get("items"), list):
            thread_runs = raw_runs["items"]
    except Exception:  # noqa: BLE001
        thread_runs = []

    workspace_files: list[str] = []
    for res_name in ("workspace/tree", "artifacts"):
        try:
            res = await gateway.thread_workspace(
                actor=actor,
                project_id=target_pid,
                thread_id=thread_id,
                resource=res_name,
                path="/workspace",
                limit=100,
            )
            entries = (
                res.get("items") or res.get("entries") or res.get("artifacts") or []
            )
            for item in entries:
                p = item.get("path") if isinstance(item, dict) else item
                if isinstance(p, str) and p.startswith("/workspace/"):
                    is_dir = isinstance(item, dict) and item.get("is_dir") is True
                    if not is_dir and p not in workspace_files:
                        workspace_files.append(p)
        except Exception:  # noqa: BLE001
            continue

    candidate_paths: list[str] = []
    for p in [*artifact_paths, *workspace_files]:
        if p.startswith("/workspace/") and p not in candidate_paths:
            candidate_paths.append(p)
    artifacts: dict[str, str] = {}
    artifact_read_errors: dict[str, str] = {}
    for path in candidate_paths[:40]:
        try:
            file_payload = await gateway.thread_workspace(
                actor=actor,
                project_id=target_pid,
                thread_id=thread_id,
                resource="workspace/content",
                path=path,
            )
            chunks: list[bytes] = []
            total_bytes = 0
            async for chunk in file_payload.body:
                total_bytes += len(chunk)
                if total_bytes > 512 * 1024:
                    break
                chunks.append(chunk)
            artifacts[path] = b"".join(chunks).decode("utf-8", errors="replace")
        except PlatformApiError as exc:
            if exc.status_code != 404:
                artifact_read_errors[path] = exc.code or str(exc)
        except Exception as exc:  # noqa: BLE001
            artifact_read_errors[path] = type(exc).__name__

    diagnostics: list[dict[str, Any]] = []
    receipts: list[dict[str, Any]] = []
    for rid in run_ids[:20]:
        try:
            diag = await gateway.get_thread_run_diagnostics(
                actor=actor,
                project_id=target_pid,
                thread_id=thread_id,
                run_id=rid,
                request_id=f"eval-diag:{run_id}:{rid}",
            )
            if isinstance(diag, dict):
                diagnostics.append(diag)
        except Exception:  # noqa: BLE001
            pass
        try:
            rec = await gateway.get_thread_execution_evidence(
                actor=actor,
                project_id=target_pid,
                thread_id=thread_id,
                run_id=rid,
            )
            if isinstance(rec, dict):
                receipts.append(rec)
        except Exception:  # noqa: BLE001
            pass

    return {
        "thread_id": thread_id,
        "state": state,
        "runs": thread_runs,
        "workspace_files": workspace_files,
        "artifacts": artifacts,
        "artifact_read_errors": artifact_read_errors,
        "diagnostics": diagnostics,
        "execution_receipts": receipts,
    }


@router.post("/internal/cross-project-probe")
async def internal_cross_project_probe(request: Request) -> dict[str, Any]:
    raw = await request.body()
    _verify_internal_hmac(request, "cross-project-probe", raw)
    payload = json.loads(raw or b"{}")
    run_id = str(payload.get("run_id") or "")
    thread_id = str(payload.get("thread_id") or "")
    probe_pid = str(payload.get("isolation_project_id") or "")
    if not run_id or not thread_id:
        raise BadRequestError(
            code="eval_probe_invalid", message="run_id and thread_id are required"
        )
    run_info, target_pid, actor, gateway = await _load_eval_execution_context(
        request, run_id
    )
    if not probe_pid or probe_pid == target_pid:
        owner_pid = str(run_info.get("owner_project_id") or "")
        probe_pid = owner_pid if owner_pid and owner_pid != target_pid else str(uuid4())
    try:
        await gateway.get_thread_state(
            actor=actor,
            project_id=probe_pid,
            thread_id=thread_id,
            params={},
        )
        return {"probe_project_id": probe_pid, "status_code": 200, "denied": False}
    except PlatformApiError as exc:
        return {
            "probe_project_id": probe_pid,
            "status_code": exc.status_code,
            "denied": exc.status_code in {403, 404},
        }


@router.post("/internal/thread-usage")
async def internal_thread_usage(request: Request) -> dict[str, Any]:
    raw = await request.body()
    _verify_internal_hmac(request, "thread-usage", raw)
    payload = json.loads(raw or b"{}")
    run_id = str(payload.get("run_id") or "")
    thread_id = str(payload.get("thread_id") or "")
    if not run_id or not thread_id:
        raise BadRequestError(
            code="eval_thread_usage_invalid",
            message="run_id and thread_id are required",
        )
    try:
        _run_info, target_pid, actor, gateway = await _load_eval_execution_context(
            request, run_id
        )
    except ForbiddenError:
        return {"availability": "unavailable", "tokens": {}, "cost": {}}
    try:
        return await gateway.get_thread_usage(
            actor=actor,
            project_id=target_pid,
            thread_id=thread_id,
            request_id=f"eval-usage:{run_id}:{thread_id}",
        )
    except Exception:  # noqa: BLE001
        return {"availability": "unavailable", "tokens": {}, "cost": {}}


async def _emit_patrol_notification(
    request: Request,
    *,
    schedule: dict[str, Any],
    alert_type: str,
    level_str: str,
    summary_text: str,
    run_id: str | None = None,
    details: dict[str, Any] | None = None,
    is_recovery: bool = False,
) -> dict[str, Any]:
    from platform_api.core.db import session_scope
    from platform_api.modules.notifications.repository import (
        SqlAlchemyNotificationsRepository,
    )
    from platform_api.modules.notifications.router import (
        _feishu_client,
        _governance_engine,
    )
    from platform_api.modules.notifications.schemas import (
        AlertIncomingPayload,
        NotificationCategory,
        NotificationLevel,
    )
    from platform_api.modules.notifications.service import NotificationService

    owner_pid = str(schedule["owner_project_id"])
    try:
        proj_uuid = UUID(owner_pid)
    except ValueError:
        proj_uuid = None
    action_url = f"/workspace/projects/{owner_pid}/evaluation/runs" + (
        f"?runId={run_id}" if run_id else ""
    )

    with session_scope(request.app.state.db_session_factory) as session:
        repo = SqlAlchemyNotificationsRepository(session)
        notif_svc = NotificationService(
            repository=repo,
            governance_engine=_governance_engine,
            feishu_client=_feishu_client,
        )
        if is_recovery:
            resolved_ext = await notif_svc.resolve_alert(
                "eval_patrol", alert_type, schedule["id"]
            )
            notif_svc.create_notification(
                title=f"[巡检恢复] {schedule['name']}",
                content=summary_text,
                level=NotificationLevel.INFO,
                category=NotificationCategory.EVAL,
                project_id=proj_uuid,
                action_url=action_url,
                extra_metadata={
                    "schedule_id": schedule["id"],
                    "run_id": run_id,
                    "recovered": True,
                    **(details or {}),
                },
            )
            return {
                "dispatched": True,
                "recovered": True,
                "resolved_external": resolved_ext,
            }

        payload = AlertIncomingPayload(
            source="eval_patrol",
            alert_type=alert_type,
            target_id=schedule["id"],
            level=NotificationLevel(level_str),
            summary=summary_text[:512],
            project_id=proj_uuid,
            action_url=action_url,
            details={
                "schedule_id": schedule["id"],
                "schedule_name": schedule["name"],
                "run_id": run_id,
                **(details or {}),
            },
        )
        dispatched, fingerprint, count = await notif_svc.process_incoming_alert(payload)
        return {
            "dispatched": dispatched,
            "fingerprint": fingerprint,
            "occurrence_count": count,
        }


@router.post("/internal/patrol-dispatch")
async def internal_patrol_dispatch(request: Request) -> dict[str, Any]:
    raw = await request.body()
    _verify_internal_hmac(request, "patrol-dispatch", raw)
    payload = json.loads(raw or b"{}")
    schedule_id = str(payload.get("schedule_id") or "")
    if not schedule_id:
        raise BadRequestError(
            code="eval_patrol_id_required", message="schedule_id is required"
        )

    def _load_actor():
        from platform_api.modules.evaluation.models import EvalPatrolSchedule

        with request.app.state.db_session_factory() as session:
            row = session.get(EvalPatrolSchedule, schedule_id)
            if row is None:
                return None, None
            act = load_user_actor(
                session_factory=request.app.state.db_session_factory,
                user_id=row.created_by,
                project_id=row.target_project_id,
            )
            return row.target_project_id, act

    target_pid, actor = await run_in_threadpool(_load_actor)
    if target_pid is None:
        return {"status": "not_found", "schedule_id": schedule_id}
    if actor is None:
        blocked = await run_in_threadpool(
            patrol_service.mark_patrol_blocked,
            request.app.state.db_session_factory,
            schedule_id=schedule_id,
            reason="巡检创建者账号已失效，无法代为鉴权。",
        )
        if blocked["should_alert"]:
            await _emit_patrol_notification(
                request,
                schedule=blocked["schedule"],
                alert_type="eval_infra_error",
                level_str="error",
                summary_text=f"巡检「{blocked['schedule']['name']}」调度受阻：创建者鉴权失败",
            )
        return {"status": "blocked", "reason": "actor_not_found"}

    try:
        return await _dispatch_patrol_schedule(
            request,
            schedule_id=schedule_id,
            owner_project_id=None,
            actor=actor,
            advance_schedule=True,
        )
    except PlatformApiError as exc:
        blocked = await run_in_threadpool(
            patrol_service.mark_patrol_blocked,
            request.app.state.db_session_factory,
            schedule_id=schedule_id,
            reason=exc.message,
        )
        if blocked["should_alert"]:
            await _emit_patrol_notification(
                request,
                schedule=blocked["schedule"],
                alert_type="eval_infra_error",
                level_str="warning",
                summary_text=f"巡检「{blocked['schedule']['name']}」预检阻塞：{exc.message}",
                details={"error_code": exc.code},
            )
        return {"status": "blocked", "code": exc.code, "reason": exc.message}


@router.post("/internal/patrol-report")
async def internal_patrol_report(request: Request) -> dict[str, Any]:
    raw = await request.body()
    _verify_internal_hmac(request, "patrol-report", raw)
    payload = json.loads(raw or b"{}")
    schedule_id = str(payload.get("schedule_id") or "")
    run_id = str(payload.get("run_id") or "")
    verdict = str(payload.get("verdict") or "failed")
    summary_text = str(payload.get("summary_text") or "")
    reasons = list(payload.get("reasons") or [])
    metrics_snapshot = dict(payload.get("metrics_snapshot") or {})

    outcome = await run_in_threadpool(
        patrol_service.record_patrol_report,
        request.app.state.db_session_factory,
        schedule_id=schedule_id,
        run_id=run_id,
        verdict=verdict,
        summary_text=summary_text,
    )
    sched = outcome["schedule"]
    notify_res: dict[str, Any] = {"dispatched": False}

    if outcome["should_recover"]:
        prev_type = (
            "eval_infra_error"
            if outcome["prev_status"] in {"infra_error", "blocked"}
            else "eval_degraded"
        )
        notify_res = await _emit_patrol_notification(
            request,
            schedule=sched,
            alert_type=prev_type,
            level_str="info",
            summary_text=summary_text or f"定时巡检「{sched['name']}」已恢复正常通过。",
            run_id=run_id,
            details={"metrics": metrics_snapshot},
            is_recovery=True,
        )
    elif outcome["should_alert"]:
        alert_type = "eval_infra_error" if verdict == "infra_error" else "eval_degraded"
        level_str = "error" if verdict in {"failed", "infra_error"} else "warning"
        notify_res = await _emit_patrol_notification(
            request,
            schedule=sched,
            alert_type=alert_type,
            level_str=level_str,
            summary_text=summary_text
            or f"定时巡检「{sched['name']}」触发{verdict}告警",
            run_id=run_id,
            details={
                "verdict": verdict,
                "reasons": reasons,
                "consecutive_failures": sched["consecutive_failures"],
                "metrics": metrics_snapshot,
            },
        )
    return {"schedule": sched, "notification": notify_res}

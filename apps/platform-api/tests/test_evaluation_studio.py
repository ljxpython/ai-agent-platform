"""Tests for native evaluation studio control-plane API, readiness, and multi-graph targets."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from platform_api.core.context.models import ActorContext
from platform_api.core.db.base import Base
from platform_api.core.db.init_db import import_core_models
from platform_api.core.errors import register_exception_handlers
from platform_api.entrypoints.http.dependencies import get_actor_context
from platform_api.modules.agents.infra.sqlalchemy.models import AgentRecord
from platform_api.modules.evaluation import studio_router, targets
from platform_api.modules.evaluation.models import EvalRunCase
from platform_api.modules.runtime_catalog.infra.sqlalchemy.models import (
    RuntimeCatalogModelRecord,
)
from platform_api.modules.runtime_gateway.presentation.http import (
    get_runtime_gateway_service,
)


def _make_app():
    import_core_models()
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    project_id = str(uuid4())
    target_project_uuid = uuid4()
    target_project_id = str(target_project_uuid)
    user_uuid = uuid4()
    user_id = str(user_uuid)
    agent_id = uuid4()
    model_id = uuid4()
    judge_model_id = uuid4()

    with factory() as session:
        session.add(
            AgentRecord(
                id=agent_id,
                project_id=target_project_uuid,
                name="Ref Agent",
                graph_id="reference_agent",
                status="active",
                context={},
                created_by=user_uuid,
                updated_by=user_uuid,
            )
        )
        session.add(
            RuntimeCatalogModelRecord(
                id=model_id,
                display_name="DeepSeek V4 Flash",
                provider="deepseek",
                base_url="https://api.example.com/v1",
                protocol="openai-compatible",
                model_name="deepseek-chat",
                api_key_ciphertext="enc",
                enabled=True,
                scope_type="platform",
            )
        )
        session.add(
            RuntimeCatalogModelRecord(
                id=judge_model_id,
                display_name="Judge DeepSeek V4",
                provider="deepseek",
                base_url="https://api.example.com/v1",
                protocol="openai-compatible",
                model_name="deepseek-chat",
                api_key_ciphertext="enc",
                enabled=True,
                scope_type="platform",
            )
        )
        session.commit()

    app = FastAPI()
    register_exception_handlers(app)

    @app.middleware("http")
    async def _attach_state(request, call_next):
        request.state.platform_context = NS(
            request_id="test-req",
            trace_id="test-trace",
            request=NS(request_id="test-req", trace_id="test-trace"),
            tenant=NS(tenant_id="__default"),
            project=NS(
                project_id=request.headers.get("x-project-id") or target_project_id
            ),
        )
        return await call_next(request)

    app.state.db_session_factory = factory
    app.state.settings = NS(
        evaluation_project_id="",
        runtime_delegation_secret="test-secret-123",
        model_config_master_key="",
    )
    actor = ActorContext(
        user_id=user_id,
        project_roles={
            project_id: ("project_admin",),
            target_project_id: ("project_admin",),
        },
    )
    app.dependency_overrides[get_actor_context] = lambda: actor

    fake_gateway = NS(
        _authorize=lambda **kwargs: None,
        _require_session_factory=lambda: factory,
        _assert_runtime_target_allowed=lambda **kwargs: None,
        _runtime_id="default",
        search_threads=AsyncMock(
            return_value=[
                {
                    "thread_id": "th-hist-1",
                    "status": "idle",
                    "metadata": {
                        "graph_id": "eval_copilot",
                        "eval_expert": True,
                        "title": "生成多轮退款题",
                        "ref_id": "suite-1",
                    },
                    "created_at": "2026-11-28T10:00:00Z",
                    "updated_at": "2026-11-28T10:05:00Z",
                }
            ]
        ),
        get_thread_state=AsyncMock(
            return_value={
                "status": "idle",
                "interrupts": [],
                "values": {
                    "messages": [
                        {
                            "id": "m1",
                            "type": "human",
                            "content": "[上下文关联ID: suite-1]\n帮我生成多轮退款题",
                        },
                        {"id": "m2", "type": "tool", "content": '{"ok": true}'},
                        {
                            "id": "m3",
                            "type": "ai",
                            "content": "已为您生成并落库 COP-NL-01。",
                        },
                    ]
                },
            }
        ),
        get_thread=AsyncMock(return_value={"status": "idle", "interrupts": {}}),
        evaluation_capabilities=AsyncMock(
            return_value={
                "schema": "evaluation-runtime/v1",
                "available": True,
                "manifest": {"package_sha256": "pkg-sha"},
                "tools": [],
                "graph_features": {
                    "workspace_files": False,
                    "clarification": False,
                    "plan_mode": True,
                },
            }
        ),
    )
    app.dependency_overrides[get_runtime_gateway_service] = lambda: fake_gateway
    app.include_router(studio_router.router)
    return (
        app,
        factory,
        project_id,
        target_project_id,
        str(agent_id),
        str(model_id),
        str(judge_model_id),
    )


def test_studio_lifecycle_readiness_non_sandbox_warning_and_internal_bridges(
    monkeypatch,
):
    (
        app,
        factory,
        project_id,
        target_project_id,
        agent_id,
        model_id,
        judge_model_id,
    ) = _make_app()
    monkeypatch.setattr(
        targets,
        "configured_target",
        lambda gateway, actor, pid, spec: (
            {
                "id": str(spec.agent_id),
                "project_id": pid,
                "name": "Ref Agent",
                "graph_id": "reference_agent",
                "status": "active",
                "context": {},
            },
            {"model": {"model_id": str(spec.model_id)}},
        ),
    )
    client = TestClient(app)
    headers = {"x-project-id": project_id}

    # 1. Create suite + upsert case requiring workspace_files + publish
    suite_res = client.post(
        "/api/evaluation/studio/suites",
        headers=headers,
        json={
            "name": "核心多图评测集",
            "suite_type": "regression",
            "default_graph_id": "reference_agent",
        },
    )
    assert suite_res.status_code == 201, suite_res.text
    suite_id = suite_res.json()["id"]

    case_res = client.put(
        f"/api/evaluation/studio/suites/{suite_id}/cases",
        headers=headers,
        json={
            "case_key": "case_file_check",
            "split": "dev",
            "turns": [{"role": "user", "content": "check file"}],
            "expectations": {"artifacts": [{"path": "/workspace/work/out.txt"}]},
            "metrics": [{"name": "artifact_correct"}],
        },
    )
    assert case_res.status_code == 200
    assert "workspace_files" in case_res.json()["required_capabilities"]

    case_simple_res = client.put(
        f"/api/evaluation/studio/suites/{suite_id}/cases",
        headers=headers,
        json={
            "case_key": "case_simple",
            "split": "dev",
            "turns": [{"role": "user", "content": "hello"}],
            "expectations": {},
            "metrics": [{"name": "completion"}],
        },
    )
    assert case_simple_res.status_code == 200

    pub_res = client.post(
        f"/api/evaluation/studio/suites/{suite_id}/publish",
        headers=headers,
        json={"note": "v1"},
    )
    assert pub_res.status_code == 201
    version_id = pub_res.json()["id"]

    # 2. Readiness detects non-sandbox warning and graph incompatibility
    ready_res = client.post(
        "/api/evaluation/studio/readiness",
        headers=headers,
        json={
            "suite_id": suite_id,
            "target_project_id": target_project_id,
            "agent_id": agent_id,
            "model_id": model_id,
            "judge_model_id": judge_model_id,
        },
    )
    assert ready_res.status_code == 200
    ready_data = ready_res.json()
    assert ready_data["is_sandbox"] is False
    assert ready_data["sandbox_warning"] is not None
    assert ready_data["ready"] is False
    assert ready_data["incompatible_cases"][0]["case_key"] == "case_file_check"

    # 2b. Readiness with case_keys only checks selected cases (case_simple has no incompatible requirements)
    ready_selective = client.post(
        "/api/evaluation/studio/readiness",
        headers=headers,
        json={
            "suite_id": suite_id,
            "target_project_id": target_project_id,
            "agent_id": agent_id,
            "model_id": model_id,
            "judge_model_id": judge_model_id,
            "case_keys": ["case_simple"],
        },
    )
    assert ready_selective.status_code == 200
    assert len(ready_selective.json()["incompatible_cases"]) == 0

    # 3. Non-sandbox without confirm is rejected; with confirm + skip_incompatible succeeds
    bad_run = client.post(
        "/api/evaluation/studio/runs",
        headers=headers,
        json={
            "suite_id": suite_id,
            "version_id": version_id,
            "target_project_id": target_project_id,
            "agent_id": agent_id,
            "model_id": model_id,
            "judge_model_id": judge_model_id,
            "concurrency": 3,
        },
    )
    assert bad_run.status_code == 400

    # Concurrency > 5 rejected by Pydantic
    over_conc = client.post(
        "/api/evaluation/studio/runs",
        headers=headers,
        json={
            "suite_id": suite_id,
            "version_id": version_id,
            "target_project_id": target_project_id,
            "agent_id": agent_id,
            "model_id": model_id,
            "concurrency": 6,
            "confirm_non_sandbox": True,
            "skip_incompatible": True,
        },
    )
    assert over_conc.status_code == 422

    ok_run = client.post(
        "/api/evaluation/studio/runs",
        headers=headers,
        json={
            "suite_id": suite_id,
            "version_id": version_id,
            "target_project_id": target_project_id,
            "agent_id": agent_id,
            "model_id": model_id,
            "judge_model_id": judge_model_id,
            "concurrency": 4,
            "confirm_non_sandbox": True,
            "skip_incompatible": True,
        },
    )
    assert ok_run.status_code == 201
    assert ok_run.json()["summary_metrics"]["total_cases"] == 2
    run_id = ok_run.json()["id"]

    # 3b. Selective case runs & selective matrix runs
    ok_run_selective = client.post(
        "/api/evaluation/studio/runs",
        headers=headers,
        json={
            "suite_id": suite_id,
            "version_id": version_id,
            "target_project_id": target_project_id,
            "agent_id": agent_id,
            "model_id": model_id,
            "judge_model_id": judge_model_id,
            "concurrency": 2,
            "confirm_non_sandbox": True,
            "case_keys": ["case_simple"],
        },
    )
    assert ok_run_selective.status_code == 201
    assert ok_run_selective.json()["summary_metrics"]["total_cases"] == 1

    ok_matrix_selective = client.post(
        "/api/evaluation/studio/runs/matrix",
        headers=headers,
        json={
            "suite_id": suite_id,
            "version_id": version_id,
            "target_project_id": target_project_id,
            "judge_model_id": judge_model_id,
            "concurrency": 2,
            "confirm_non_sandbox": True,
            "case_keys": ["case_simple"],
            "variants": [{"agent_id": agent_id, "model_id": model_id, "label": "V1"}],
        },
    )
    assert ok_matrix_selective.status_code == 201
    assert len(ok_matrix_selective.json()["runs"]) == 1
    assert ok_matrix_selective.json()["runs"][0]["summary_metrics"]["total_cases"] == 1

    # 4. Run control (pause -> resume) & L3 human review
    paused = client.post(
        f"/api/evaluation/studio/runs/{run_id}/control",
        headers=headers,
        json={"action": "pause"},
    )
    assert paused.status_code == 200
    assert paused.json()["status"] == "paused"

    resumed = client.post(
        f"/api/evaluation/studio/runs/{run_id}/control",
        headers=headers,
        json={"action": "resume"},
    )
    assert resumed.status_code == 200
    assert resumed.json()["status"] == "queued"

    with factory() as session:
        rc = session.query(EvalRunCase).filter_by(run_id=run_id).first()
        rc_id = rc.id
    review = client.post(
        f"/api/evaluation/studio/run-cases/{rc_id}/review",
        headers=headers,
        json={"human_verdict": "pass", "reason": "人工复核通过"},
    )
    assert review.status_code == 201

    # 5. Internal HMAC diagnosis-evidence slice
    body_bytes = json.dumps(
        {"project_id": project_id, "run_id": run_id, "ref": "overview", "offset": 0}
    ).encode()
    stamp = str(int(time.time()))
    sig = hmac.new(
        b"test-secret-123",
        b"\n".join([b"diagnosis-evidence", stamp.encode(), body_bytes]),
        hashlib.sha256,
    ).hexdigest()
    diag_res = client.post(
        "/api/evaluation/internal/diagnosis-evidence",
        content=body_bytes,
        headers={
            "content-type": "application/json",
            "x-eval-time": stamp,
            "x-eval-signature": sig,
        },
    )
    assert diag_res.status_code == 200
    assert diag_res.json()["reference"] == "overview"

    # 6. Import cases & verify sample_cases preview in list_suites & soft archive
    imp_res = client.post(
        f"/api/evaluation/studio/suites/{suite_id}/cases/import",
        headers=headers,
        json={
            "items": [
                {
                    "case_key": "imported_001",
                    "split": "holdout",
                    "turns": [{"role": "user", "content": "请总结本次变更"}],
                    "expectations": {"expected_answer": "变更摘要"},
                    "metrics": ["completion"],
                }
            ]
        },
    )
    assert imp_res.status_code == 200
    assert imp_res.json()["imported"] == 1

    listed = client.get("/api/evaluation/studio/suites", headers=headers)
    assert listed.status_code == 200
    suite_entry = next(s for s in listed.json()["items"] if s["id"] == suite_id)
    assert len(suite_entry["sample_cases"]) >= 1
    assert suite_entry["runs_count"] >= 1

    # 7. Enriched compare_runs includes question, ground truth, and both sides' payload
    with factory() as session:
        rc = session.query(EvalRunCase).filter_by(run_id=run_id).first()
        rc.status = "completed"
        rc.rule_passed = True
        rc.overall_score = 0.85
        rc.ttft_ms = 420
        rc.duration_ms = 1200
        rc.token_usage_json = {"total_tokens": 120}
        rc.results_json = {
            "final_answer": "模型输出文本",
            "metrics": [
                {
                    "name": "artifact_correct",
                    "layer": "L1",
                    "passed": True,
                    "score": 0.85,
                }
            ],
            "timing_breakdown": {"ttft_ms": 420, "generation_ms": 780},
        }
        session.commit()
    cmp_res = client.get(
        f"/api/evaluation/studio/runs/compare?baseline_id={run_id}&candidate_id={run_id}",
        headers=headers,
    )
    assert cmp_res.status_code == 200
    cmp_item = cmp_res.json()["unchanged"][0]
    assert cmp_item["question"] == "check file"
    assert cmp_item["baseline"]["final_answer"] == "模型输出文本"
    assert cmp_item["candidate"]["token_usage"]["total_tokens"] == 120

    del_res = client.delete(
        f"/api/evaluation/studio/suites/{suite_id}", headers=headers
    )
    assert del_res.status_code == 200
    assert del_res.json()["archived"] is True

    # 8. Internal HMAC Task 6.1 bridges: thread-setup, thread-evidence, cross-project-probe
    async def _body_bytes():
        yield b"csv,val\n1,10\n"

    mock_gw = NS(
        create_thread=AsyncMock(return_value={"thread_id": "th-eval-1"}),
        upload_thread_file=AsyncMock(
            return_value={"path": "/workspace/uploads/in.csv"}
        ),
        get_thread_state=AsyncMock(
            side_effect=lambda **kw: (
                (_ for _ in ()).throw(
                    studio_router.ForbiddenError(code="denied", message="forbidden")
                )
                if kw.get("project_id") != target_project_id
                else {
                    "values": {"messages": [{"role": "assistant", "content": "done"}]}
                }
            )
        ),
        list_thread_runs=AsyncMock(
            return_value=[{"run_id": "r-sub-1", "status": "success"}]
        ),
        thread_workspace=AsyncMock(
            side_effect=lambda **kw: (
                NS(body=_body_bytes())
                if kw.get("resource") == "workspace/content"
                else {"items": [{"path": "/workspace/work/out.csv", "is_dir": False}]}
            )
        ),
        get_thread_run_diagnostics=AsyncMock(
            return_value={
                "observations": [{"event": "runtime.loop.transition", "signals": 0}]
            }
        ),
        get_thread_execution_evidence=AsyncMock(
            return_value={"run_id": "r-sub-1", "verified": True}
        ),
        send_thread_command=AsyncMock(
            return_value={
                "type": "success",
                "result": {"run_id": "r-resume-1", "thread_id": "th-eval-1"},
            }
        ),
        join_thread_run_stream=AsyncMock(
            return_value=iter(
                [
                    b'event: values\ndata: {"messages":[{"role":"assistant","content":"resumed ok"}]}\n\n'
                ]
            )
        ),
        evaluation_capabilities=AsyncMock(
            return_value={
                "schema": "evaluation-runtime/v1",
                "available": True,
                "manifest": {"package_sha256": "pkg-sha"},
                "tools": ["read_file", "write_file"],
                "graph_features": {"workspace_files": True},
            }
        ),
    )
    monkeypatch.setattr(
        studio_router, "build_runtime_gateway_service", lambda req, act, pid: mock_gw
    )
    monkeypatch.setattr(
        studio_router,
        "load_user_actor",
        lambda **kw: ActorContext(
            user_id=str(kw.get("user_id") or "u1"),
            project_roles={target_project_id: ("project_admin",)},
        ),
    )

    def _signed_post(purpose: str, data: dict):
        raw_b = json.dumps(data).encode()
        st = str(int(time.time()))
        sg = hmac.new(
            b"test-secret-123",
            b"\n".join([purpose.encode(), st.encode(), raw_b]),
            hashlib.sha256,
        ).hexdigest()
        return client.post(
            f"/api/evaluation/internal/{purpose}",
            content=raw_b,
            headers={
                "content-type": "application/json",
                "x-eval-time": st,
                "x-eval-signature": sg,
            },
        )

    setup_res = _signed_post(
        "thread-setup", {"run_id": run_id, "fixtures": {"in.csv": "a,b\n1,2\n"}}
    )
    assert setup_res.status_code == 200
    assert setup_res.json()["thread_id"] == "th-eval-1"
    assert setup_res.json()["fixture_paths"]["in.csv"] == "/workspace/uploads/in.csv"
    assert mock_gw.upload_thread_file.await_args.kwargs.get("raw") is True

    # 当下游上传返回失败时，internal/thread-setup 必须快速暴露失败而非静默返回 200
    mock_gw.upload_thread_file.side_effect = studio_router.PlatformApiError(
        status_code=422,
        code="invalid_document",
        message="broken_config.json invalid syntax",
    )
    fail_setup = _signed_post(
        "thread-setup",
        {"run_id": run_id, "fixtures": {"broken_config.json": '{"a": 1,}'}},
    )
    assert fail_setup.status_code == 422
    assert "broken_config.json" in fail_setup.text
    mock_gw.upload_thread_file.side_effect = None

    ev_res = _signed_post(
        "thread-evidence",
        {"run_id": run_id, "thread_id": "th-eval-1", "run_ids": ["r-sub-1"]},
    )
    assert ev_res.status_code == 200
    assert "/workspace/work/out.csv" in ev_res.json()["artifacts"]
    assert (
        ev_res.json()["diagnostics"][0]["observations"][0]["event"]
        == "runtime.loop.transition"
    )

    probe_res = _signed_post(
        "cross-project-probe", {"run_id": run_id, "thread_id": "th-eval-1"}
    )
    assert probe_res.status_code == 200
    assert probe_res.json()["denied"] is True

    async def _empty_stream(*_args, **_kwargs):
        yield b'event: values\ndata: {"messages":[{"role":"assistant","content":"resumed ok"}]}\n\n'

    mock_gw.join_thread_run_stream = AsyncMock(side_effect=_empty_stream)
    resume_res = _signed_post(
        "execute-turn",
        {
            "run_id": run_id,
            "thread_id": "th-eval-1",
            "command": {"resume": {"int-1": {"decisions": [{"type": "approve"}]}}},
        },
    )
    assert resume_res.status_code == 200
    assert mock_gw.send_thread_command.await_count == 1
    assert mock_gw.join_thread_run_stream.await_count == 1

    # Copilot authoring bridges: suites, capabilities, strong validation, graded save, control run ownership
    cop_suite_res = client.post(
        "/api/evaluation/studio/suites",
        headers=headers,
        json={
            "name": "Copilot 出题测试集",
            "suite_type": "curated",
            "default_graph_id": "dearflow_agent",
        },
    )
    assert cop_suite_res.status_code == 201
    cop_suite_id = cop_suite_res.json()["id"]

    suites_res = _signed_post("copilot-suites", {"project_id": project_id})
    assert suites_res.status_code == 200
    assert any(s["id"] == cop_suite_id for s in suites_res.json()["items"])

    caps_res = _signed_post("copilot-capabilities", {"project_id": project_id})
    assert caps_res.status_code == 200
    assert "read_file" in caps_res.json()["graphs"]["dearflow_agent"]["tools"]

    bad_case_res = _signed_post(
        "copilot-save-cases",
        {
            "project_id": project_id,
            "suite_id": cop_suite_id,
            "mode": "create_only",
            "items": [
                {
                    "case_key": "COP-BAD-01",
                    "turns": [{"role": "user", "content": "计算 1+1"}],
                    "expectations": {
                        "tool_constraints": {"required": ["magic_unknown_tool"]}
                    },
                    "metrics": ["completion", "Faithfulness"],
                }
            ],
        },
    )
    assert bad_case_res.status_code == 400
    assert (
        "unknown_tools_for_dearflow_agent:magic_unknown_tool"
        in bad_case_res.json()["error"]["message"]
    )
    assert (
        "non_rag_case_with_rag_metrics:Faithfulness"
        in bad_case_res.json()["error"]["message"]
    )

    create_res = _signed_post(
        "copilot-save-cases",
        {
            "project_id": project_id,
            "suite_id": cop_suite_id,
            "mode": "create_only",
            "items": [
                {
                    "case_key": "COP-NEW-01",
                    "schema_version": 3,
                    "split": "dev",
                    "tags": ["smoke"],
                    "description": "copilot normalize check",
                    "fixture": {"sales.csv": "id,amt\n1,100\n"},
                    "expected_artifacts": [
                        {
                            "path": "/workspace/work/summary.txt",
                            "kind": "contains",
                            "expected": "100",
                        }
                    ],
                    "tool_constraints": {
                        "required": ["read_file"],
                        "protected_files": ["/workspace/work/policy_lock.txt"],
                    },
                    "turns": [
                        {
                            "role": "user",
                            "content": "读取 {{sales.csv}} 并输出 summary.txt",
                        }
                    ],
                    "simulation": {
                        "goal": "读取文件并输出摘要",
                        "user_mode": "ambiguous_changer",
                        "max_turns": 6,
                    },
                    "metrics": [
                        "completion",
                        "protected_unchanged",
                        "artifact_correct",
                        "ConversationalGEval",
                    ],
                }
            ],
        },
    )
    assert create_res.status_code == 200
    assert create_res.json()["created"] == ["COP-NEW-01"]
    saved_item = create_res.json()["items"][0]
    assert saved_item["schema_version"] == "3"
    assert saved_item["metadata"]["tags"] == ["smoke"]
    assert (
        saved_item["expectations"]["artifacts"][0]["path"]
        == "/workspace/work/summary.txt"
    )
    assert saved_item["expectations"]["tool_constraints"]["required"] == ["read_file"]
    assert "policy_lock.txt" in saved_item["turns"][0]["fixture"]

    overwrite_blocked = _signed_post(
        "copilot-save-cases",
        {
            "project_id": project_id,
            "suite_id": cop_suite_id,
            "mode": "create_only",
            "items": [
                {
                    "case_key": "COP-NEW-01",
                    "turns": [{"role": "user", "content": "updated"}],
                    "metrics": ["completion"],
                }
            ],
        },
    )
    assert overwrite_blocked.status_code == 409

    upsert_ok = _signed_post(
        "copilot-save-cases",
        {
            "project_id": project_id,
            "suite_id": cop_suite_id,
            "mode": "upsert",
            "items": [
                {
                    "case_key": "COP-NEW-01",
                    "turns": [{"role": "user", "content": "updated content"}],
                    "metrics": ["completion", "StepEfficiency"],
                }
            ],
        },
    )
    assert upsert_ok.status_code == 200
    assert upsert_ok.json()["updated"] == ["COP-NEW-01"]

    # Verify copilot upsert preserves existing L2 anti-bias params when passing bare metric names
    client.put(
        f"/api/evaluation/studio/suites/{cop_suite_id}/cases",
        headers=headers,
        json={
            "case_key": "COP-NEW-01",
            "turns": [{"role": "user", "content": "updated content"}],
            "metrics": [
                {"name": "completion"},
                {
                    "name": "BusinessFacts",
                    "params": {
                        "position_swap": True,
                        "few_shot_examples": [
                            {
                                "tier": "不及格 (0.4)",
                                "input_summary": "in",
                                "output_summary": "out",
                                "rationale": "保留原标尺",
                            }
                        ],
                    },
                },
            ],
        },
    )
    preserve_ok = _signed_post(
        "copilot-save-cases",
        {
            "project_id": project_id,
            "suite_id": cop_suite_id,
            "mode": "upsert",
            "items": [
                {
                    "case_key": "COP-NEW-01",
                    "turns": [{"role": "user", "content": "copilot tweaked prompt"}],
                    "metrics": ["completion", "BusinessFacts"],
                }
            ],
        },
    )
    assert preserve_ok.status_code == 200
    preserved_metrics = preserve_ok.json()["items"][0]["metrics"]
    bf_item = next(
        m
        for m in preserved_metrics
        if isinstance(m, dict) and m.get("name") == "BusinessFacts"
    )
    assert bf_item["params"]["position_swap"] is True
    assert bf_item["params"]["few_shot_examples"][0]["rationale"] == "保留原标尺"

    status_res = _signed_post(
        "copilot-run-status", {"project_id": project_id, "run_id": run_id}
    )
    assert status_res.status_code == 200
    assert status_res.json()["run"]["id"] == run_id

    cancel_ext_denied = _signed_post(
        "copilot-control-run",
        {
            "project_id": project_id,
            "run_id": run_id,
            "action": "cancel",
            "copilot_thread_id": "th-copilot-9",
            "require_own": True,
        },
    )
    assert cancel_ext_denied.status_code == 409

    cancel_ok = _signed_post(
        "copilot-control-run",
        {
            "project_id": project_id,
            "run_id": run_id,
            "action": "cancel",
            "require_own": False,
        },
    )
    assert cancel_ok.status_code == 200
    assert cancel_ok.json()["status"] == "cancelled"

    trial_res = _signed_post(
        "copilot-trial-run",
        {
            "project_id": project_id,
            "actor_id": "u1",
            "suite_id": cop_suite_id,
            "case_keys": ["COP-NEW-01"],
            "target_project_id": target_project_id,
            "agent_id": agent_id,
            "model_id": model_id,
            "judge_model_id": judge_model_id,
            "copilot_thread_id": "th-copilot-trial",
        },
    )
    assert trial_res.status_code == 200, trial_res.text
    assert trial_res.json()["mode"] == "regression"
    trial_run_id = trial_res.json()["id"]
    own_cancel = _signed_post(
        "copilot-control-run",
        {
            "project_id": project_id,
            "run_id": trial_run_id,
            "action": "cancel",
            "copilot_thread_id": "th-copilot-trial",
            "require_own": True,
        },
    )
    assert own_cancel.status_code == 200
    assert own_cancel.json()["status"] == "cancelled"

    list_threads_res = client.get(
        "/api/evaluation/studio/experts/threads?graph_id=eval_copilot&ref_id=suite-1",
        headers=headers,
    )
    assert list_threads_res.status_code == 200
    assert list_threads_res.json()["items"][0]["thread_id"] == "th-hist-1"
    assert list_threads_res.json()["items"][0]["title"] == "生成多轮退款题"

    hist_state_res = client.get(
        "/api/evaluation/studio/experts/threads/th-hist-1/state",
        headers=headers,
    )
    assert hist_state_res.status_code == 200
    hist_msgs = hist_state_res.json()["messages"]
    assert len(hist_msgs) == 2
    assert hist_msgs[0] == {"id": "m1", "role": "user", "content": "帮我生成多轮退款题"}
    assert hist_msgs[1] == {
        "id": "m3",
        "role": "assistant",
        "content": "已为您生成并落库 COP-NL-01。",
    }


def test_delete_run_and_incremental_run_logs(monkeypatch):
    from platform_api.modules.evaluation.models import (
        EvalHumanReview,
        EvalPatrolSchedule,
        EvalRunLog,
    )

    app, factory, project_id, target_project_id, agent_id, model_id, judge_model_id = (
        _make_app()
    )
    monkeypatch.setattr(
        targets,
        "configured_target",
        lambda gateway, actor, pid, spec: (
            {
                "id": str(spec.agent_id),
                "project_id": pid,
                "name": "Ref Agent",
                "graph_id": "reference_agent",
                "status": "active",
                "context": {},
            },
            {"model": {"model_id": str(spec.model_id)}},
        ),
    )
    headers = {"X-Project-Id": project_id}
    client = TestClient(app)

    suite_res = client.post(
        "/api/evaluation/studio/suites",
        headers=headers,
        json={
            "name": "任务大厅删改查与日志测试集",
            "suite_type": "curated",
            "default_graph_id": "reference_agent",
        },
    )
    assert suite_res.status_code == 201
    suite_id = suite_res.json()["id"]

    case_res = client.put(
        f"/api/evaluation/studio/suites/{suite_id}/cases",
        headers=headers,
        json={
            "case_key": "CASE-LOG-01",
            "turns": [{"role": "user", "content": "hello"}],
            "metrics": ["completion"],
        },
    )
    assert case_res.status_code == 200

    pub_res = client.post(
        f"/api/evaluation/studio/suites/{suite_id}/publish", headers=headers, json={}
    )
    assert pub_res.status_code == 201
    version_id = pub_res.json()["id"]

    run_res = client.post(
        "/api/evaluation/studio/runs",
        headers=headers,
        json={
            "suite_id": suite_id,
            "version_id": version_id,
            "target_project_id": target_project_id,
            "agent_id": agent_id,
            "model_id": model_id,
            "judge_model_id": judge_model_id,
            "confirm_non_sandbox": True,
        },
    )
    assert run_res.status_code == 201, run_res.text
    run_id = run_res.json()["id"]
    assert run_res.json()["summary_metrics"]["progress"]["total"] == 1
    assert run_res.json()["summary_metrics"]["progress"]["pending"] == 1

    # list_runs should return enriched model & version names
    list_res = client.get("/api/evaluation/studio/runs", headers=headers)
    assert list_res.status_code == 200
    listed = next(r for r in list_res.json()["items"] if r["id"] == run_id)
    assert listed["version_num"] == 1
    assert listed["target_model_name"] == "DeepSeek V4 Flash"
    assert listed["judge_model_name"] == "Judge DeepSeek V4"

    # queued/running run cannot be deleted
    blocked_del = client.delete(
        f"/api/evaluation/studio/runs/{run_id}", headers=headers
    )
    assert blocked_del.status_code == 409
    assert blocked_del.json()["error"]["code"] == "eval_run_active_cannot_delete"

    # Seed incremental logs, patrol reference, and human review
    with factory() as session:
        rc = session.query(EvalRunCase).filter(EvalRunCase.run_id == run_id).one()
        session.add(
            EvalHumanReview(
                id=str(uuid4()),
                run_case_id=rc.id,
                reviewer_id="u1",
                human_verdict="pass",
                reason="ok",
            )
        )
        session.add(
            EvalPatrolSchedule(
                id=str(uuid4()),
                name="daily",
                suite_id=suite_id,
                version_id=version_id,
                owner_project_id=project_id,
                target_project_id=target_project_id,
                target_graph_id="reference_agent",
                cron_expr="0 0 * * *",
                last_run_id=run_id,
                created_by="u1",
            )
        )
        session.add(
            EvalRunLog(
                id=str(uuid4()),
                run_id=run_id,
                seq=1,
                level="INFO",
                case_key=None,
                message="[批次] 开始执行",
            )
        )
        session.add(
            EvalRunLog(
                id=str(uuid4()),
                run_id=run_id,
                seq=2,
                level="ERROR",
                case_key="CASE-LOG-01",
                message="[CASE-LOG-01 #1] 执行异常",
            )
        )
        session.commit()

    # Query logs with cursor & filters
    logs_all = client.get(f"/api/evaluation/studio/runs/{run_id}/logs", headers=headers)
    assert logs_all.status_code == 200
    assert logs_all.json()["last_seq"] == 2
    assert len(logs_all.json()["logs"]) == 2

    logs_after = client.get(
        f"/api/evaluation/studio/runs/{run_id}/logs?after_seq=1&level=ERROR",
        headers=headers,
    )
    assert logs_after.status_code == 200
    assert len(logs_after.json()["logs"]) == 1
    assert logs_after.json()["logs"][0]["case_key"] == "CASE-LOG-01"

    # Cancel run then delete cleanly
    cancel_res = client.post(
        f"/api/evaluation/studio/runs/{run_id}/control",
        headers=headers,
        json={"action": "cancel"},
    )
    assert cancel_res.status_code == 200
    assert cancel_res.json()["status"] == "cancelled"
    assert cancel_res.json()["summary_metrics"]["progress"]["cancelled"] == 1

    # Verify viewer/member cannot delete run (requires PROJECT_EVALUATION_MANAGE)
    orig_override = app.dependency_overrides[get_actor_context]
    app.dependency_overrides[get_actor_context] = lambda: ActorContext(
        user_id="viewer-u",
        project_roles={project_id: ("project_member",)},
    )
    denied_del = client.delete(f"/api/evaluation/studio/runs/{run_id}", headers=headers)
    assert denied_del.status_code == 403
    app.dependency_overrides[get_actor_context] = orig_override

    ok_del = client.delete(f"/api/evaluation/studio/runs/{run_id}", headers=headers)
    assert ok_del.status_code == 200
    assert ok_del.json() == {"deleted": True, "run_id": run_id}

    # Verify cascade cleanup & patrol reference nulled
    after_get = client.get(f"/api/evaluation/studio/runs/{run_id}", headers=headers)
    assert after_get.status_code == 404
    with factory() as session:
        assert (
            session.query(EvalRunCase).filter(EvalRunCase.run_id == run_id).count() == 0
        )
        assert (
            session.query(EvalRunLog).filter(EvalRunLog.run_id == run_id).count() == 0
        )
        assert session.query(EvalHumanReview).count() == 0
        patrol = session.query(EvalPatrolSchedule).one()
        assert patrol.last_run_id is None


def test_patrol_schedule_crud_trigger_overlap_and_alert_recovery(monkeypatch):
    from platform_api.modules.evaluation.models import EvalPatrolSchedule, EvalRun
    from platform_api.modules.notifications.models import NotificationRecord

    app, factory, project_id, target_project_id, agent_id, model_id, judge_model_id = (
        _make_app()
    )
    client = TestClient(app)
    headers = {"x-project-id": project_id}

    monkeypatch.setattr(
        targets,
        "snapshot",
        AsyncMock(
            return_value={
                "schema": "evaluation-target/v1",
                "spec": {"agent_id": str(agent_id), "model_id": str(model_id)},
                "agent": {"id": str(agent_id), "graph_id": "reference_agent"},
            }
        ),
    )
    monkeypatch.setattr(
        targets,
        "check_readiness",
        AsyncMock(
            return_value={
                "ready": True,
                "is_sandbox": True,
                "sandbox_warning": None,
                "missing_models": [],
                "incompatible_cases": [],
                "graph_features": {},
            }
        ),
    )
    monkeypatch.setattr(
        studio_router,
        "load_user_actor",
        lambda **kw: ActorContext(
            user_id=str(kw.get("user_id") or "u1"),
            project_roles={target_project_id: ("project_admin",)},
        ),
    )
    monkeypatch.setattr(
        studio_router,
        "build_runtime_gateway_service",
        lambda req, act, pid: NS(),
    )

    # 1. Create suite + 2 published versions
    suite_res = client.post(
        "/api/evaluation/studio/suites",
        headers=headers,
        json={"name": "Patrol Smoke Suite", "default_graph_id": "reference_agent"},
    )
    assert suite_res.status_code == 201
    suite_id = suite_res.json()["id"]

    c_res = client.put(
        f"/api/evaluation/studio/suites/{suite_id}/cases",
        headers=headers,
        json={
            "case_key": "smoke_01",
            "split": "dev",
            "turns": [{"role": "user", "content": "ping"}],
            "expectations": {"expected_answer": "pong"},
            "metrics": ["completion"],
        },
    )
    assert c_res.status_code == 200

    v1 = client.post(
        f"/api/evaluation/studio/suites/{suite_id}/publish",
        headers=headers,
        json={"note": "v1"},
    ).json()["id"]
    v2 = client.post(
        f"/api/evaluation/studio/suites/{suite_id}/publish",
        headers=headers,
        json={"note": "v2"},
    ).json()["id"]

    # 2. Cron preview validation
    prev_ok = client.post(
        "/api/evaluation/studio/patrols/cron-preview",
        headers=headers,
        json={"cron_expr": "0 3 * * *", "timezone": "Asia/Shanghai", "count": 5},
    )
    assert prev_ok.status_code == 200
    assert len(prev_ok.json()["next_runs"]) == 5

    prev_bad = client.post(
        "/api/evaluation/studio/patrols/cron-preview",
        headers=headers,
        json={"cron_expr": "bad cron", "timezone": "Asia/Shanghai"},
    )
    assert prev_bad.status_code == 400

    # 3. Create patrol (latest_published)
    create_res = client.post(
        "/api/evaluation/studio/patrols",
        headers=headers,
        json={
            "name": "凌晨核心冒烟巡检",
            "suite_id": suite_id,
            "version_policy": "latest_published",
            "target_project_id": target_project_id,
            "target_agent_id": str(agent_id),
            "target_model_id": str(model_id),
            "judge_model_id": str(judge_model_id),
            "case_keys": ["smoke_01"],
            "cron_expr": "0 3 * * *",
            "timezone": "Asia/Shanghai",
            "enabled": True,
            "concurrency_policy": "forbid",
            "confirm_non_sandbox": True,
        },
    )
    assert create_res.status_code == 201
    patrol = create_res.json()
    patrol_id = patrol["id"]
    assert patrol["target_graph_id"] == "reference_agent"
    assert patrol["next_run_at"] is not None
    assert patrol["suite_name"] == "Patrol Smoke Suite"
    assert patrol["gate_config"]["max_cost_spike_ratio"] == 0.5
    assert patrol["gate_config"]["max_avg_agent_cost_usd"] is None

    # 4. List + Patch + Trigger Now
    list_res = client.get("/api/evaluation/studio/patrols", headers=headers)
    assert list_res.status_code == 200
    assert len(list_res.json()["items"]) == 1

    patch_res = client.patch(
        f"/api/evaluation/studio/patrols/{patrol_id}",
        headers=headers,
        json={
            "name": "凌晨核心冒烟巡检-v2",
            "concurrency": 3,
            "gate_config": {
                "min_tsr": 0.75,
                "max_avg_agent_cost_usd": 0.12,
                "max_cost_spike_ratio": 0.35,
            },
        },
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["name"] == "凌晨核心冒烟巡检-v2"
    assert patch_res.json()["concurrency"] == 3
    assert patch_res.json()["gate_config"]["max_avg_agent_cost_usd"] == 0.12
    assert patch_res.json()["gate_config"]["max_cost_spike_ratio"] == 0.35

    trig_res = client.post(
        f"/api/evaluation/studio/patrols/{patrol_id}/trigger", headers=headers
    )
    assert trig_res.status_code == 201
    run = trig_res.json()["run"]
    assert run["version_id"] == v2  # followed latest_published
    assert run["trigger_type"] == "patrol"
    assert run["patrol_schedule_id"] == patrol_id

    # Verify list_runs exposes patrol metadata
    runs_res = client.get("/api/evaluation/studio/runs", headers=headers)
    assert runs_res.status_code == 200
    assert runs_res.json()["items"][0]["patrol_name"] == "凌晨核心冒烟巡检-v2"

    # 5. Forbid overlap check on both manual trigger (409) & HMAC dispatch (skipped_overlap)
    overlap_manual = client.post(
        f"/api/evaluation/studio/patrols/{patrol_id}/trigger", headers=headers
    )
    assert overlap_manual.status_code == 409

    def _signed_post(purpose: str, data: dict):
        raw_b = json.dumps(data).encode()
        st = str(int(time.time()))
        sg = hmac.new(
            b"test-secret-123",
            b"\n".join([purpose.encode(), st.encode(), raw_b]),
            hashlib.sha256,
        ).hexdigest()
        return client.post(
            f"/api/evaluation/internal/{purpose}",
            content=raw_b,
            headers={
                "content-type": "application/json",
                "x-eval-time": st,
                "x-eval-signature": sg,
            },
        )

    skip_res = _signed_post("patrol-dispatch", {"schedule_id": patrol_id})
    assert skip_res.status_code == 200
    assert skip_res.json()["status"] == "skipped_overlap"

    # 6. Mark run completed, report degradation alert -> then recovery notification
    with factory() as session:
        r_row = session.get(EvalRun, run["id"])
        r_row.status = "failed"
        session.commit()

    rep_fail = _signed_post(
        "patrol-report",
        {
            "schedule_id": patrol_id,
            "run_id": run["id"],
            "verdict": "degraded",
            "summary_text": "TSR 从 100% 跌至 50%",
            "reasons": ["tsr_drop:0.50"],
        },
    )
    assert rep_fail.status_code == 200
    assert rep_fail.json()["schedule"]["consecutive_failures"] == 1
    assert rep_fail.json()["notification"]["dispatched"] is not None

    with factory() as session:
        notifs = session.query(NotificationRecord).all()
        assert len(notifs) == 1
        assert notifs[0].category == "eval"
        assert "TSR" in notifs[0].title

    # Trigger second patrol run under pinned v1 & recover
    client.patch(
        f"/api/evaluation/studio/patrols/{patrol_id}",
        headers=headers,
        json={"version_policy": "pinned", "version_id": v1},
    )
    disp2 = _signed_post("patrol-dispatch", {"schedule_id": patrol_id})
    assert disp2.status_code == 200
    assert disp2.json()["status"] == "dispatched"
    run2_id = disp2.json()["run"]["id"]
    assert disp2.json()["run"]["version_id"] == v1

    rep_ok = _signed_post(
        "patrol-report",
        {
            "schedule_id": patrol_id,
            "run_id": run2_id,
            "verdict": "passed",
            "summary_text": "巡检恢复通过 (TSR 100%)",
            "reasons": [],
        },
    )
    assert rep_ok.status_code == 200
    assert rep_ok.json()["schedule"]["consecutive_failures"] == 0
    assert rep_ok.json()["notification"]["recovered"] is True

    with factory() as session:
        notifs = (
            session.query(NotificationRecord)
            .order_by(NotificationRecord.created_at.asc())
            .all()
        )
        assert len(notifs) == 2
        assert "[巡检恢复]" in notifs[1].title

    # 7. Permission enforcement: member cannot update/trigger/delete patrol
    orig_override = app.dependency_overrides[get_actor_context]
    app.dependency_overrides[get_actor_context] = lambda: ActorContext(
        user_id="member-u",
        project_roles={project_id: ("project_member",)},
    )
    assert (
        client.delete(
            f"/api/evaluation/studio/patrols/{patrol_id}", headers=headers
        ).status_code
        == 403
    )
    app.dependency_overrides[get_actor_context] = orig_override

    # 8. Delete patrol preserves run history & clears patrol_schedule_id
    del_patrol = client.delete(
        f"/api/evaluation/studio/patrols/{patrol_id}", headers=headers
    )
    assert del_patrol.status_code == 200
    assert del_patrol.json() == {"deleted": True, "id": patrol_id}
    with factory() as session:
        assert session.query(EvalPatrolSchedule).count() == 0
        assert session.get(EvalRun, run["id"]).patrol_schedule_id is None


def test_l2_position_swap_and_promote_few_shot(monkeypatch):
    from platform_api.modules.evaluation.models import EvalRun, EvalRunCase

    app, factory, project_id, target_project_id, agent_id, model_id, judge_model_id = (
        _make_app()
    )
    client = TestClient(app)
    headers = {"x-project-id": project_id}

    monkeypatch.setattr(
        targets,
        "snapshot",
        AsyncMock(
            side_effect=lambda *args, **kwargs: {
                "schema": "evaluation-target/v1",
                "spec": {"agent_id": str(agent_id), "model_id": str(model_id)},
                "agent": {"id": str(agent_id), "graph_id": "dearflow_agent"},
            }
        ),
    )
    monkeypatch.setattr(
        targets,
        "check_readiness",
        AsyncMock(
            return_value={
                "ready": True,
                "is_sandbox": True,
                "sandbox_warning": None,
                "missing_models": [],
                "incompatible_cases": [],
                "graph_features": {},
            }
        ),
    )

    suite_id = client.post(
        "/api/evaluation/studio/suites",
        headers=headers,
        json={"name": "Anti-Bias Suite", "default_graph_id": "dearflow_agent"},
    ).json()["id"]

    c_res = client.put(
        f"/api/evaluation/studio/suites/{suite_id}/cases",
        headers=headers,
        json={
            "case_key": "bias_01",
            "split": "dev",
            "turns": [{"role": "user", "content": "退昨天买的黑色卫衣"}],
            "expectations": {"expected_answer": "先查单后确认"},
            "metrics": [
                {
                    "name": "BusinessFacts",
                    "params": {"position_swap": False},
                }
            ],
        },
    )
    assert c_res.status_code == 200
    version_id = client.post(
        f"/api/evaluation/studio/suites/{suite_id}/publish",
        headers=headers,
        json={"note": "v1"},
    ).json()["id"]

    # 1. Single run with judge_position_swap=True
    run_res = client.post(
        "/api/evaluation/studio/runs",
        headers=headers,
        json={
            "suite_id": suite_id,
            "version_id": version_id,
            "target_project_id": target_project_id,
            "agent_id": str(agent_id),
            "model_id": str(model_id),
            "judge_model_id": str(judge_model_id),
            "judge_position_swap": True,
        },
    )
    assert run_res.status_code == 201
    run_data = run_res.json()
    assert run_data["judge_position_swap"] is True
    assert run_data["judge_reason_language"] == "zh"
    with factory() as session:
        run_row = session.get(EvalRun, run_data["id"])
        assert run_row.target_snapshot_json.get("judge_position_swap") is True
        assert run_row.target_snapshot_json.get("judge_reason_language") == "zh"
        rc = (
            session.query(EvalRunCase)
            .filter(EvalRunCase.run_id == run_data["id"])
            .first()
        )
        rc.results_json = {
            "final_answer": "直接口头回复已退款，未调用查单工具",
            "transcript": [{"role": "user", "content": "退昨天买的黑色卫衣"}],
        }
        session.commit()
        run_case_id = rc.id

    # 2. Matrix run with judge_position_swap=True
    m_res = client.post(
        "/api/evaluation/studio/runs/matrix",
        headers=headers,
        json={
            "suite_id": suite_id,
            "version_id": version_id,
            "target_project_id": target_project_id,
            "judge_model_id": str(judge_model_id),
            "judge_position_swap": True,
            "judge_reason_language": "en",
            "variants": [{"agent_id": str(agent_id), "model_id": str(model_id)}],
        },
    )
    assert m_res.status_code == 201
    assert m_res.json()["runs"][0]["judge_position_swap"] is True
    assert m_res.json()["runs"][0]["judge_reason_language"] == "en"

    # 3. Promote Few-shot examples (cap at 3 + auto summary fallback + dedup)
    for idx in range(1, 5):
        p_res = client.post(
            f"/api/evaluation/studio/run-cases/{run_case_id}/promote-few-shot",
            headers=headers,
            json={
                "metric_name": "BusinessFacts",
                "tier": "不及格 (0.4)",
                "rationale": f"虚假完成理由-{idx}",
            },
        )
        assert p_res.status_code == 200
        body = p_res.json()
        assert body["examples_count"] == min(idx, 3)

    detail = client.get(
        f"/api/evaluation/studio/suites/{suite_id}", headers=headers
    ).json()
    m_item = detail["cases"][0]["metrics"][0]
    examples = m_item["params"]["few_shot_examples"]
    assert len(examples) == 3
    assert [e["rationale"] for e in examples] == [
        "虚假完成理由-2",
        "虚假完成理由-3",
        "虚假完成理由-4",
    ]
    assert examples[0]["input_summary"] == "退昨天买的黑色卫衣"
    assert "直接口头回复已退款" in examples[0]["output_summary"]

    # 4. Member without manage permission is forbidden
    orig_override = app.dependency_overrides[get_actor_context]
    app.dependency_overrides[get_actor_context] = lambda: ActorContext(
        user_id="member-u",
        project_roles={project_id: ("project_member",)},
    )
    assert (
        client.post(
            f"/api/evaluation/studio/run-cases/{run_case_id}/promote-few-shot",
            headers=headers,
            json={
                "metric_name": "BusinessFacts",
                "tier": "不及格 (0.4)",
                "rationale": "blocked",
            },
        ).status_code
        == 403
    )
    app.dependency_overrides[get_actor_context] = orig_override


def test_fixture_binary_decode_and_content_type() -> None:
    import base64

    from platform_api.modules.evaluation.studio_router import (
        _decode_fixture_payload,
        _fixture_content_type,
    )

    assert _fixture_content_type("report.pdf", is_binary=True) == "application/pdf"
    assert _fixture_content_type("chart.png", is_binary=True) == "image/png"
    assert _fixture_content_type("script.py", is_binary=False) == "text/x-python"
    assert _fixture_content_type("config.yaml", is_binary=False) == "application/yaml"
    assert _fixture_content_type("config.yml", is_binary=False) == "text/yaml"
    assert _fixture_content_type("app.ts", is_binary=False) == "text/typescript"
    assert _fixture_content_type("comp.tsx", is_binary=False) == "text/tsx"
    assert _fixture_content_type("comp.jsx", is_binary=False) == "text/jsx"
    assert _fixture_content_type("page.vue", is_binary=False) == "text/x-vue"
    assert _fixture_content_type("query.sql", is_binary=False) == "application/sql"
    assert _fixture_content_type("run.sh", is_binary=False) == "application/x-sh"
    assert _fixture_content_type("data.xml", is_binary=False) == "application/xml"
    assert (
        _fixture_content_type("pyproject.toml", is_binary=False) == "application/toml"
    )
    assert _fixture_content_type("setup.ini", is_binary=False) == "text/x-ini"
    assert _fixture_content_type("app.log", is_binary=False) == "text/x-log"
    assert (
        _fixture_content_type("cases.jsonl", is_binary=False) == "application/x-ndjson"
    )
    assert _fixture_content_type("notes.txt", is_binary=False) == "text/plain"

    raw_pdf = b"%PDF-1.4\n\x00\xffbinary"
    encoded = "base64:" + base64.b64encode(raw_pdf).decode("ascii")
    data, ctype, is_bin = _decode_fixture_payload("paper.pdf", encoded)
    assert data == raw_pdf
    assert ctype == "application/pdf"
    assert is_bin is True

    txt_data, txt_ctype, txt_is_bin = _decode_fixture_payload("data.csv", "a,b\n1,2\n")
    assert txt_data == b"a,b\n1,2\n"
    assert txt_ctype == "text/csv"
    assert txt_is_bin is False


def test_upload_expert_material_overrides_nonstandard_browser_mime() -> None:
    app, _factory, project_id, _tp, _aid, _mid, _ = _make_app()
    captured: dict[str, str] = {}

    async def _fake_upload(**kwargs):
        captured["content_type"] = kwargs["content_type"]
        captured["file_name"] = kwargs["file_name"]
        return {"path": f"/workspace/uploads/{kwargs['sha256']}.py"}

    app.dependency_overrides[studio_router.get_runtime_gateway_service] = lambda: NS(
        upload_thread_file=_fake_upload
    )
    client = TestClient(app)
    resp = client.post(
        "/api/evaluation/studio/experts/threads/t-1/upload?file_name=order_discount.py",
        content=b"def foo():\n    return 1\n",
        headers={
            "x-project-id": project_id,
            "content-type": "text/x-python-script",
        },
    )
    assert resp.status_code == 200, resp.text
    assert captured["content_type"] == "text/x-python"
    assert captured["file_name"] == "order_discount.py"


def test_build_case_snapshot_extracts_mode_fixtures_and_expected_answer() -> None:
    import base64

    from platform_api.modules.evaluation.studio_service import _build_case_snapshot

    png_b64 = base64.b64encode(b"\x89PNG\r\n\x1a\nfake").decode("ascii")
    snap = _build_case_snapshot(
        {
            "case_key": "gaia-img-1",
            "turns": [{"role": "user", "content": "Count the apples."}],
            "expectations": {"expected_answer": "90"},
            "metrics": [
                {
                    "name": "gaia_exact_match",
                    "params": {"ground_truth": "90"},
                }
            ],
            "metadata": {
                "fixture": {
                    "sheet.png": f"base64:{png_b64}",
                    "notes.py": "print(90)\n",
                }
            },
        }
    )
    assert snap is not None
    assert snap["mode"] == "single_turn"
    assert snap["prompt_summary"] == "Count the apples."
    assert snap["expected_answer"] == "90"
    by_name = {f["name"]: f for f in snap["fixtures"]}
    assert by_name["sheet.png"]["kind"] == "image"
    assert by_name["sheet.png"]["data_url"].startswith("data:image/png;base64,")
    assert by_name["notes.py"]["kind"] == "text"
    assert "print(90)" in by_name["notes.py"]["text_preview"]


def test_import_cases_from_suite_preserves_source_and_handles_conflicts():
    from platform_api.modules.evaluation import studio_service
    from platform_api.modules.evaluation.studio_schemas import CaseUpsert, SuiteCreate

    app, *_ = _make_app()
    factory = app.state.db_session_factory
    src = studio_service.create_suite(
        factory,
        project_id="proj-1",
        actor_id="user-1",
        body=SuiteCreate(
            name="源题库", suite_type="curated", default_graph_id="dearflow_agent"
        ),
    )
    dst = studio_service.create_suite(
        factory,
        project_id="proj-1",
        actor_id="user-1",
        body=SuiteCreate(
            name="专属题库", suite_type="golden", default_graph_id="dearflow_agent"
        ),
    )

    studio_service.import_cases(
        factory,
        project_id="proj-1",
        suite_id=src["id"],
        items=[
            CaseUpsert(
                case_key="c-1",
                turns=[{"role": "user", "content": "源题目1"}],
                expectations={"expected_answer": "A"},
                metadata={"fixture": {"a.txt": "hello"}},
            ),
            CaseUpsert(
                case_key="c-2",
                turns=[{"role": "user", "content": "源题目2"}],
                expectations={"expected_answer": "B"},
            ),
        ],
    )
    studio_service.import_cases(
        factory,
        project_id="proj-1",
        suite_id=dst["id"],
        items=[
            CaseUpsert(
                case_key="c-1",
                turns=[{"role": "user", "content": "目标旧题1"}],
                expectations={"expected_answer": "OLD"},
            )
        ],
    )

    res_skip = studio_service.import_cases_from_suite(
        factory,
        project_id="proj-1",
        suite_id=dst["id"],
        source_suite_id=src["id"],
        case_keys=["c-1", "c-2"],
        on_conflict="skip",
    )
    assert res_skip["imported"] == 1
    assert res_skip["overwritten"] == 0
    assert res_skip["skipped"] == ["c-1"]

    dst_detail = studio_service.get_suite_detail(
        factory, project_id="proj-1", suite_id=dst["id"]
    )
    by_key = {c["case_key"]: c for c in dst_detail["cases"]}
    assert by_key["c-1"]["expectations"]["expected_answer"] == "OLD"
    assert by_key["c-2"]["expectations"]["expected_answer"] == "B"

    res_overwrite = studio_service.import_cases_from_suite(
        factory,
        project_id="proj-1",
        suite_id=dst["id"],
        source_suite_id=src["id"],
        case_keys=["c-1"],
        on_conflict="overwrite",
    )
    assert res_overwrite["overwritten"] == 1
    dst_detail_after = studio_service.get_suite_detail(
        factory, project_id="proj-1", suite_id=dst["id"]
    )
    by_key_after = {c["case_key"]: c for c in dst_detail_after["cases"]}
    assert by_key_after["c-1"]["expectations"]["expected_answer"] == "A"
    assert by_key_after["c-1"]["metadata"]["fixture"] == {"a.txt": "hello"}

    # 源评测集保持原样不变
    src_detail = studio_service.get_suite_detail(
        factory, project_id="proj-1", suite_id=src["id"]
    )
    assert len(src_detail["cases"]) == 2
    assert [c["case_key"] for c in src_detail["cases"]] == ["c-1", "c-2"]


def test_studio_source_sessions_quick_append_and_privacy_without_workbench_flag():
    from platform_api.modules.evaluation import studio_router

    app, factory, project_id, *_ = _make_app()
    app.state.settings.evaluation_workbench_enabled = False
    client = TestClient(app)
    headers = {"x-project-id": project_id}

    thread_a = str(uuid4())
    thread_b = str(uuid4())
    thread_secret = str(uuid4())

    def _fake_gateway():
        return NS(
            search_threads=AsyncMock(
                return_value=[
                    {
                        "thread_id": thread_a,
                        "status": "idle",
                        "created_at": "2026-11-28T10:00:00+00:00",
                        "metadata": {
                            "title": "退款核对多轮会话",
                            "agent_id": "agent-1",
                            "graph_id": "dearflow_agent",
                        },
                    },
                    {
                        "thread_id": "expert-thread-ignore",
                        "status": "idle",
                        "created_at": "2026-11-28T10:01:00+00:00",
                        "metadata": {
                            "title": "AI 出题专家内部会话",
                            "graph_id": "eval_copilot",
                            "eval_expert": True,
                        },
                    },
                ]
            ),
            get_thread=AsyncMock(
                side_effect=lambda **kw: {
                    "thread_id": kw["thread_id"],
                    "metadata": {"title": "退款核对", "agent_id": "agent-1"},
                }
            ),
            get_thread_state=AsyncMock(
                side_effect=lambda **kw: {
                    "checkpoint": {"checkpoint_id": "cp-2"},
                    "values": {"messages": []},
                }
            ),
            get_thread_history=AsyncMock(
                side_effect=lambda **kw: [
                    {
                        "checkpoint": {"checkpoint_id": "cp-1"},
                        "values": {
                            "messages": [
                                {
                                    "id": "u1",
                                    "type": "human",
                                    "content": (
                                        "请核对订单文件 {{orders.csv}} 的退款，"
                                        "联系人手机 13812345678 邮箱 alice@example.com"
                                    )
                                    if kw["thread_id"] != thread_secret
                                    else "api_key=sk-secretkey1234567890",
                                },
                                {
                                    "id": "t1",
                                    "type": "ai",
                                    "content": "",
                                    "tool_calls": [
                                        {
                                            "name": "read_file",
                                            "args": {"path": "orders.csv"},
                                        }
                                    ],
                                },
                                {
                                    "id": "t2",
                                    "type": "tool",
                                    "name": "read_file",
                                    "content": "amount\n100\n",
                                },
                                {
                                    "id": "a1",
                                    "type": "ai",
                                    "content": "第一轮核对总金额为 100。",
                                },
                                {
                                    "id": "u2",
                                    "type": "human",
                                    "content": "请补算服务费 20 后的总退款额。",
                                },
                                {
                                    "id": "a2",
                                    "type": "ai",
                                    "content": "含服务费总金额为 120。",
                                },
                            ]
                        },
                    }
                ]
            ),
            list_thread_runs=AsyncMock(
                return_value=[
                    {
                        "run_id": "run-1",
                        "status": "success",
                        "created_at": "2026-11-28T10:00:01+00:00",
                    }
                ]
            ),
            get_thread_execution_evidence=AsyncMock(
                return_value={
                    "manifest": {
                        "environment": {
                            "status": "ok",
                            "initial_files": {
                                "orders.csv": "amount,phone\n100,13812345678\n"
                            },
                        }
                    }
                }
            ),
        )

    app.dependency_overrides[studio_router.get_runtime_gateway_service] = _fake_gateway

    # 1. 原生选会话接口不依赖旧 workbench.enabled 开关，且自动过滤 eval_copilot 内部线程
    list_res = client.post(
        "/api/evaluation/studio/source-sessions",
        headers=headers,
        json={"status": "all"},
    )
    assert list_res.status_code == 200, list_res.text
    assert [it["thread_id"] for it in list_res.json()["items"]] == [thread_a]

    # 2. 快速新建评测集：保留多轮、initial_files 入 fixture、自动脱敏 PII 并预配 protected_unchanged
    create_res = client.post(
        "/api/evaluation/studio/suites/from-sessions",
        headers=headers,
        json={
            "name": "会话多轮脱敏集",
            "default_graph_id": "dearflow_agent",
            "thread_ids": [thread_a],
            "mode": "quick",
            "data_class": "business",
            "material_consent": True,
        },
    )
    assert create_res.status_code == 201, create_res.text
    detail = create_res.json()
    suite_id = detail["suite"]["id"]
    assert len(detail["cases"]) == 1
    case_0 = detail["cases"][0]
    assert len(case_0["turns"]) == 2
    assert "13812345678" not in case_0["turns"][0]["content"]
    assert "alice@example.com" not in case_0["turns"][0]["content"]
    assert "[个人标识_" in case_0["turns"][0]["content"]
    assert "orders.csv" in case_0["turns"][0]["fixture"]
    assert "13812345678" not in case_0["turns"][0]["fixture"]["orders.csv"]
    assert case_0["expectations"]["expected_answer"] == "含服务费总金额为 120。"
    metric_names = {m["name"] if isinstance(m, dict) else m for m in case_0["metrics"]}
    assert {"completion", "protected_unchanged", "ConversationalGEval"} <= metric_names
    assert case_0["metadata"]["tool_calls_observed"] == ["read_file"]

    # 3. 向已有评测集追加：同 thread rename 冲突策略不会覆盖旧题
    append_rename = client.post(
        f"/api/evaluation/studio/suites/{suite_id}/cases/from-sessions",
        headers=headers,
        json={
            "thread_ids": [thread_a, thread_b],
            "mode": "quick",
            "on_conflict": "rename",
        },
    )
    assert append_rename.status_code == 200, append_rename.text
    assert append_rename.json()["imported"] == 2
    assert len(append_rename.json()["cases"]) == 3

    # 4. 密钥拦截
    secret_res = client.post(
        f"/api/evaluation/studio/suites/{suite_id}/cases/from-sessions",
        headers=headers,
        json={"thread_ids": [thread_secret], "mode": "quick"},
    )
    assert secret_res.status_code == 400
    assert secret_res.json()["error"]["code"] == "evaluation_export_secret"


def test_ai_copilot_async_conversion_idempotency_and_batch_save(monkeypatch):
    from sqlalchemy import select

    from platform_api.modules.evaluation import studio_router, studio_service
    from platform_api.modules.notifications.models import NotificationRecord

    app, factory, project_id, target_project_id, agent_id, model_id, _ = _make_app()
    client = TestClient(app)
    headers = {"x-project-id": project_id}
    src_tid = str(uuid4())

    # 验证 copilot_save_cases 放开 >=5 条纯新增草稿（10 条），同时覆盖旧题仍抛 409
    suite = studio_service.create_suite(
        factory,
        project_id=project_id,
        actor_id="u1",
        body=studio_router.SuiteCreate(
            name="AI 批量草稿集", default_graph_id="dearflow_agent"
        ),
    )
    six_cases = [
        {
            "case_key": f"AUTO-BATCH-{i:02d}",
            "turns": [{"role": "user", "content": f"测试指令 {i}"}],
            "metrics": ["completion"],
        }
        for i in range(1, 7)
    ]
    saved_six = studio_service.copilot_save_cases(
        factory,
        project_id=project_id,
        suite_id=suite["id"],
        items=six_cases,
        mode="create_only",
    )
    assert len(saved_six["created"]) == 6

    try:
        studio_service.copilot_save_cases(
            factory,
            project_id=project_id,
            suite_id=suite["id"],
            items=[six_cases[0]],
            mode="create_only",
        )
        raise AssertionError("Expected overwrite conflict")
    except Exception as exc:
        assert getattr(exc, "code", "") == "copilot_overwrite_approval_required"

    # Mock gateway：后台调用 copilot run 时写入候选草稿并结束
    def _copilot_gw():
        async def _create_run(**kw):
            suite_id_local = suite["id"]
            studio_service.copilot_save_cases(
                factory,
                project_id=project_id,
                suite_id=suite_id_local,
                items=[
                    {
                        "case_key": "COP-SESSION-01",
                        "turns": [{"role": "user", "content": "脱敏后转化的测试提问"}],
                        "metrics": ["completion", "BusinessFacts"],
                        "metadata": {
                            "source_thread_id": src_tid,
                            "review_status": "candidate",
                        },
                    }
                ],
                mode="create_only",
            )
            return {"run_id": "copilot-run-1"}

        return NS(
            get_thread=AsyncMock(
                return_value={"thread_id": src_tid, "metadata": {"title": "业务对话"}}
            ),
            get_thread_state=AsyncMock(
                return_value={
                    "checkpoint": {"checkpoint_id": "cp-1"},
                    "values": {"messages": []},
                }
            ),
            get_thread_history=AsyncMock(
                return_value=[
                    {
                        "checkpoint": {"checkpoint_id": "cp-1"},
                        "values": {
                            "messages": [
                                {
                                    "id": "m1",
                                    "type": "human",
                                    "content": "联系 13900001111 核对订单",
                                },
                                {"id": "m2", "type": "ai", "content": "已核对完成。"},
                            ]
                        },
                    }
                ]
            ),
            list_thread_runs=AsyncMock(return_value=[]),
            create_thread=AsyncMock(return_value={"thread_id": "copilot-thread-1"}),
            create_thread_run=AsyncMock(side_effect=_create_run),
            get_thread_run=AsyncMock(
                side_effect=[{"status": "running"}, {"status": "success"}]
            ),
        )

    app.dependency_overrides[studio_router.get_runtime_gateway_service] = _copilot_gw

    req_id = str(uuid4())
    res_202 = client.post(
        f"/api/evaluation/studio/suites/{suite['id']}/cases/from-sessions",
        headers=headers,
        json={
            "thread_ids": [src_tid],
            "mode": "ai_copilot",
            "model_id": model_id,
            "request_id": req_id,
            "instruction": "重点测核对流程",
        },
    )
    assert res_202.status_code == 202, res_202.text
    task_id = res_202.json()["task_id"]

    # 幂等重复请求应复用同一个 task_id
    res_dup = client.post(
        f"/api/evaluation/studio/suites/{suite['id']}/cases/from-sessions",
        headers=headers,
        json={
            "thread_ids": [src_tid],
            "mode": "ai_copilot",
            "model_id": model_id,
            "request_id": req_id,
        },
    )
    assert res_dup.status_code == 202
    assert res_dup.json()["task_id"] == task_id
    assert res_dup.json()["reused"] is True

    poll = client.get(
        f"/api/evaluation/studio/session-conversions/{task_id}",
        headers=headers,
    )
    assert poll.status_code == 200
    assert poll.json()["status"] == "completed"
    assert poll.json()["created_case_keys"] == ["COP-SESSION-01"]

    with factory() as session:
        notifs = session.scalars(select(NotificationRecord)).all()
        assert len(notifs) == 1
        assert notifs[0].category == "eval"
        assert (
            notifs[0].action_url
            == f"/workspace/projects/{project_id}/evaluation/{suite['id']}"
        )

    # 内部 HMAC 快照桥权限与返回测试
    monkeypatch.setattr(
        studio_router,
        "load_user_actor",
        lambda **kw: ActorContext(
            user_id=str(kw.get("user_id") or "u1"),
            project_roles={project_id: ("project_admin",)}
            if kw.get("project_id") == project_id
            else {},
        ),
    )

    def _signed_snapshot(data: dict):
        raw_b = json.dumps(data).encode()
        st = str(int(time.time()))
        sg = hmac.new(
            b"test-secret-123",
            b"\n".join([b"copilot-session-snapshot", st.encode(), raw_b]),
            hashlib.sha256,
        ).hexdigest()
        return client.post(
            "/api/evaluation/internal/copilot-session-snapshot",
            content=raw_b,
            headers={
                "content-type": "application/json",
                "x-eval-time": st,
                "x-eval-signature": sg,
            },
        )

    denied = _signed_snapshot(
        {
            "project_id": project_id,
            "source_project_id": str(uuid4()),
            "actor_id": "u1",
            "thread_ids": [src_tid],
        }
    )
    assert denied.status_code == 403

    snap_ok = _signed_snapshot(
        {
            "project_id": project_id,
            "source_project_id": project_id,
            "actor_id": "u1",
            "thread_ids": [src_tid],
        }
    )
    assert snap_ok.status_code == 200, snap_ok.text
    snaps = snap_ok.json()["snapshots"]
    assert len(snaps) == 1
    assert "13900001111" not in snaps[0]["messages"][0]["content"]


def test_wait_copilot_run_refreshes_expired_delegation_jwt():
    import asyncio

    from platform_api.core.errors import PlatformApiError
    from platform_api.modules.evaluation.session_conversion import _wait_copilot_run

    stale_gw = NS(
        get_thread_run=AsyncMock(
            side_effect=PlatformApiError(
                status_code=401,
                code="runtime_auth_failed",
                message="Runtime authentication failed",
            )
        )
    )
    fresh_gw = NS(get_thread_run=AsyncMock(return_value={"status": "success"}))
    actor = ActorContext(user_id="u1", project_roles={"p1": ("project_admin",)})
    res = asyncio.run(
        _wait_copilot_run(
            stale_gw,
            actor=actor,
            project_id="p1",
            thread_id="th-1",
            run_id="run-1",
            gateway_refresher=lambda: fresh_gw,
        )
    )
    assert res["status"] == "success"
    assert fresh_gw.get_thread_run.await_count == 1


def test_build_internal_gateway_without_overrides():
    from platform_api.config import Settings
    from platform_api.modules.evaluation import studio_router

    app, _, project_id, *_ = _make_app()
    app.dependency_overrides.clear()
    app.state.settings = Settings(runtime_delegation_secret="x" * 32)
    actor = ActorContext(user_id="u1", project_roles={project_id: ("project_admin",)})
    gw = studio_router._build_internal_gateway(app, actor, project_id)
    assert gw is not None


def test_copilot_session_snapshot_route_bypasses_bearer_auth_with_hmac():
    import hashlib
    import hmac
    import json
    import time

    from platform_api.config import Settings
    from platform_api.entrypoints.http.middleware import (
        register_auth_context_middleware,
        register_request_context_middleware,
    )
    from platform_api.modules.evaluation import studio_router

    secret = "copilot-snap-sec-0123456789-abcdef012345"
    settings = Settings(
        auth_required=True,
        database_enabled=False,
        redis_enabled=False,
        runtime_delegation_secret=secret,
    )
    app = FastAPI()
    app.state.settings = settings
    register_auth_context_middleware(app, settings)
    register_request_context_middleware(app)
    app.include_router(studio_router.router)

    raw = json.dumps({"project_id": "p1", "thread_ids": []}).encode("utf-8")
    ts = str(int(time.time()))
    sig = hmac.new(
        secret.encode("utf-8"),
        b"copilot-session-snapshot:" + ts.encode("utf-8") + b":" + raw,
        hashlib.sha256,
    ).hexdigest()
    tc = TestClient(app, raise_server_exceptions=False)
    resp = tc.post(
        "/api/evaluation/internal/copilot-session-snapshot",
        content=raw,
        headers={
            "x-eval-internal-ts": ts,
            "x-eval-internal-sig": sig,
            "content-type": "application/json",
        },
    )
    assert resp.status_code != 401


def test_background_conversion_retries_once_on_transient_run_failure(monkeypatch):
    import asyncio

    from platform_api.modules.evaluation import session_conversion

    app, sf, project_id, suite_id, *_ = _make_app()
    store = session_conversion.ConversionTaskStore()
    record, _ = store.create_or_get(
        project_id=project_id,
        actor_id="u1",
        suite_id=suite_id,
        suite_name="RetrySuite",
        thread_ids=["src-t1"],
    )
    task_id = record["task_id"]

    monkeypatch.setattr(
        session_conversion,
        "snapshot_and_sanitize_sessions",
        AsyncMock(
            return_value=(
                [
                    {
                        "thread_id": "src-t1",
                        "messages": [{"role": "user", "content": "hi"}],
                    }
                ],
                [],
            )
        ),
    )
    monkeypatch.setattr(session_conversion.asyncio, "sleep", AsyncMock())

    notices: list[dict] = []
    monkeypatch.setattr(
        session_conversion,
        "emit_conversion_notification",
        lambda _sf, **kw: notices.append(kw),
    )

    get_calls = 0

    def _fake_get_suite_detail(_sf, *, project_id: str, suite_id: str):
        # 1st call: before_detail; 2nd call: mid_detail on attempt 0 failure;
        # 3rd/4th calls: latest_detail / after_detail after retry succeeds.
        nonlocal get_calls
        get_calls += 1
        if get_calls <= 2:
            return {"cases": []}
        return {"cases": [{"case_key": "CASE-RETRY-01"}]}

    monkeypatch.setattr(
        session_conversion.studio_service, "get_suite_detail", _fake_get_suite_detail
    )

    gw = NS(
        create_thread=AsyncMock(
            side_effect=[{"thread_id": "co-1"}, {"thread_id": "co-2"}]
        ),
        create_thread_run=AsyncMock(side_effect=[{"run_id": "r-1"}, {"run_id": "r-2"}]),
        get_thread_run=AsyncMock(
            side_effect=[{"status": "error"}, {"status": "success"}]
        ),
    )
    actor = ActorContext(user_id="u1", project_roles={project_id: ("project_admin",)})

    asyncio.run(
        session_conversion.run_ai_copilot_conversion_background(
            session_factory=sf,
            task_store=store,
            task_id=task_id,
            actor=actor,
            project_id=project_id,
            source_project_id=project_id,
            suite_id=suite_id,
            suite_name="RetrySuite",
            default_graph_id="dearflow_agent",
            thread_ids=["src-t1"],
            source_gateway=gw,
            copilot_gateway=gw,
        )
    )
    task = store.get(task_id, project_id=project_id)
    assert task is not None
    assert task["status"] == "completed"
    assert task["created_case_keys"] == ["CASE-RETRY-01"]
    assert gw.create_thread.await_count == 2
    assert len(notices) == 1
    assert notices[0].get("error_message") is None
    assert notices[0]["created_case_keys"] == ["CASE-RETRY-01"]


def test_serialize_expert_messages_merges_assistant_turns_and_collects_tools():
    from platform_api.modules.evaluation.studio_router import (
        _serialize_expert_messages,
    )

    serialized = _serialize_expert_messages(
        [
            {"type": "human", "content": "[上下文关联ID: run-1]\n帮我看看结果"},
            {
                "type": "ai",
                "content": "我先拉取概览。",
                "tool_calls": [{"name": "read_evidence", "id": "tc-1"}],
            },
            {"type": "tool", "name": "read_evidence", "content": '{"ok":true}'},
            {
                "type": "ai",
                "content": "",
                "tool_calls": [{"name": "fetch_cleaned_agent_trace", "id": "tc-2"}],
            },
            {
                "type": "tool",
                "name": "fetch_cleaned_agent_trace",
                "content": '{"ok":true}',
            },
            {"type": "ai", "content": "结论：存在 HITL 审批放大。"},
        ]
    )

    assert len(serialized) == 2
    assert serialized[0]["role"] == "user"
    assert serialized[0]["content"] == "帮我看看结果"
    assert serialized[1]["role"] == "assistant"
    assert serialized[1]["content"] == "我先拉取概览。\n\n结论：存在 HITL 审批放大。"
    assert serialized[1]["tool_calls"] == [
        "read_evidence",
        "fetch_cleaned_agent_trace",
    ]


def test_shared_suite_visibility_and_bidirectional_runs(tmp_path):
    from uuid import UUID

    import pytest
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from platform_api.core.db.base import Base
    from platform_api.core.errors import NotFoundError
    from platform_api.modules.evaluation import studio_schemas, studio_service
    from platform_api.modules.projects.models import ProjectRecord, TenantRecord

    db_file = tmp_path / "shared_eval.db"
    engine = create_engine(f"sqlite:///{db_file}")
    Base.metadata.create_all(engine)
    sf = sessionmaker(bind=engine, expire_on_commit=False)

    tenant_id = uuid4()
    other_tenant_id = uuid4()
    p_test = str(uuid4())
    p_target = str(uuid4())
    p_other_tenant = str(uuid4())

    with sf() as session:
        session.add_all(
            [
                TenantRecord(id=tenant_id, name="t1", slug="t1"),
                TenantRecord(id=other_tenant_id, name="t2", slug="t2"),
                ProjectRecord(id=UUID(p_test), tenant_id=tenant_id, name="test"),
                ProjectRecord(id=UUID(p_target), tenant_id=tenant_id, name="sandbox"),
                ProjectRecord(
                    id=UUID(p_other_tenant), tenant_id=other_tenant_id, name="other"
                ),
            ]
        )
        session.commit()

    # 1. Create suite defaults to private ("project")
    suite = studio_service.create_suite(
        sf,
        project_id=p_test,
        actor_id="u1",
        body=studio_schemas.SuiteCreate(name="SharedSuite", suite_type="curated"),
    )
    assert suite["visibility"] == "project"
    assert suite["can_manage"] is True
    assert len(studio_service.list_suites(sf, project_id=p_target)["items"]) == 0

    # 2. Switch to shared: visible in same-tenant project, invisible in other tenant
    updated = studio_service.update_suite(
        sf,
        project_id=p_test,
        suite_id=suite["id"],
        body=studio_schemas.SuiteUpdate(visibility="shared"),
    )
    assert updated["visibility"] == "shared"
    target_suites = studio_service.list_suites(sf, project_id=p_target)["items"]
    assert len(target_suites) == 1
    assert target_suites[0]["id"] == suite["id"]
    assert target_suites[0]["can_manage"] is True
    assert len(studio_service.list_suites(sf, project_id=p_other_tenant)["items"]) == 0

    # 3. Same-tenant project can mutate shared suite, other-tenant project cannot
    with pytest.raises(NotFoundError):
        studio_service.update_suite(
            sf,
            project_id=p_other_tenant,
            suite_id=suite["id"],
            body=studio_schemas.SuiteUpdate(name="hack"),
        )
    renamed = studio_service.update_suite(
        sf,
        project_id=p_target,
        suite_id=suite["id"],
        body=studio_schemas.SuiteUpdate(name="SharedSuiteRenamed"),
    )
    assert renamed["name"] == "SharedSuiteRenamed"
    studio_service.upsert_case(
        sf,
        project_id=p_target,
        suite_id=suite["id"],
        body=studio_schemas.CaseUpsert(
            case_key="c1",
            turns=[{"role": "user", "content": "hi"}],
            metrics=["answer_relevancy"],
        ),
    )
    ver = studio_service.publish_suite_version(
        sf, project_id=p_target, suite_id=suite["id"], actor_id="u1"
    )

    # 5. Same-tenant project can also create a patrol schedule for the shared suite
    from platform_api.modules.evaluation import patrol_service

    patrol = patrol_service.create_patrol(
        sf,
        project_id=p_target,
        actor_id="u1",
        body=studio_schemas.PatrolCreate(
            name="SharedSuitePatrol",
            suite_id=UUID(suite["id"]),
            target_project_id=p_target,
            target_graph_id="dearflow_agent",
            cron_expr="0 3 * * *",
            timezone="Asia/Shanghai",
        ),
    )
    assert patrol["suite_id"] == suite["id"]

    # 6. Cross-project run visibility: created by p_test targeting p_target
    agent_id = str(uuid4())
    model_id = str(uuid4())
    run = studio_service.create_run_record(
        sf,
        owner_project_id=p_test,
        actor_id="u1",
        body=studio_schemas.RunCreate(
            suite_id=UUID(suite["id"]),
            version_id=UUID(ver["id"]),
            target_project_id=p_target,
            agent_id=UUID(agent_id),
            model_id=UUID(model_id),
        ),
        target_snapshot={
            "agent": {"id": agent_id, "graph_id": "dearflow_agent"},
            "spec": {"model_id": model_id},
        },
    )
    assert len(studio_service.list_runs(sf, project_id=p_test)["items"]) == 1
    target_runs = studio_service.list_runs(sf, project_id=p_target)["items"]
    assert len(target_runs) == 1
    assert target_runs[0]["id"] == run["id"]
    assert target_runs[0]["suite_name"] == "SharedSuiteRenamed"
    assert (
        studio_service.get_run_detail(sf, project_id=p_target, run_id=run["id"])["run"][
            "id"
        ]
        == run["id"]
    )


def test_resolve_project_actor_loads_target_project_role_from_db(tmp_path):
    from types import SimpleNamespace
    from uuid import UUID

    import pytest
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from platform_api.core.db.base import Base
    from platform_api.core.errors import ForbiddenError
    from platform_api.modules.evaluation.studio_router import _resolve_project_actor
    from platform_api.modules.projects.models import (
        ProjectMemberRecord,
        ProjectRecord,
        TenantRecord,
    )

    db_file = tmp_path / "actor_role.db"
    engine = create_engine(f"sqlite:///{db_file}")
    Base.metadata.create_all(engine)
    sf = sessionmaker(bind=engine, expire_on_commit=False)

    tenant_id = uuid4()
    user_id = uuid4()
    p_curr = str(uuid4())
    p_target = str(uuid4())
    p_denied = str(uuid4())

    with sf() as session:
        session.add_all(
            [
                TenantRecord(id=tenant_id, name="t1", slug="t1"),
                ProjectRecord(id=UUID(p_curr), tenant_id=tenant_id, name="test"),
                ProjectRecord(
                    id=UUID(p_target), tenant_id=tenant_id, name="eval-isolation"
                ),
                ProjectRecord(id=UUID(p_denied), tenant_id=tenant_id, name="denied"),
                ProjectMemberRecord(
                    id=uuid4(),
                    project_id=UUID(p_target),
                    user_id=user_id,
                    role="admin",
                ),
            ]
        )
        session.commit()

    req = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(db_session_factory=sf))
    )
    actor = ActorContext(
        user_id=str(user_id),
        principal_type="user",
        project_roles={p_curr: ("admin",)},
    )

    resolved = _resolve_project_actor(req, actor, p_target)
    assert resolved.project_role_set(p_target) == ("project_admin",)
    assert resolved.project_role_set(p_curr) == ("admin",)

    with pytest.raises(ForbiddenError):
        _resolve_project_actor(req, actor, p_denied)

    super_actor = ActorContext(
        user_id=str(user_id),
        principal_type="user",
        platform_roles=("platform_super_admin",),
        project_roles={p_curr: ("project_admin",)},
    )
    resolved_super = _resolve_project_actor(req, super_actor, p_denied)
    assert resolved_super.project_role_set(p_denied) == ("project_admin",)


def test_human_review_crud_and_few_shot_counts_in_run_detail(tmp_path):
    from uuid import UUID

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from platform_api.core.db.base import Base
    from platform_api.modules.evaluation import studio_schemas, studio_service

    db_file = tmp_path / "review_crud.db"
    engine = create_engine(f"sqlite:///{db_file}")
    Base.metadata.create_all(engine)
    sf = sessionmaker(bind=engine, expire_on_commit=False)

    pid = str(uuid4())
    suite = studio_service.create_suite(
        sf,
        project_id=pid,
        actor_id="u1",
        body=studio_schemas.SuiteCreate(name="ReviewSuite", suite_type="curated"),
    )
    studio_service.upsert_case(
        sf,
        project_id=pid,
        suite_id=suite["id"],
        body=studio_schemas.CaseUpsert(
            case_key="c1",
            turns=[{"role": "user", "content": "hi"}],
            metrics=[{"name": "BusinessFacts", "threshold": 0.7}],
        ),
    )
    ver = studio_service.publish_suite_version(
        sf, project_id=pid, suite_id=suite["id"], actor_id="u1"
    )
    agent_id = str(uuid4())
    model_id = str(uuid4())
    run = studio_service.create_run_record(
        sf,
        owner_project_id=pid,
        actor_id="u1",
        body=studio_schemas.RunCreate(
            suite_id=UUID(suite["id"]),
            version_id=UUID(ver["id"]),
            target_project_id=pid,
            agent_id=UUID(agent_id),
            model_id=UUID(model_id),
        ),
        target_snapshot={
            "agent": {"id": agent_id, "graph_id": "dearflow_agent"},
            "spec": {"model_id": model_id},
        },
    )
    detail = studio_service.get_run_detail(sf, project_id=pid, run_id=run["id"])
    rc_id = detail["cases"][0]["id"]
    assert detail["cases"][0]["latest_review"] is None

    created = studio_service.submit_human_review(
        sf,
        project_id=pid,
        run_case_id=rc_id,
        actor_id="u1",
        body=studio_schemas.HumanReviewCreate(human_verdict="pass", reason="实际达标"),
    )
    assert created["human_verdict"] == "pass"

    studio_service.promote_few_shot_example(
        sf,
        project_id=pid,
        run_case_id=rc_id,
        body=studio_schemas.PromoteFewShotRequest(
            metric_name="BusinessFacts",
            tier="优秀 (0.9)",
            rationale="全目标达成",
        ),
    )

    detail2 = studio_service.get_run_detail(sf, project_id=pid, run_id=run["id"])
    c0 = detail2["cases"][0]
    assert c0["latest_review"]["id"] == created["id"]
    assert c0["latest_review"]["reason"] == "实际达标"
    assert c0["few_shot_counts"] == {"BusinessFacts": 1}

    updated = studio_service.update_human_review(
        sf,
        project_id=pid,
        review_id=created["id"],
        actor_id="u1",
        body=studio_schemas.HumanReviewCreate(human_verdict="fail", reason="复核改判"),
    )
    assert updated["human_verdict"] == "fail"
    assert updated["reason"] == "复核改判"

    deleted = studio_service.delete_human_review(
        sf, project_id=pid, review_id=created["id"]
    )
    assert deleted == {"deleted": True, "review_id": created["id"]}
    detail3 = studio_service.get_run_detail(sf, project_id=pid, run_id=run["id"])
    assert detail3["cases"][0]["latest_review"] is None


def test_list_human_reviews_and_suite_few_shots_ledger(tmp_path):
    from uuid import UUID

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from platform_api.core.db.base import Base
    from platform_api.modules.evaluation import studio_schemas, studio_service

    db_file = tmp_path / "ledger.db"
    engine = create_engine(f"sqlite:///{db_file}")
    Base.metadata.create_all(engine)
    sf = sessionmaker(bind=engine, expire_on_commit=False)

    pid = str(uuid4())
    suite = studio_service.create_suite(
        sf,
        project_id=pid,
        actor_id="u1",
        body=studio_schemas.SuiteCreate(name="LedgerSuite", suite_type="curated"),
    )
    studio_service.upsert_case(
        sf,
        project_id=pid,
        suite_id=suite["id"],
        body=studio_schemas.CaseUpsert(
            case_key="c1",
            turns=[{"role": "user", "content": "q1"}],
            metrics=[{"name": "BusinessFacts", "threshold": 0.7}],
        ),
    )
    ver = studio_service.publish_suite_version(
        sf, project_id=pid, suite_id=suite["id"], actor_id="u1"
    )
    agent_id = str(uuid4())
    model_id = str(uuid4())
    run = studio_service.create_run_record(
        sf,
        owner_project_id=pid,
        actor_id="u1",
        body=studio_schemas.RunCreate(
            suite_id=UUID(suite["id"]),
            version_id=UUID(ver["id"]),
            target_project_id=pid,
            agent_id=UUID(agent_id),
            model_id=UUID(model_id),
        ),
        target_snapshot={
            "agent": {"id": agent_id, "graph_id": "dearflow_agent"},
            "spec": {"model_id": model_id},
        },
    )
    rc_id = studio_service.get_run_detail(sf, project_id=pid, run_id=run["id"])[
        "cases"
    ][0]["id"]
    studio_service.submit_human_review(
        sf,
        project_id=pid,
        run_case_id=rc_id,
        actor_id="u1",
        body=studio_schemas.HumanReviewCreate(human_verdict="pass", reason="纠偏通过"),
    )
    ledger = studio_service.list_human_reviews(sf, project_id=pid, override_only=True)
    assert ledger["summary"]["total"] == 1
    assert ledger["summary"]["override_count"] == 1
    assert ledger["items"][0]["case_key"] == "c1"

    studio_service.promote_few_shot_example(
        sf,
        project_id=pid,
        run_case_id=rc_id,
        body=studio_schemas.PromoteFewShotRequest(
            metric_name="BusinessFacts",
            tier="优秀 (0.9)",
            rationale="达标",
        ),
    )
    fs = studio_service.list_suite_few_shots(sf, project_id=pid, suite_id=suite["id"])
    assert fs["total_examples"] == 1
    assert fs["items"][0]["metric_name"] == "BusinessFacts"

    studio_service.update_case_few_shots(
        sf,
        project_id=pid,
        suite_id=suite["id"],
        case_key="c1",
        body=studio_schemas.FewShotExamplesUpdate(
            metric_name="BusinessFacts", examples=[]
        ),
    )
    fs2 = studio_service.list_suite_few_shots(sf, project_id=pid, suite_id=suite["id"])
    assert fs2["total_examples"] == 0


def test_diagnosis_group_summary_and_expert_cancel(tmp_path):
    import asyncio
    from types import SimpleNamespace
    from uuid import UUID

    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from platform_api.core.context.models import ActorContext
    from platform_api.core.db.base import Base
    from platform_api.modules.evaluation import (
        studio_router,
        studio_schemas,
        studio_service,
    )

    db_file = tmp_path / "group_diag.db"
    engine = create_engine(f"sqlite:///{db_file}")
    Base.metadata.create_all(engine)
    sf = sessionmaker(bind=engine, expire_on_commit=False)

    pid = str(uuid4())
    other_pid = str(uuid4())
    run_ids: list[str] = []
    for idx, metric in enumerate(("completion", "no_write"), start=1):
        suite = studio_service.create_suite(
            sf,
            project_id=pid,
            actor_id="u1",
            body=studio_schemas.SuiteCreate(
                name=f"GroupSuite-{idx}", suite_type="curated"
            ),
        )
        studio_service.upsert_case(
            sf,
            project_id=pid,
            suite_id=suite["id"],
            body=studio_schemas.CaseUpsert(
                case_key=f"case-{idx}",
                turns=[{"role": "user", "content": f"q{idx}"}],
                metrics=[{"name": metric, "threshold": 1.0}],
            ),
        )
        ver = studio_service.publish_suite_version(
            sf, project_id=pid, suite_id=suite["id"], actor_id="u1"
        )
        agent_id = str(uuid4())
        model_id = str(uuid4())
        run = studio_service.create_run_record(
            sf,
            owner_project_id=pid,
            actor_id="u1",
            body=studio_schemas.RunCreate(
                suite_id=UUID(suite["id"]),
                version_id=UUID(ver["id"]),
                target_project_id=pid,
                agent_id=UUID(agent_id),
                model_id=UUID(model_id),
            ),
            target_snapshot={
                "agent": {"id": agent_id, "graph_id": "dearflow_agent"},
                "spec": {"model_id": model_id},
            },
        )
        run_ids.append(run["id"])

    other_suite = studio_service.create_suite(
        sf,
        project_id=other_pid,
        actor_id="u2",
        body=studio_schemas.SuiteCreate(name="PrivateOther", suite_type="curated"),
    )
    studio_service.upsert_case(
        sf,
        project_id=other_pid,
        suite_id=other_suite["id"],
        body=studio_schemas.CaseUpsert(
            case_key="other-1",
            turns=[{"role": "user", "content": "x"}],
            metrics=["completion"],
        ),
    )
    other_ver = studio_service.publish_suite_version(
        sf, project_id=other_pid, suite_id=other_suite["id"], actor_id="u2"
    )
    other_run = studio_service.create_run_record(
        sf,
        owner_project_id=other_pid,
        actor_id="u2",
        body=studio_schemas.RunCreate(
            suite_id=UUID(other_suite["id"]),
            version_id=UUID(other_ver["id"]),
            target_project_id=other_pid,
            agent_id=UUID(str(uuid4())),
            model_id=UUID(str(uuid4())),
        ),
        target_snapshot={
            "agent": {"id": str(uuid4()), "graph_id": "dearflow_agent"},
            "spec": {"model_id": str(uuid4())},
        },
    )

    group = studio_service.get_diagnosis_group_summary(
        sf, project_id=pid, run_ids=[*run_ids, other_run["id"], run_ids[0]]
    )
    assert group["total_runs"] == 2
    assert group["total_cases"] == 2
    assert group["skipped_run_ids"] == [other_run["id"]]
    assert [r["suite_name"] for r in group["runs"]] == ["GroupSuite-1", "GroupSuite-2"]

    cancelled_calls: list[tuple[str, str]] = []

    class FakeGateway:
        async def list_thread_runs(self, *, actor, project_id, thread_id, params):
            if params.get("status") == "running":
                return [{"run_id": "run-live-1"}]
            return []

        async def cancel_thread_run(
            self, *, actor, project_id, thread_id, run_id, payload
        ):
            cancelled_calls.append((thread_id, run_id))
            return {"cancelled": True}

        async def delete_thread(self, *, actor, project_id, thread_id):
            cancelled_calls.append(("deleted", thread_id))
            return {"deleted": True}

    actor = ActorContext(
        user_id="u1",
        principal_type="user",
        platform_roles=("platform_admin",),
        project_roles={pid: ("project_admin",)},
    )
    req = SimpleNamespace(
        headers={"x-project-id": pid},
        query_params={},
        state=SimpleNamespace(
            platform_context=SimpleNamespace(project=SimpleNamespace(project_id=pid))
        ),
        app=SimpleNamespace(state=SimpleNamespace(db_session_factory=sf)),
    )
    res_auto = asyncio.run(
        studio_router.cancel_expert_turn(
            req,
            "th-1",
            studio_schemas.ExpertTurnCancelRequest(graph_id="eval_diagnosis"),
            actor=actor,
            gateway=FakeGateway(),
        )
    )
    assert res_auto == {
        "cancelled": True,
        "thread_id": "th-1",
        "run_ids": ["run-live-1"],
    }
    res_explicit = asyncio.run(
        studio_router.cancel_expert_turn(
            req,
            "th-2",
            studio_schemas.ExpertTurnCancelRequest(
                graph_id="eval_copilot", run_id="run-explicit-2"
            ),
            actor=actor,
            gateway=FakeGateway(),
        )
    )
    assert res_explicit == {
        "cancelled": True,
        "thread_id": "th-2",
        "run_ids": ["run-explicit-2"],
    }
    res_del = asyncio.run(
        studio_router.delete_expert_thread(
            req,
            "th-del-1",
            graph_id="eval_copilot",
            actor=actor,
            gateway=FakeGateway(),
        )
    )
    assert res_del == {"deleted": True, "thread_id": "th-del-1"}
    assert cancelled_calls == [
        ("th-1", "run-live-1"),
        ("th-2", "run-explicit-2"),
        ("deleted", "th-del-1"),
    ]


def test_control_run_rejects_resume_without_pending_cases_and_rescore() -> None:
    from platform_api.modules.evaluation.models import (
        EvalRun,
        EvalSuite,
        EvalSuiteVersion,
    )

    app, factory, project_id, target_project_id, agent_id, model_id, _ = _make_app()
    client = TestClient(app)
    headers = {"x-project-id": project_id}
    suite_id = str(uuid4())
    version_id = str(uuid4())
    run_id = str(uuid4())

    with factory() as session:
        session.add(
            EvalSuite(
                id=suite_id,
                owner_project_id=project_id,
                name="control-guard-suite",
                created_by="u1",
            )
        )
        session.add(
            EvalSuiteVersion(
                id=version_id,
                suite_id=suite_id,
                version_num=1,
                content_hash="hash-1",
                frozen_cases_json=[{"case_key": "CASE-1", "turns": [{"user": "hi"}]}],
                published_by="u1",
            )
        )
        session.add(
            EvalRun(
                id=run_id,
                suite_id=suite_id,
                version_id=version_id,
                owner_project_id=project_id,
                target_project_id=target_project_id,
                target_graph_id="reference_agent",
                target_agent_id=agent_id,
                target_model_id=model_id,
                status="failed",
                created_by="u1",
            )
        )
        session.add(
            EvalRunCase(
                id=str(uuid4()),
                run_id=run_id,
                case_key="CASE-1",
                status="failed",
            )
        )
        session.commit()

    res_resume = client.post(
        f"/api/evaluation/studio/runs/{run_id}/control",
        headers=headers,
        json={"action": "resume"},
    )
    assert res_resume.status_code == 400
    assert res_resume.json()["error"]["code"] == "eval_no_pending_cases"

    res_rescore = client.post(
        f"/api/evaluation/studio/runs/{run_id}/control",
        headers=headers,
        json={"action": "rescore"},
    )
    assert res_rescore.status_code == 400
    assert res_rescore.json()["error"]["code"] == "eval_rescore_not_supported"

    with factory() as session:
        run = session.get(EvalRun, run_id)
        assert run is not None
        assert run.status == "failed"


def test_compare_runs_includes_tool_diff_and_macro_metric_diffs():
    from platform_api.modules.evaluation.models import (
        EvalRun,
        EvalSuite,
        EvalSuiteVersion,
    )

    app, factory, project_id, target_project_id, agent_id, model_id, _ = _make_app()
    client = TestClient(app)
    headers = {"x-project-id": project_id}
    suite_id = str(uuid4())
    version_id = str(uuid4())
    base_run_id = str(uuid4())
    cand_run_id = str(uuid4())

    with factory() as session:
        session.add(
            EvalSuite(
                id=suite_id,
                owner_project_id=project_id,
                name="compare-diff-suite",
                created_by="u1",
            )
        )
        session.add(
            EvalSuiteVersion(
                id=version_id,
                suite_id=suite_id,
                version_num=1,
                content_hash="hash-cmp",
                frozen_cases_json=[
                    {"case_key": "C-01", "turns": [{"role": "user", "content": "q1"}]},
                    {"case_key": "C-02", "turns": [{"role": "user", "content": "q2"}]},
                ],
                published_by="u1",
            )
        )
        session.add(
            EvalRun(
                id=base_run_id,
                suite_id=suite_id,
                version_id=version_id,
                owner_project_id=project_id,
                target_project_id=target_project_id,
                target_graph_id="reference_agent",
                target_agent_id=agent_id,
                target_model_id=model_id,
                status="completed",
                summary_metrics_json={
                    "overall_score": 0.65,
                    "metrics_breakdown": {
                        "completion": {
                            "layer": "L1",
                            "avg_score": 0.5,
                            "pass_rate": 0.5,
                        },
                        "faithfulness": {
                            "layer": "L2",
                            "avg_score": 0.8,
                            "pass_rate": 1.0,
                        },
                    },
                },
                created_by="u1",
            )
        )
        session.add(
            EvalRun(
                id=cand_run_id,
                suite_id=suite_id,
                version_id=version_id,
                owner_project_id=project_id,
                target_project_id=target_project_id,
                target_graph_id="reference_agent",
                target_agent_id=agent_id,
                target_model_id=model_id,
                status="completed",
                summary_metrics_json={
                    "overall_score": 0.9,
                    "metrics_breakdown": {
                        "completion": {
                            "layer": "L1",
                            "avg_score": 1.0,
                            "pass_rate": 1.0,
                        },
                        "faithfulness": {
                            "layer": "L2",
                            "avg_score": 0.8,
                            "pass_rate": 1.0,
                        },
                    },
                },
                created_by="u1",
            )
        )
        session.add_all(
            [
                EvalRunCase(
                    id=str(uuid4()),
                    run_id=base_run_id,
                    case_key="C-01",
                    status="failed",
                    rule_passed=False,
                    overall_score=0.4,
                    results_json={
                        "final_answer": "base ans 1",
                        "tool_events": [
                            {
                                "name": "read_file",
                                "status": "executed",
                                "output": "huge payload",
                            },
                            {"name": "grep", "status": "error"},
                        ],
                    },
                ),
                EvalRunCase(
                    id=str(uuid4()),
                    run_id=cand_run_id,
                    case_key="C-01",
                    status="completed",
                    rule_passed=True,
                    overall_score=0.95,
                    results_json={
                        "final_answer": "cand ans 1",
                        "tool_events": [
                            {"name": "read_file", "status": "executed"},
                            {"name": "write_file", "status": "executed"},
                        ],
                    },
                ),
                EvalRunCase(
                    id=str(uuid4()),
                    run_id=base_run_id,
                    case_key="C-02",
                    status="completed",
                    rule_passed=True,
                    overall_score=0.85,
                    results_json={"final_answer": "same", "tool_events": []},
                ),
                EvalRunCase(
                    id=str(uuid4()),
                    run_id=cand_run_id,
                    case_key="C-02",
                    status="completed",
                    rule_passed=True,
                    overall_score=0.85,
                    results_json={"final_answer": "same", "tool_events": []},
                ),
            ]
        )
        session.commit()

    res = client.get(
        f"/api/evaluation/studio/runs/compare?baseline_id={base_run_id}&candidate_id={cand_run_id}",
        headers=headers,
    )
    assert res.status_code == 200
    body = res.json()
    assert body["baseline"]["target_model_name"] == "DeepSeek V4 Flash"
    assert body["macro_summary"]["win_tie_loss"] == {
        "total_cases": 2,
        "candidate_won": 1,
        "baseline_won": 0,
        "tie": 1,
        "regressed": 0,
        "improved": 1,
    }
    comp_diff = body["macro_summary"]["metric_diffs"]["completion"]
    assert comp_diff["delta"] == 0.5
    assert comp_diff["percentage_delta"] == 100.0

    imp_case = body["improved"][0]
    assert imp_case["case_key"] == "C-01"
    assert imp_case["tool_diff"]["shared_tools"] == ["read_file"]
    assert imp_case["tool_diff"]["baseline_unique_tools"] == ["grep"]
    assert imp_case["tool_diff"]["candidate_unique_tools"] == ["write_file"]
    assert imp_case["tool_diff"]["jaccard_similarity"] == 0.3333
    assert "output" not in imp_case["baseline"]["tool_events"][0]

    unchanged_case = body["unchanged"][0]
    assert unchanged_case["tool_diff"]["jaccard_similarity"] == 1.0


def test_retry_failed_clears_stale_case_metrics_and_gate_exit_code() -> None:
    from platform_api.modules.evaluation.models import (
        EvalRun,
        EvalSuite,
        EvalSuiteVersion,
    )

    app, factory, project_id, target_project_id, agent_id, model_id, _ = _make_app()
    client = TestClient(app)
    headers = {"x-project-id": project_id}
    suite_id = str(uuid4())
    version_id = str(uuid4())
    run_id = str(uuid4())
    passed_case_id = str(uuid4())
    failed_case_id = str(uuid4())

    with factory() as session:
        session.add(
            EvalSuite(
                id=suite_id,
                owner_project_id=project_id,
                name="retry-cleanup-suite",
                created_by="u1",
            )
        )
        session.add(
            EvalSuiteVersion(
                id=version_id,
                suite_id=suite_id,
                version_num=1,
                content_hash="hash-retry",
                frozen_cases_json=[
                    {"case_key": "C-PASS", "turns": [{"user": "ok"}]},
                    {"case_key": "C-FAIL", "turns": [{"user": "fail"}]},
                ],
                published_by="u1",
            )
        )
        session.add(
            EvalRun(
                id=run_id,
                suite_id=suite_id,
                version_id=version_id,
                owner_project_id=project_id,
                target_project_id=target_project_id,
                target_graph_id="reference_agent",
                target_agent_id=agent_id,
                target_model_id=model_id,
                status="failed",
                gate_exit_code=1,
                created_by="u1",
            )
        )
        session.add_all(
            [
                EvalRunCase(
                    id=passed_case_id,
                    run_id=run_id,
                    case_key="C-PASS",
                    status="completed",
                    thread_id="th-pass",
                    trace_ids_json=["tr-pass"],
                    rule_passed=True,
                    overall_score=1.0,
                    duration_ms=100,
                    ttft_ms=20,
                    token_usage_json={"total_tokens": 50},
                    cost_usd=0.01,
                    results_json={"final_answer": "good"},
                ),
                EvalRunCase(
                    id=failed_case_id,
                    run_id=run_id,
                    case_key="C-FAIL",
                    status="failed",
                    thread_id="th-fail-old",
                    trace_ids_json=["tr-fail-old"],
                    rule_passed=False,
                    overall_score=0.0,
                    duration_ms=250,
                    ttft_ms=80,
                    token_usage_json={"total_tokens": 90},
                    cost_usd=0.02,
                    error_category="assertion_failed",
                    results_json={"final_answer": "stale-bad"},
                ),
            ]
        )
        session.commit()

    res = client.post(
        f"/api/evaluation/studio/runs/{run_id}/control",
        headers=headers,
        json={"action": "retry_failed"},
    )
    assert res.status_code == 200
    assert res.json()["status"] == "queued"

    with factory() as session:
        run = session.get(EvalRun, run_id)
        assert run is not None
        assert run.gate_exit_code is None
        assert run.finished_at is None

        kept = session.get(EvalRunCase, passed_case_id)
        assert kept is not None
        assert kept.status == "completed"
        assert kept.overall_score == 1.0
        assert kept.results_json == {"final_answer": "good"}

        reset_case = session.get(EvalRunCase, failed_case_id)
        assert reset_case is not None
        assert reset_case.status == "pending"
        assert reset_case.error_category is None
        assert reset_case.thread_id is None
        assert reset_case.trace_ids_json == []
        assert reset_case.rule_passed is None
        assert reset_case.overall_score is None
        assert reset_case.duration_ms is None
        assert reset_case.ttft_ms is None
        assert reset_case.token_usage_json == {}
        assert reset_case.cost_usd is None
        assert reset_case.results_json == {}


def test_split_filter_isolates_dev_holdout_across_readiness_run_and_patrol(
    monkeypatch,
) -> None:
    from platform_api.modules.evaluation.models import EvalRunCase

    app, factory, project_id, target_project_id, agent_id, model_id, _ = _make_app()
    monkeypatch.setattr(
        targets,
        "configured_target",
        lambda gateway, actor, pid, spec: (
            {
                "id": str(spec.agent_id),
                "project_id": pid,
                "name": "Ref Agent",
                "graph_id": "reference_agent",
                "status": "active",
                "context": {},
            },
            {"model": {"model_id": str(spec.model_id)}},
        ),
    )
    client = TestClient(app)
    headers = {"x-project-id": project_id}

    suite_resp = client.post(
        "/api/evaluation/studio/suites",
        headers=headers,
        json={"name": "split-isolation-suite", "default_graph_id": "reference_agent"},
    )
    assert suite_resp.status_code == 201
    suite_id = suite_resp.json()["id"]

    cases_resp = client.post(
        f"/api/evaluation/studio/suites/{suite_id}/cases/import",
        headers=headers,
        json={
            "items": [
                {
                    "case_key": "DEV-01",
                    "split": "dev",
                    "turns": [{"role": "user", "content": "dev q1"}],
                    "metrics": ["completion"],
                },
                {
                    "case_key": "HOLD-01",
                    "split": "holdout",
                    "turns": [{"role": "user", "content": "holdout q1"}],
                    "metrics": ["completion"],
                },
            ]
        },
    )
    assert cases_resp.status_code == 200

    pub_resp = client.post(
        f"/api/evaluation/studio/suites/{suite_id}/publish",
        headers=headers,
        json={"note": "v1"},
    )
    assert pub_resp.status_code == 201
    version_id = pub_resp.json()["id"]

    readiness_dev = client.post(
        "/api/evaluation/studio/readiness",
        headers=headers,
        json={
            "suite_id": suite_id,
            "target_project_id": target_project_id,
            "agent_id": agent_id,
            "model_id": model_id,
            "split_filter": "dev",
        },
    )
    assert readiness_dev.status_code == 200

    run_holdout = client.post(
        "/api/evaluation/studio/runs",
        headers=headers,
        json={
            "suite_id": suite_id,
            "version_id": version_id,
            "target_project_id": target_project_id,
            "agent_id": agent_id,
            "model_id": model_id,
            "confirm_non_sandbox": True,
            "split_filter": "holdout",
        },
    )
    assert run_holdout.status_code == 201
    holdout_run_id = run_holdout.json()["id"]
    assert run_holdout.json()["split_filter"] == "holdout"

    with factory() as session:
        rc_keys = [
            r.case_key
            for r in session.query(EvalRunCase)
            .filter(EvalRunCase.run_id == holdout_run_id)
            .all()
        ]
        assert rc_keys == ["HOLD-01"]

    patrol_resp = client.post(
        "/api/evaluation/studio/patrols",
        headers=headers,
        json={
            "name": "holdout-nightly",
            "suite_id": suite_id,
            "version_policy": "latest_published",
            "target_project_id": target_project_id,
            "target_agent_id": agent_id,
            "target_model_id": model_id,
            "confirm_non_sandbox": True,
            "split_filter": "holdout",
            "cron_expr": "0 3 * * *",
            "timezone": "Asia/Shanghai",
            "enabled": True,
        },
    )
    assert patrol_resp.status_code == 201
    patrol = patrol_resp.json()
    assert patrol["split_filter"] == "holdout"
    assert "split_filter" not in patrol["gate_config"]

    trig_resp = client.post(
        f"/api/evaluation/studio/patrols/{patrol['id']}/trigger",
        headers=headers,
    )
    assert trig_resp.status_code == 201
    trig_run = trig_resp.json()["run"]
    assert trig_run["split_filter"] == "holdout"
    with factory() as session:
        trig_keys = [
            r.case_key
            for r in session.query(EvalRunCase)
            .filter(EvalRunCase.run_id == trig_run["id"])
            .all()
        ]
        assert trig_keys == ["HOLD-01"]


def test_human_reviews_cohens_kappa_and_blind_sampling() -> None:
    from platform_api.modules.evaluation.models import (
        EvalRun,
        EvalSuite,
        EvalSuiteVersion,
    )

    app, factory, project_id, target_project_id, agent_id, model_id, _ = _make_app()
    client = TestClient(app)
    headers = {"x-project-id": project_id}
    suite_id = str(uuid4())
    version_id = str(uuid4())
    run_id = str(uuid4())
    case_ids = [str(uuid4()) for _ in range(6)]

    with factory() as session:
        session.add(
            EvalSuite(
                id=suite_id,
                owner_project_id=project_id,
                name="kappa-blind-suite",
                created_by="u1",
            )
        )
        session.add(
            EvalSuiteVersion(
                id=version_id,
                suite_id=suite_id,
                version_num=1,
                content_hash="hash-kappa",
                frozen_cases_json=[
                    {
                        "case_key": f"K-{i}",
                        "turns": [{"role": "user", "content": f"q{i}"}],
                    }
                    for i in range(6)
                ],
                published_by="u1",
            )
        )
        session.add(
            EvalRun(
                id=run_id,
                suite_id=suite_id,
                version_id=version_id,
                owner_project_id=project_id,
                target_project_id=target_project_id,
                target_graph_id="reference_agent",
                target_agent_id=agent_id,
                target_model_id=model_id,
                status="completed",
                created_by="u1",
            )
        )
        for idx, cid in enumerate(case_ids):
            is_pass = idx < 3
            session.add(
                EvalRunCase(
                    id=cid,
                    run_id=run_id,
                    case_key=f"K-{idx}",
                    status="completed" if is_pass else "failed",
                    rule_passed=is_pass,
                    overall_score=0.9 if is_pass else 0.2,
                    results_json={
                        "final_answer": f"ans-{idx}",
                        "metrics": [
                            {
                                "name": "GEval",
                                "score": 0.9 if is_pass else 0.2,
                                "reason": "secret",
                            }
                        ],
                    },
                )
            )
        session.commit()

    # 1. 盲评抽样：不泄露 AI 裁判分数/理由，且按比例分层抽出
    sample_resp = client.get(
        f"/api/evaluation/studio/runs/{run_id}/review-sample?ratio=0.35&blind=true",
        headers=headers,
    )
    assert sample_resp.status_code == 200
    s_body = sample_resp.json()
    assert s_body["eligible_count"] == 6
    assert s_body["sample_count"] == 3
    for item in s_body["items"]:
        assert "overall_score" not in item
        assert "metrics" not in item
        assert "judge_verdict" not in item
        assert item["final_answer"].startswith("ans-")

    # 2. 提交 5 条人工复核（3 条同判 PASS，1 条同判 FAIL，1 条人工推翻 FAIL -> PASS）
    verdicts = ["pass", "pass", "pass", "pass", "fail"]
    for idx in range(5):
        rev_resp = client.post(
            f"/api/evaluation/studio/run-cases/{case_ids[idx]}/review",
            headers=headers,
            json={"human_verdict": verdicts[idx], "reason": f"review-{idx}"},
        )
        assert rev_resp.status_code == 201

    ledger_resp = client.get(
        f"/api/evaluation/studio/reviews?run_id={run_id}",
        headers=headers,
    )
    assert ledger_resp.status_code == 200
    summary = ledger_resp.json()["summary"]
    assert summary["compared_count"] == 5
    assert summary["alignment_rate"] == 0.8
    assert summary["cohens_kappa"] == 0.5455
    assert summary["kappa_status"] == "warning"

    # 3. 再次盲评抽样应仅剩未复核的第 6 题
    sample_after = client.get(
        f"/api/evaluation/studio/runs/{run_id}/review-sample?ratio=0.35&blind=true",
        headers=headers,
    )
    assert sample_after.status_code == 200
    assert sample_after.json()["reviewed_count"] == 5
    assert sample_after.json()["remaining_count"] == 1
    assert [it["case_key"] for it in sample_after.json()["items"]] == ["K-5"]


def test_bad_case_candidates_filters_converted_and_eval_threads() -> None:
    from platform_api.modules.evaluation.models import (
        EvalCase,
        EvalRun,
        EvalSuite,
        EvalSuiteVersion,
    )

    app, factory, project_id, target_project_id, agent_id, model_id, _ = _make_app()
    client = TestClient(app)
    headers = {"x-project-id": project_id}

    t_err_new = str(uuid4())
    t_int_new = str(uuid4())
    t_converted = str(uuid4())
    t_eval_run = str(uuid4())
    t_expert = str(uuid4())

    suite_id = str(uuid4())
    version_id = str(uuid4())
    run_id = str(uuid4())
    with factory() as session:
        session.add(
            EvalSuite(
                id=suite_id,
                owner_project_id=project_id,
                name="bad-case-existing-suite",
                created_by="u1",
            )
        )
        session.add(
            EvalSuiteVersion(
                id=version_id,
                suite_id=suite_id,
                version_num=1,
                content_hash="hash-bad-case",
                frozen_cases_json=[],
                published_by="u1",
            )
        )
        session.add(
            EvalCase(
                id=str(uuid4()),
                suite_id=suite_id,
                case_key="CONV-01",
                turns_json=[{"role": "user", "content": "q"}],
                metadata_json={"source_thread_id": t_converted},
            )
        )
        session.add(
            EvalRun(
                id=run_id,
                suite_id=suite_id,
                version_id=version_id,
                owner_project_id=project_id,
                target_project_id=target_project_id,
                target_graph_id="dearflow_agent",
                target_agent_id=agent_id,
                target_model_id=model_id,
                status="completed",
                created_by="u1",
            )
        )
        session.add(
            EvalRunCase(
                id=str(uuid4()),
                run_id=run_id,
                case_key="EVAL-THREAD-01",
                thread_id=t_eval_run,
                status="error",
            )
        )
        session.commit()

    def _search_threads(*, actor, project_id: str, payload: dict[str, object]):
        status = payload.get("status")
        if status == "error":
            return [
                {
                    "thread_id": t_err_new,
                    "status": "error",
                    "created_at": "2026-12-04T10:00:00+00:00",
                    "metadata": {
                        "title": "线上异常会话A",
                        "graph_id": "dearflow_agent",
                    },
                },
                {
                    "thread_id": t_converted,
                    "status": "error",
                    "created_at": "2026-12-04T09:00:00+00:00",
                    "metadata": {
                        "title": "已回流异常会话B",
                        "graph_id": "dearflow_agent",
                    },
                },
                {
                    "thread_id": t_eval_run,
                    "status": "error",
                    "created_at": "2026-12-04T11:00:00+00:00",
                    "metadata": {
                        "title": "评测靶场失败线程",
                        "graph_id": "dearflow_agent",
                    },
                },
                {
                    "thread_id": t_expert,
                    "status": "error",
                    "created_at": "2026-12-04T12:00:00+00:00",
                    "metadata": {
                        "title": "诊断专家内部会话",
                        "graph_id": "eval_diagnosis",
                        "eval_expert": True,
                    },
                },
            ]
        if status == "interrupted":
            return [
                {
                    "thread_id": t_int_new,
                    "status": "interrupted",
                    "created_at": "2026-12-04T09:30:00+00:00",
                    "metadata": {
                        "title": "待人工介入会话C",
                        "graph_id": "dearflow_agent",
                    },
                }
            ]
        return []

    app.dependency_overrides[studio_router.get_runtime_gateway_service] = lambda: NS(
        search_threads=AsyncMock(side_effect=_search_threads)
    )

    resp = client.get(
        "/api/evaluation/studio/bad-case-candidates?days=7", headers=headers
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total_candidates"] == 2
    assert [it["thread_id"] for it in body["items"]] == [t_err_new, t_int_new]
    assert body["items"][0]["signal_type"] == "thread_error"
    assert body["items"][1]["signal_type"] == "interrupted_pending"
    assert all(it["recommended_suite_type"] == "challenge" for it in body["items"])

    resp_inc = client.get(
        "/api/evaluation/studio/bad-case-candidates?days=7&include_converted=true",
        headers=headers,
    )
    assert resp_inc.status_code == 200
    inc_items = {it["thread_id"]: it for it in resp_inc.json()["items"]}
    assert set(inc_items.keys()) == {t_err_new, t_int_new, t_converted}
    assert inc_items[t_converted]["already_converted"] is True
    assert t_eval_run not in inc_items
    assert t_expert not in inc_items


def test_expert_thread_state_returns_active_run_and_error_and_join_stream() -> None:
    from types import SimpleNamespace as NS
    from unittest.mock import AsyncMock

    from platform_api.modules.evaluation import studio_router

    app, _factory, project_id, _tp, _aid, _mid, _ = _make_app()
    client = TestClient(app)
    headers = {"x-project-id": project_id}

    async def _fake_stream():
        yield b'event: messages\ndata: [{"id":"m1","content":"ok"}]\n\n'

    mock_gateway = NS(
        get_thread_state=AsyncMock(
            side_effect=[
                {"status": "busy", "values": {"messages": []}, "interrupts": []},
                {"status": "error", "values": {"messages": []}, "interrupts": []},
            ]
        ),
        list_thread_runs=AsyncMock(
            side_effect=[
                [{"run_id": "run-live-1", "status": "running"}],
                [
                    {
                        "run_id": "run-err-1",
                        "status": "error",
                        "safe_error_summary": "Upstream gateway returned 5xx error",
                    }
                ],
            ]
        ),
        join_thread_run_stream=AsyncMock(return_value=_fake_stream()),
    )
    app.dependency_overrides[studio_router.get_runtime_gateway_service] = (
        lambda: mock_gateway
    )

    resp_busy = client.get(
        "/api/evaluation/studio/experts/threads/th-1/state", headers=headers
    )
    assert resp_busy.status_code == 200
    assert resp_busy.json()["active_run_id"] == "run-live-1"
    assert resp_busy.json()["last_error"] is None

    resp_err = client.get(
        "/api/evaluation/studio/experts/threads/th-1/state", headers=headers
    )
    assert resp_err.status_code == 200
    assert resp_err.json()["active_run_id"] is None
    assert "Upstream gateway returned 5xx error" in resp_err.json()["last_error"]

    resp_stream = client.get(
        "/api/evaluation/studio/experts/threads/th-1/runs/run-live-1/stream",
        headers=headers,
    )
    assert resp_stream.status_code == 200
    assert "event: messages" in resp_stream.text


def test_expert_trial_targets_endpoint_returns_projects_agents_models_and_suites() -> (
    None
):
    from platform_api.modules.evaluation.models import EvalSandboxProject

    app, factory, project_id, tp, agent_id, model_id, _ = _make_app()
    client = TestClient(app)
    suite_resp = client.post(
        "/api/evaluation/studio/suites",
        json={"name": "TrialTargetSuite", "suite_type": "curated"},
        headers={"x-project-id": project_id},
    )
    assert suite_resp.status_code == 201, suite_resp.text
    suite_id = suite_resp.json()["id"]
    with factory() as session:
        session.add(EvalSandboxProject(project_id=tp, is_sandbox=True, updated_by="u1"))
        session.commit()

    resp = client.get(
        f"/api/evaluation/studio/experts/trial-targets?suite_id={suite_id}",
        headers={"x-project-id": project_id},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert any(p["project_id"] == tp for p in body["projects"])
    assert any(m["id"] == model_id for m in body["models"])
    assert any(s["id"] == suite_id for s in body["suites"])
    assert body["defaults"]["target_project_id"] == tp
    assert body["defaults"]["agent_id"] == agent_id
    assert body["defaults"]["model_id"] == model_id

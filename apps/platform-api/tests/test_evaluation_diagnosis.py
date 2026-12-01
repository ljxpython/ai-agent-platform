"""Tests for eval_diagnosis TraceLogCleaner and internal HMAC diagnosis endpoints."""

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
from platform_api.modules.evaluation import studio_router
from platform_api.modules.evaluation.diagnosis_cleaner import (
    build_case_diagnosis_packet,
    clean_runtime_logs,
    cluster_run_failures,
    redact_text,
)
from platform_api.modules.evaluation.models import (
    EvalRun,
    EvalRunCase,
    EvalRunLog,
    EvalSuite,
    EvalSuiteVersion,
)
from platform_api.modules.runtime_catalog.infra.sqlalchemy.models import (
    RuntimeCatalogModelRecord,
)
from platform_api.modules.runtime_gateway.presentation.http import (
    get_runtime_gateway_service,
)


def _sign(secret: str, purpose: str, payload: dict) -> tuple[bytes, dict[str, str]]:
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    stamp = str(int(time.time()))
    sig = hmac.new(
        secret.encode(),
        b"\n".join([purpose.encode(), stamp.encode(), raw]),
        hashlib.sha256,
    ).hexdigest()
    return raw, {
        "content-type": "application/json",
        "x-eval-time": stamp,
        "x-eval-signature": sig,
    }


def _make_diagnosis_app():
    import_core_models()
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    project_id = str(uuid4())
    other_project_id = str(uuid4())
    user_uuid = uuid4()
    agent_id = uuid4()
    model_id = uuid4()
    suite_id = str(uuid4())
    version_id = str(uuid4())
    base_run_id = str(uuid4())
    cand_run_id = str(uuid4())
    thread_id = str(uuid4())
    runtime_run_id = str(uuid4())

    with factory() as session:
        session.add(
            AgentRecord(
                id=agent_id,
                project_id=uuid4(),
                name="DearFlow",
                graph_id="dearflow_agent",
                status="active",
                context={},
                created_by=user_uuid,
                updated_by=user_uuid,
            )
        )
        session.add(
            RuntimeCatalogModelRecord(
                id=model_id,
                display_name="DeepSeek V4",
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
            EvalSuite(
                id=suite_id,
                name="Diagnosis Suite",
                suite_type="regression",
                owner_project_id=project_id,
                default_graph_id="dearflow_agent",
                created_by=str(user_uuid),
            )
        )
        session.add(
            EvalSuiteVersion(
                id=version_id,
                suite_id=suite_id,
                version_num=1,
                content_hash="abc123",
                frozen_cases_json=[
                    {
                        "case_key": "CASE-1",
                        "split": "dev",
                        "turns": [{"role": "user", "content": "读取订单并计算"}],
                        "expectations": {
                            "tool_constraints": {"required": ["read_file"]}
                        },
                        "metrics": [
                            {"name": "completion"},
                            {"name": "tool_constraints"},
                        ],
                    },
                    {
                        "case_key": "CASE-2",
                        "split": "dev",
                        "turns": [{"role": "user", "content": "回答常规问题"}],
                        "metrics": [{"name": "completion"}],
                    },
                ],
                published_by=str(user_uuid),
            )
        )
        session.add(
            EvalRun(
                id=base_run_id,
                suite_id=suite_id,
                version_id=version_id,
                owner_project_id=project_id,
                target_project_id=project_id,
                target_graph_id="dearflow_agent",
                target_agent_id=str(agent_id),
                target_model_id=str(model_id),
                target_snapshot_json={},
                status="completed",
                summary_metrics_json={
                    "overall_score": 0.95,
                    "tsr_pass_at_1": 1.0,
                    "ttft_ms": {"p95": 420},
                },
                created_by=str(user_uuid),
            )
        )
        session.add(
            EvalRun(
                id=cand_run_id,
                suite_id=suite_id,
                version_id=version_id,
                owner_project_id=project_id,
                target_project_id=project_id,
                target_graph_id="dearflow_agent",
                target_agent_id=str(agent_id),
                target_model_id=str(model_id),
                target_snapshot_json={},
                status="failed",
                summary_metrics_json={
                    "overall_score": 0.5,
                    "tsr_pass_at_1": 0.5,
                    "ttft_ms": {"p95": 1100},
                    "loop_rate": 0.5,
                },
                created_by=str(user_uuid),
            )
        )
        session.add(
            EvalRunCase(
                id=str(uuid4()),
                run_id=base_run_id,
                case_key="CASE-1",
                attempt_idx=1,
                status="completed",
                rule_passed=True,
                overall_score=0.95,
                ttft_ms=400,
                duration_ms=1200,
                error_category="none",
                results_json={
                    "metrics": [{"name": "completion", "passed": True, "score": 1.0}]
                },
            )
        )
        session.add(
            EvalRunCase(
                id=str(uuid4()),
                run_id=cand_run_id,
                case_key="CASE-1",
                attempt_idx=1,
                status="failed",
                thread_id=thread_id,
                trace_ids_json=[runtime_run_id],
                rule_passed=False,
                overall_score=0.2,
                ttft_ms=1100,
                duration_ms=5400,
                token_usage_json={"total_tokens": 3500},
                cost_usd=0.012,
                error_category="fail",
                results_json={
                    "loop_signals": 3,
                    "metrics": [
                        {"name": "tool_constraints", "passed": False, "score": 0.0}
                    ],
                    "tool_events": [
                        {
                            "name": "read_file",
                            "args": {"path": "/workspace/a.csv"},
                            "status": "error",
                            "output_preview": "Bearer sk-secret1234567890abcd",
                        },
                        {
                            "name": "read_file",
                            "args": {"path": "/workspace/a.csv"},
                            "status": "error",
                        },
                    ],
                },
            )
        )
        session.add(
            EvalRunCase(
                id=str(uuid4()),
                run_id=cand_run_id,
                case_key="CASE-2",
                attempt_idx=1,
                status="completed",
                rule_passed=True,
                overall_score=0.9,
                ttft_ms=300,
                duration_ms=800,
                error_category="none",
                results_json={
                    "metrics": [{"name": "completion", "passed": True, "score": 1.0}]
                },
            )
        )
        session.add(
            EvalRunLog(
                id=str(uuid4()),
                run_id=cand_run_id,
                seq=1,
                level="INFO",
                case_key="CASE-1",
                message="心跳检查正常",
            )
        )
        session.add(
            EvalRunLog(
                id=str(uuid4()),
                run_id=cand_run_id,
                seq=2,
                level="ERROR",
                case_key="CASE-1",
                message="read_file failed with api_key=sk-1234567890abcdef and path /Users/alice/secret.txt",
            )
        )
        session.commit()

    app = FastAPI()
    register_exception_handlers(app)
    app.state.db_session_factory = factory
    app.state.settings = NS(
        evaluation_project_id="",
        runtime_delegation_secret="diag-secret-999",
        model_config_master_key="",
        loki_url="",
        assistant_log_files=None,
    )
    actor = ActorContext(
        user_id=str(user_uuid),
        project_roles={project_id: ("project_admin",)},
    )
    app.dependency_overrides[get_actor_context] = lambda: actor
    fake_gateway = NS(
        get_thread_run_trace_spans=AsyncMock(
            return_value={
                "availability": "available",
                "source": "mlflow",
                "traces": [
                    {
                        "found": True,
                        "trace_id": "tr-mlflow-1",
                        "total_duration_ms": 5200.0,
                        "slowest_spans": [
                            {
                                "span_id": "sp-llm",
                                "name": "ChatOpenAI",
                                "duration_ms": 4100.0,
                            }
                        ],
                        "loop_patterns": [
                            {"tool": "read_file", "consecutive_count": 2}
                        ],
                    }
                ],
            }
        ),
        get_thread_run_diagnostics=AsyncMock(
            return_value={
                "availability": "available",
                "model_errors": [],
                "loop_detections": [],
            }
        ),
    )
    app.dependency_overrides[get_runtime_gateway_service] = lambda: fake_gateway
    app.include_router(studio_router.router)
    return (
        TestClient(app),
        {
            "project_id": project_id,
            "other_project_id": other_project_id,
            "base_run_id": base_run_id,
            "cand_run_id": cand_run_id,
            "secret": "diag-secret-999",
        },
        studio_router,
    )


def test_cleaner_redaction_and_log_denoising():
    red, cnt = redact_text(
        "Authorization: Bearer tok_abcdef123456 email foo@example.com phone 13800138000 /Users/bob/proj/a.py"
    )
    assert cnt >= 4
    assert "tok_abcdef123456" not in red
    assert "foo@example.com" not in red
    assert "13800138000" not in red
    assert "/Users/bob/" not in red

    cleaned = clean_runtime_logs(
        [
            {"seq": 1, "level": "INFO", "message": "normal heartbeat"},
            {"seq": 2, "level": "ERROR", "message": "sk-1234567890abcdef failed"},
            {"seq": 3, "level": "ERROR", "message": "sk-1234567890abcdef failed"},
        ],
        [
            {
                "level": "info",
                "summary": "GET /loki/api/v1/query",
                "timestamp": "2026-11-28T00:00:00Z",
            }
        ],
        level="WARN_ERROR",
    )
    assert cleaned["cleaning_stats"]["raw_count"] == 4
    assert cleaned["cleaning_stats"]["kept_count"] == 1
    assert cleaned["entries"][0]["repeat_count"] == 2
    assert "event" not in cleaned["entries"][0]
    assert "sk-1234567890abcdef" not in cleaned["entries"][0]["message"]


def test_cluster_run_failures_unit():
    long_reason = "输出缺失关键字段：预期包含 refund_id 但实际仅返回空列表。" * 10
    cluster = cluster_run_failures(
        {"id": "r1", "status": "failed"},
        [
            {
                "case_key": "C1",
                "attempt_idx": 1,
                "status": "failed",
                "error_category": "fail",
                "ttft_ms": 900,
                "duration_ms": 2000,
                "token_usage": {"total_tokens": 1000},
                "results": {
                    "loop_signals": 3,
                    "metrics": [
                        {
                            "name": "tool_constraints",
                            "passed": False,
                            "score": 0.0,
                            "reason": f"{long_reason} token=sk-secret1234567890abcd",
                        }
                    ],
                    "tool_events": [
                        {
                            "name": "execute",
                            "status": "error",
                            "output_preview": "exit code 1 at /Users/alice/work.py",
                        }
                    ],
                },
            }
        ],
    )
    assert cluster["failed_metrics_cluster"][0]["metric"] == "tool_constraints"
    assert cluster["failing_or_blocked_tools"][0]["tool_status"] == "execute[error]"
    assert cluster["loop_detected_cases"] == ["C1"]
    brief = cluster["failing_cases"][0]
    assert brief["failed_metric_reasons"][0]["metric"] == "tool_constraints"
    assert "sk-secret1234567890abcd" not in json.dumps(brief, ensure_ascii=False)
    assert "已截断" in brief["failed_metric_reasons"][0]["reason"]
    assert "/Users/alice/" not in brief["error_summary"]
    assert "execute[error]" in brief["error_summary"]


def test_cluster_run_failures_respects_inline_budget():
    cases = [
        {
            "case_key": f"C-{idx:02d}",
            "attempt_idx": 1,
            "status": "failed",
            "error_category": "fail",
            "results": {
                "metrics": [
                    {
                        "name": f"m{m_idx}",
                        "passed": False,
                        "score": 0.0,
                        "reason": f"失败原因详情编号{idx}-{m_idx} " + ("内容" * 70),
                    }
                    for m_idx in range(3)
                ],
                "error_message": f"runtime error on case {idx} " + ("x" * 120),
            },
        }
        for idx in range(38)
    ]
    cluster = cluster_run_failures({"id": "r-big", "status": "failed"}, cases)
    serialized = json.dumps(cluster, ensure_ascii=False)
    assert len(serialized) < 14000
    assert len(cluster["failing_cases"]) == 38
    assert cluster["failing_cases"][0]["failed_metric_reasons"]
    assert cluster["failing_cases"][-1].get("reasons_omitted_for_budget") is True


def test_internal_diagnosis_endpoints_and_project_isolation(monkeypatch):
    client, ids, s_router = _make_diagnosis_app()
    sec = ids["secret"]

    # Bypass actor DB lookup in unit test while keeping owner_project_id isolation intact.
    monkeypatch.setattr(
        s_router,
        "load_user_actor",
        lambda **_kw: ActorContext(
            user_id="u1", project_roles={ids["project_id"]: ("project_admin",)}
        ),
    )
    monkeypatch.setattr(
        s_router,
        "build_runtime_gateway_service",
        lambda req, _actor, _pid: req.app.dependency_overrides[
            get_runtime_gateway_service
        ](),
    )

    # 1. Cluster
    body, hdrs = _sign(
        sec,
        "diagnosis-cluster",
        {"project_id": ids["project_id"], "run_id": ids["cand_run_id"]},
    )
    r_cluster = client.post(
        "/api/evaluation/internal/diagnosis-cluster", content=body, headers=hdrs
    )
    assert r_cluster.status_code == 200
    c_data = r_cluster.json()
    assert c_data["status_distribution"]["failed"] == 1
    assert c_data["failed_metrics_cluster"][0]["metric"] == "tool_constraints"

    # 2. Trace (MLflow + fallback redaction)
    body, hdrs = _sign(
        sec,
        "diagnosis-trace",
        {
            "project_id": ids["project_id"],
            "run_id": ids["cand_run_id"],
            "case_key": "CASE-1",
            "focus": "waterfall",
        },
    )
    r_trace = client.post(
        "/api/evaluation/internal/diagnosis-trace", content=body, headers=hdrs
    )
    assert r_trace.status_code == 200
    t_payload = json.loads(r_trace.json()["content"])
    assert t_payload["mlflow_availability"] == "available"
    assert t_payload["mlflow_traces"][0]["trace_id"] == "tr-mlflow-1"
    assert "sk-secret1234567890abcd" not in r_trace.json()["content"]

    # 3. Logs (noise dropped + secret redacted)
    body, hdrs = _sign(
        sec,
        "diagnosis-logs",
        {
            "project_id": ids["project_id"],
            "run_id": ids["cand_run_id"],
            "case_key": "CASE-1",
            "level": "WARN_ERROR",
        },
    )
    r_logs = client.post(
        "/api/evaluation/internal/diagnosis-logs", content=body, headers=hdrs
    )
    assert r_logs.status_code == 200
    l_payload = json.loads(r_logs.json()["content"])
    assert l_payload["cleaning_stats"]["kept_count"] == 1
    assert "/Users/alice/" not in r_logs.json()["content"]
    assert "sk-1234567890abcdef" not in r_logs.json()["content"]

    # 4. Compare + History + Case Context
    body, hdrs = _sign(
        sec,
        "diagnosis-compare",
        {
            "project_id": ids["project_id"],
            "baseline_run_id": ids["base_run_id"],
            "candidate_run_id": ids["cand_run_id"],
        },
    )
    r_cmp = client.post(
        "/api/evaluation/internal/diagnosis-compare", content=body, headers=hdrs
    )
    assert r_cmp.status_code == 200
    assert r_cmp.json()["counts"]["regressed"] == 1

    body, hdrs = _sign(
        sec,
        "diagnosis-history",
        {"project_id": ids["project_id"], "run_id_or_suite_id": ids["cand_run_id"]},
    )
    r_hist = client.post(
        "/api/evaluation/internal/diagnosis-history", content=body, headers=hdrs
    )
    assert r_hist.status_code == 200
    assert len(r_hist.json()["items"]) == 2

    body, hdrs = _sign(
        sec,
        "diagnosis-case-context",
        {
            "project_id": ids["project_id"],
            "run_id": ids["cand_run_id"],
            "case_key": "CASE-1",
        },
    )
    r_ctx = client.post(
        "/api/evaluation/internal/diagnosis-case-context", content=body, headers=hdrs
    )
    assert r_ctx.status_code == 200
    assert "read_file" in r_ctx.json()["target_graph_tools"]
    assert r_ctx.json()["cases"][0]["case_key"] == "CASE-1"

    # 5. Cross-project isolation & bad HMAC rejection
    body, hdrs = _sign(
        sec,
        "diagnosis-cluster",
        {"project_id": ids["other_project_id"], "run_id": ids["cand_run_id"]},
    )
    r_cross = client.post(
        "/api/evaluation/internal/diagnosis-cluster", content=body, headers=hdrs
    )
    assert r_cross.status_code == 404

    r_bad_sig = client.post(
        "/api/evaluation/internal/diagnosis-cluster",
        content=body,
        headers={**hdrs, "x-eval-signature": "bad-sig"},
    )
    assert r_bad_sig.status_code == 403


def test_diagnosis_internal_routes_bypass_bearer_auth_with_hmac():
    from platform_api.config import Settings
    from platform_api.entrypoints.http.middleware import (
        register_auth_context_middleware,
        register_request_context_middleware,
    )

    secret = "diag-sec-test-0123456789-abcdef012345"
    settings = Settings(
        auth_required=True,
        database_enabled=False,
        redis_enabled=False,
        runtime_delegation_secret=secret,
    )
    app = FastAPI()
    register_exception_handlers(app)
    app.state.settings = settings
    register_auth_context_middleware(app, settings)
    register_request_context_middleware(app)
    app.include_router(studio_router.router)

    @app.post("/api/evaluation/internal/{ep_name}")
    async def _dummy():
        return {"ok": True}

    tc = TestClient(app, raise_server_exceptions=False)
    assert "diagnosis-logs" or True
    for ep in (
        "diagnosis-evidence",
        "diagnosis-cluster",
        "diagnosis-trace",
        "diagnosis-logs",
        "diagnosis-case-packet",
        "diagnosis-compare",
        "diagnosis-history",
        "diagnosis-case-context",
    ):
        raw, hdrs = _sign(secret, ep, {"project_id": "p1", "run_id": "r1"})
        resp = tc.post(f"/api/evaluation/internal/{ep}", content=raw, headers=hdrs)
        # Must NOT fail with 401 Missing authentication credential!
        assert resp.status_code != 401, f"{ep} unexpectedly hit 401 auth middleware"


def test_clean_runtime_logs_strips_internal_polling_200_ok_even_in_all_level():
    cleaned = clean_runtime_logs(
        [],
        [
            {
                "level": "info",
                "summary": "GET /threads/th-1/runs/r-1 200 OK",
                "timestamp": "2026-12-01T00:00:01Z",
            },
            {
                "level": "info",
                "summary": '[httpx] HTTP Request: GET http://127.0.0.1:8123/internal/threads/th-1 "HTTP/1.1 200 OK"',
                "timestamp": "2026-12-01T00:00:02Z",
            },
            {
                "level": "info",
                "summary": "Upstream LLM returned HTTP 503 Service Unavailable during completion",
                "timestamp": "2026-12-01T00:00:03Z",
            },
        ],
        level="ALL",
    )
    assert cleaned["cleaning_stats"]["kept_count"] == 1
    assert cleaned["cleaning_stats"]["dropped_noise_count"] == 2
    assert "503 Service Unavailable" in cleaned["entries"][0]["message"]


def test_build_case_diagnosis_packet_preserves_rubric_errors_and_caps_24k():
    long_tool_out = (
        ("A" * 1000)
        + "\nFATAL: HTTP 429 Too Many Requests from gateway\n"
        + ("B" * 1200)
    )
    many_turns = [
        {
            "role": "user" if i % 2 == 0 else "assistant",
            "content": f"Turn {i} " + ("内容" * 350),
        }
        for i in range(45)
    ]
    packet = build_case_diagnosis_packet(
        case_spec={
            "case_key": "df-resil-03",
            "turns": [{"role": "user", "content": "查询客户订单 #16465851 的退款进度"}],
            "expectations": {"expected_answer": "必须核实退款状态并附上凭证"},
        },
        case_record={
            "case_key": "df-resil-03",
            "attempt_idx": 1,
            "status": "failed",
            "error_category": "infra_error",
            "overall_score": 0.0,
            "ttft_ms": 880,
            "duration_ms": 9200,
            "token_usage": {"total_tokens": 4100},
            "results": {
                "metrics": [
                    {
                        "name": "TaskCompletion",
                        "passed": False,
                        "score": 0.0,
                        "reason": "完整裁判理由：" + ("未能查询真实订单。" * 30),
                    }
                ],
                "transcript": many_turns,
                "tool_events": [
                    {
                        "name": "query_orders",
                        "status": "error",
                        "output_preview": long_tool_out,
                    }
                ],
            },
        },
        target_graph_id="dearflow_agent",
        target_graph_tools=["query_orders", "read_file"],
        eval_logs=[
            {"seq": 1, "level": "INFO", "message": "GET /threads/t-1/runs/r-1 200 OK"},
            {
                "seq": 2,
                "level": "ERROR",
                "message": "HTTP 429 rate limit with api_key=sk-abc1234567890xyz",
            },
        ],
        runtime_diagnostics=[
            {
                "model_errors": [
                    {
                        "status_code": 429,
                        "message": "Too Many Requests",
                        "observation_id": "obs-secret",
                    }
                ]
            }
        ],
        max_packet_chars=24000,
    )
    serialized = json.dumps(packet, ensure_ascii=False)
    assert len(serialized) <= 24000
    assert packet["packet_meta"]["truncated"] is True
    assert packet["eval_rubric"]["metrics"][0]["reason"].startswith("完整裁判理由：")
    assert (
        "429 Too Many Requests"
        in packet["agent_execution_transcript"]["tool_events"][0]["output_or_error"]
    )
    assert packet["infra_and_error_signals"]["has_infra_anomaly"] is True
    assert len(packet["infra_and_error_signals"]["high_risk_logs"]) == 1
    assert "sk-abc1234567890xyz" not in serialized
    assert "observation_id" not in json.dumps(
        packet["infra_and_error_signals"]["model_errors"]
    )


def test_internal_diagnosis_case_packet_route_and_cluster_estimate(monkeypatch):
    client, ids, s_router = _make_diagnosis_app()
    sec = ids["secret"]
    monkeypatch.setattr(
        s_router,
        "load_user_actor",
        lambda **_kw: ActorContext(
            user_id="u1", project_roles={ids["project_id"]: ("project_admin",)}
        ),
    )
    monkeypatch.setattr(
        s_router,
        "build_runtime_gateway_service",
        lambda req, _actor, _pid: req.app.dependency_overrides[
            get_runtime_gateway_service
        ](),
    )

    body, hdrs = _sign(
        sec,
        "diagnosis-cluster",
        {"project_id": ids["project_id"], "run_id": ids["cand_run_id"]},
    )
    c_resp = client.post(
        "/api/evaluation/internal/diagnosis-cluster", content=body, headers=hdrs
    )
    assert c_resp.status_code == 200
    assert c_resp.json()["failing_cases"][0]["estimated_packet_chars"] >= 1200

    body, hdrs = _sign(
        sec,
        "diagnosis-case-packet",
        {
            "project_id": ids["project_id"],
            "run_id": ids["cand_run_id"],
            "case_key": "CASE-1",
        },
    )
    pkt_resp = client.post(
        "/api/evaluation/internal/diagnosis-case-packet", content=body, headers=hdrs
    )
    assert pkt_resp.status_code == 200
    pkt = pkt_resp.json()
    assert pkt["eval_rubric"]["case_key"] == "CASE-1"
    assert "read_file" in pkt["eval_rubric"]["target_graph_tools"]
    assert pkt["infra_and_error_signals"]["has_infra_anomaly"] is True
    assert "sk-1234567890abcdef" not in json.dumps(pkt, ensure_ascii=False)
    assert "waterfall" not in pkt["compact_metrics_summary"]

    # Cross-project isolation returns 404
    body, hdrs = _sign(
        sec,
        "diagnosis-case-packet",
        {
            "project_id": ids["other_project_id"],
            "run_id": ids["cand_run_id"],
            "case_key": "CASE-1",
        },
    )
    cross = client.post(
        "/api/evaluation/internal/diagnosis-case-packet", content=body, headers=hdrs
    )
    assert cross.status_code == 404

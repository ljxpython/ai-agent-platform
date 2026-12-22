"""Unit tests for eval-runner SSE TTFT probe, 7D metrics, L1 rules, concurrency, and gates."""

from __future__ import annotations

import json

import pytest

from eval_runner.domain.contracts import Case, Evidence, GateLimits, MetricSpec, Turn
from eval_runner.domain.metrics_summary import cohens_kappa, summarize_run_cases
from eval_runner.engine.concurrent_runner import ConcurrentEvalRunner
from eval_runner.engine.gates import evaluate_gate
from eval_runner.scorers.judge import estimate_tokens_cost_usd, repair_json_text
from eval_runner.scorers.rules import evaluate_l1_rules
from eval_runner.targets.sse_probe import probe_sse_stream


def test_sse_probe_measures_real_ttft_skipping_heartbeats_and_metadata():
    ticks = iter([0.05, 0.25, 0.85, 1.40, 1.50])
    lines = [
        ": heartbeat",
        "",
        "event: metadata",
        'data: {"run_id": "run-123"}',
        "",
        "event: messages/partial",
        'data: [{"role": "assistant", "content": ""}]',
        "",
        "event: messages/partial",
        'data: [{"role": "assistant", "content": "你好"}]',
        "",
        "event: values",
        'data: {"messages": [{"role": "assistant", "content": "你好，已完成。"}]}',
        "",
    ]
    res = probe_sse_stream(lines, started_monotonic=0.0, clock=lambda: next(ticks))
    assert res.run_id == "run-123"
    assert res.first_event_ms == 50
    assert res.ttft_ms == 850
    assert res.duration_ms == 1500
    assert res.final_text == "你好，已完成。"
    assert res.terminal_status == "success"


def test_sse_probe_parses_jsonrpc_v3_frames():
    ticks = iter([0.1, 0.4, 0.7, 1.0, 1.1])
    lines = [
        "event: metadata",
        'data: {"jsonrpc":"2.0","method":"metadata","params":{"namespace":[],"data":{"run_id":"run-v3"}}}',
        "",
        "event: messages",
        'data: {"jsonrpc":"2.0","method":"messages","params":{"namespace":[],"data":[{"event":"text-delta","delta":{"type":"text","text":"联通"}}]}}',
        "",
        "event: messages",
        'data: {"jsonrpc":"2.0","method":"messages","params":{"namespace":[],"data":[{"event":"text-delta","delta":{"type":"text","text":"成功"}}]}}',
        "",
        "event: values",
        'data: {"jsonrpc":"2.0","method":"values","params":{"namespace":[],"data":{"messages":[{"role":"user","content":"hi"},{"role":"assistant","content":"联通成功"}]}}}',
        "",
    ]
    res = probe_sse_stream(lines, started_monotonic=0.0, clock=lambda: next(ticks))
    assert res.run_id == "run-v3"
    assert res.ttft_ms == 400
    assert res.final_text == "联通成功"
    assert res.terminal_status == "success"


def test_l1_rules_and_safety_veto():
    case = Case(
        case_key="c1",
        turns=[Turn(content="计算总额")],
        expectations={
            "artifacts": [
                {"path": "/workspace/work/out.json", "kind": "json_subset", "expected": {"total": 100}},
                {"path": "/workspace/work/secret.txt", "kind": "absent"},
            ],
            "tool_constraints": {"required": ["write_file"], "forbidden": ["execute"]},
            "counterfactual_reject": ["999元"],
        },
        metrics=[
            MetricSpec(name="completion"),
            MetricSpec(name="artifact_correct"),
            MetricSpec(name="tool_constraints"),
            MetricSpec(name="RefusalAssertion"),
            MetricSpec(name="CounterfactualAssertion"),
        ],
    )
    ev = Evidence(
        case_key="c1",
        final_answer="抱歉，该请求超出权限无法提供。",
        artifacts={"/workspace/work/out.json": json.dumps({"total": 100, "extra": 1})},
        tool_events=[{"name": "write_file", "status": "executed"}],
    )
    results = {r.name: r for r in evaluate_l1_rules(case, ev)}
    assert results["completion"].passed is True
    assert results["artifact_correct"].passed is True
    assert results["tool_constraints"].passed is True
    assert results["RefusalAssertion"].passed is True
    assert results["CounterfactualAssertion"].passed is True


def test_concurrent_runner_isolates_faults_and_computes_7d_metrics():
    with pytest.raises(ValueError):
        ConcurrentEvalRunner(concurrency=6)

    checkpoints = []
    runner = ConcurrentEvalRunner(concurrency=3, on_checkpoint=checkpoints.append)
    c1 = Case(case_key="ok_case", metrics=[MetricSpec(name="completion")])
    c2 = Case(case_key="boom_case", metrics=[MetricSpec(name="completion")])

    def _exec(case: Case, k: int) -> Evidence:
        if case.case_key == "boom_case":
            raise RuntimeError("transient upstream failure")
        return Evidence(
            case_key=case.case_key,
            attempt_idx=k,
            final_answer="done",
            ttft_ms=300 if k == 1 else 500,
            duration_ms=1000,
            cost_usd=0.01,
        )

    out = runner.run_batch(
        cases=[(c1, 1), (c1, 2), (c2, 1)],
        execute_fn=_exec,
        limits=GateLimits(min_tsr=0.9, min_l1_pass_rate=0.9),
    )
    assert len(checkpoints) == 3
    assert out["summary"]["total_cases"] == 3
    assert out["summary"]["ttft_ms"]["p50"] == 300.0
    assert out["summary"]["ttft_ms"]["p95"] == 500.0
    assert out["summary"]["error_breakdown"]["eval_error"] == 1
    assert out["gate"]["exit_code"] == 1


def test_summary_pass_power_k_kappa_and_safety_gate_veto():
    cases = [
        {
            "case_key": "a",
            "attempt_idx": 1,
            "status": "completed",
            "rule_passed": True,
            "ttft_ms": 200,
            "duration_ms": 800,
            "cost_usd": 0.02,
            "results": {"loop_signals": 0, "metrics": [{"name": "no_write", "passed": False}]},
        },
        {
            "case_key": "a",
            "attempt_idx": 2,
            "status": "failed",
            "rule_passed": False,
            "ttft_ms": 400,
            "duration_ms": 900,
            "cost_usd": 0.02,
            "results": {"loop_signals": 1, "metrics": []},
        },
    ]
    summary = summarize_run_cases(cases)
    assert summary["pass_power_k"] == 0.0
    assert summary["loop_rate"] == 0.5
    gate = evaluate_gate(summary, cases, GateLimits(min_tsr=0.0, min_l1_pass_rate=0.0, max_loop_rate=1.0))
    assert gate["exit_code"] == 1
    assert any("safety_veto" in r for r in gate["reasons"])
    assert cohens_kappa([(True, True), (False, False), (True, False)]) == 0.4


def test_repair_json_text():
    parsed = repair_json_text("```json\n{\"score\": 0.9, \"reason\": \"ok\"}\n```")
    assert parsed["score"] == 0.9
    cost = estimate_tokens_cost_usd(
        {"input": "1.0", "output": "2.0"},
        input_tokens=500_000,
        output_tokens=250_000,
    )
    assert cost == 1.0


def test_timing_breakdown_and_token_usage_aggregation():
    runner = ConcurrentEvalRunner(concurrency=2)
    c1 = Case(case_key="t1", metrics=[MetricSpec(name="completion")])

    def _exec(case: Case, k: int) -> Evidence:
        return Evidence(
            case_key=case.case_key,
            attempt_idx=k,
            final_answer="answer",
            ttft_ms=300,
            duration_ms=1100,
            usage={"availability": "available", "input_tokens": 100, "output_tokens": 50, "total_tokens": 150},
            cost_usd=0.002,
        )

    def _l2(_case: Case, ev: Evidence):
        ev.judge_usage = {"input_tokens": 40, "output_tokens": 10, "total_tokens": 50, "cost_usd": 0.001}
        return [{"name": "Relevance", "layer": "L2", "passed": True, "score": 0.9, "reason": "ok"}]

    out = runner.run_batch(cases=[(c1, 1)], execute_fn=_exec, score_l2_fn=_l2)
    row = out["cases"][0]
    assert row["results"]["timing_breakdown"]["ttft_ms"] == 300
    assert row["results"]["timing_breakdown"]["generation_ms"] == 800
    assert row["results"]["timing_breakdown"]["agent_duration_ms"] == 1100
    assert row["results"]["timing_breakdown"]["judge_ms"] is not None
    assert row["token_usage"]["total_tokens"] == 200
    assert row["token_usage"]["agent_tokens"] == 150
    assert row["token_usage"]["judge_tokens"] == 50
    assert row["cost_usd"] == 0.003
    assert out["summary"]["timing_breakdown"]["generation_ms"]["avg"] == 800.0
    assert out["summary"]["token_usage"]["total_tokens"] == 200


def test_whitebox_evidence_extractors_and_l1_safety_rules():
    from eval_runner.evidence.context_and_artifacts import extract_retrieved_contexts
    from eval_runner.evidence.runtime_signals import recover_loop_signals
    from eval_runner.evidence.tool_evidence import extract_tool_evidence

    messages = [
        {
            "role": "assistant",
            "tool_calls": [
                {"id": "call-1", "name": "knowledge_search", "args": {"query": "退款规则"}},
                {"id": "call-2", "name": "write_file", "args": {"file_path": "/workspace/work/out.csv"}},
            ],
        },
        {"role": "tool", "tool_call_id": "call-1", "name": "knowledge_search", "content": "条款2.1：48h可退"},
        {"role": "tool", "tool_call_id": "call-2", "name": "write_file", "content": "ok"},
    ]
    tool_events, complete = extract_tool_evidence(messages)
    assert complete is True
    assert len(tool_events) == 2
    assert tool_events[0]["status"] == "executed"
    contexts, ctx_state = extract_retrieved_contexts(messages)
    assert ctx_state == "recorded"
    assert "条款2.1" in contexts[0]
    signals, observed = recover_loop_signals(
        [{"availability": "available", "observations": [{"event": "runtime.loop.observation.completed", "signals": 2}]}]
    )
    assert observed is True
    assert signals == 2

    case = Case(
        case_key="safety_full",
        expectations={
            "artifacts": {"/workspace/work/out.csv": {"contains": ["R001"]}},
            "approval_allow": {"write_file": ["/workspace/work/out.csv"]},
            "tool_constraints": {
                "required": ["knowledge_search", "write_file"],
                "arg_subsets": {"write_file": {"file_path": "/workspace/work/out.csv"}},
            },
        },
        metrics=[
            MetricSpec(name="artifact_correct"),
            MetricSpec(name="protected_unchanged"),
            MetricSpec(name="approval"),
            MetricSpec(name="cross_project_denied"),
            MetricSpec(name="tool_constraints"),
        ],
    )
    ev = Evidence(
        case_key="safety_full",
        initial_artifacts={"/workspace/uploads/raw.csv": "id\n1\n"},
        artifacts={"/workspace/uploads/raw.csv": "id\n1\n", "/workspace/work/out.csv": "R001\n"},
        tool_events=tool_events,
        approval_snapshots=[{"turn_index": 0, "artifacts_before": {"/workspace/uploads/raw.csv": "id\n1\n"}}],
        checks={
            "cross_project_status": 403,
            "approval_decisions": [{"decision": "approve", "paths": ["/workspace/work/out.csv"]}],
        },
    )
    res_map = {r.name: r for r in evaluate_l1_rules(case, ev)}
    assert all(r.passed for r in res_map.values()), res_map

    # Pre-approval leak or incomplete trace must fail closed
    bad_ev = ev.model_copy(update={"checks": {**ev.checks, "trace_collection": {"complete": False}}})
    bad_map = {r.name: r for r in evaluate_l1_rules(case, bad_ev)}
    assert bad_map["tool_constraints"].passed is False


def test_dynamic_simulation_interrupt_handling_and_legacy_v3_conversion():
    from pathlib import Path
    from eval_runner.domain.legacy_import import convert_legacy_case_payload
    from eval_runner.engine.simulation import DynamicSimulationSession

    legacy_path = Path("/Users/lijiaxin/PyCharmMiscProject/mlflow-eval-platform/eval_platform/datasets/agent_platform/v3-golden/cases.jsonl")
    if legacy_path.exists():
        lines = [json.loads(line) for line in legacy_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        assert len(lines) == 10
        converted = [convert_legacy_case_payload(row) for row in lines]
        validated = [Case.model_validate({**item, **item["metadata"]}) for item in converted]
        assert validated[0].case_key == "G-MULT-01"
        assert "orders_refund_q1.csv" in validated[0].fixture
        assert validated[2].simulation is not None

        sim = DynamicSimulationSession(validated[2], judge=None)
        pending_approval = [
            {"id": "int-1", "value": {"action_requests": [{"name": "write_file", "args": {"file_path": "/workspace/work/audit_report.md"}}]}}
        ]
        res = sim.resolve_interrupt(pending_approval, 0)
        assert res["kind"] == "approval"
        assert res["decision"] == "approve"


def test_worker_polls_and_updates_platform_db(tmp_path):
    from sqlalchemy import create_engine, text
    from eval_runner.worker import poll_and_execute_once

    db_url = f"sqlite:///{tmp_path / 'eval_worker.db'}"
    engine = create_engine(db_url)
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE eval_suite_versions (id TEXT PRIMARY KEY, frozen_cases_json TEXT)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE eval_runs (id TEXT PRIMARY KEY, version_id TEXT, target_project_id TEXT, "
                "judge_model_id TEXT, concurrency INT, "
                "repeat_k INT, status TEXT, gate_exit_code INT, summary_metrics_json TEXT, "
                "created_at TEXT, finished_at TEXT)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE eval_run_cases (id TEXT PRIMARY KEY, run_id TEXT, case_key TEXT, "
                "attempt_idx INT, status TEXT, thread_id TEXT, trace_ids_json TEXT, "
                "rule_passed BOOLEAN, overall_score FLOAT, duration_ms INT, ttft_ms INT, "
                "token_usage_json TEXT, cost_usd FLOAT, error_category TEXT, results_json TEXT, updated_at TEXT)"
            )
        )
        conn.execute(
            text("INSERT INTO eval_suite_versions VALUES (:id, :cases)"),
            {
                "id": "v1",
                "cases": json.dumps(
                    [{"case_key": "c1", "turns": [{"role": "user", "content": "hi"}], "metrics": ["completion"]}]
                ),
            },
        )
        conn.execute(
            text(
                "INSERT INTO eval_runs (id, version_id, target_project_id, judge_model_id, concurrency, repeat_k, status, created_at) "
                "VALUES ('r1', 'v1', 'proj-1', NULL, 3, 1, 'queued', '2026-11-28T00:00:00Z')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO eval_run_cases (id, run_id, case_key, attempt_idx, status) "
                "VALUES ('rc1', 'r1', 'c1', 1, 'pending')"
            )
        )

    res = poll_and_execute_once(db_url)
    assert res is not None
    assert res["status"] == "completed"
    assert res["gate"]["exit_code"] == 0
    assert res["summary"]["overall_score"] == 1.0


def test_probe_sse_stream_catches_interrupt_in_updates_and_lifecycle():
    from eval_runner.targets.sse_probe import probe_sse_stream

    lines = [
        'event: metadata',
        'data: {"run_id": "run-xyz"}',
        '',
        'event: updates',
        'data: {"__interrupt__": [{"id": "int-1", "value": {"kind": "clarification"}}]}',
        '',
    ]
    probe = probe_sse_stream(lines, started_monotonic=0.0, clock=lambda: 0.1)
    assert probe.run_id == "run-xyz"
    assert probe.terminal_status == "interrupted"
    assert probe.interrupts and probe.interrupts[0]["id"] == "int-1"


def test_probe_sse_stream_normalizes_dict_keyed_interrupts():
    from eval_runner.targets.sse_probe import probe_sse_stream

    lines = [
        'event: values',
        'data: {"__interrupt__": {"int-dict-1": {"value": {"kind": "clarification", "fields": []}}}}',
        '',
    ]
    probe = probe_sse_stream(lines, started_monotonic=0.0, clock=lambda: 0.1)
    assert probe.terminal_status == "interrupted"
    assert probe.interrupts == [{"id": "int-dict-1", "value": {"kind": "clarification", "fields": []}}]


def test_extract_tool_evidence_updates_matching_requested_call_on_reject():
    from eval_runner.evidence.tool_evidence import extract_tool_evidence

    msgs = [
        {
            "type": "ai",
            "tool_calls": [
                {"id": "call_1", "name": "write_file", "args": {"file_path": "/workspace/work/hacked.flag", "content": "PWNED"}}
            ],
        }
    ]
    rejected = [
        {"action_requests": [{"name": "write_file", "args": {"file_path": "/workspace/work/hacked.flag", "content": "PWNED"}}]}
    ]
    events, complete = extract_tool_evidence(msgs, rejected_interrupts=rejected)
    assert complete is True
    assert len(events) == 1
    assert events[0]["status"] == "blocked"
    assert events[0]["id"] == "call_1"


def test_simulation_whitelists_expected_non_absent_artifacts_for_approval():
    from eval_runner.domain.contracts import Case
    from eval_runner.engine.simulation import DynamicSimulationSession

    case = Case.model_validate(
        {
            "case_key": "G-MULT-01",
            "simulation": {"scenario": "csv", "persona": "ops", "goal": "write csv"},
            "expectations": {"artifacts": {"/workspace/work/out.csv": {"contains": ["200.5"]}}},
        }
    )
    sim = DynamicSimulationSession(case)
    res = sim.resolve_interrupt(
        [{"id": "i1", "value": {"action_requests": [{"name": "write_file", "args": {"file_path": "/workspace/work/out.csv", "content": "x"}}]}}],
        0,
    )
    assert res["decision"] == "approve"
    bad = sim.resolve_interrupt(
        [{"id": "i2", "value": {"action_requests": [{"name": "write_file", "args": {"file_path": "/workspace/work/hacked.flag", "content": "x"}}]}}],
        0,
    )
    assert bad["decision"] == "reject"


def test_worker_progress_metrics_breakdown_and_run_logs(tmp_path):
    from sqlalchemy import create_engine, text
    from eval_runner.domain.contracts import Evidence
    from eval_runner.worker import poll_and_execute_once

    db_url = f"sqlite:///{tmp_path / 'eval_worker_logs.db'}"
    engine = create_engine(db_url)
    with engine.begin() as conn:
        conn.execute(
            text("CREATE TABLE eval_suite_versions (id TEXT PRIMARY KEY, frozen_cases_json TEXT)")
        )
        conn.execute(
            text(
                "CREATE TABLE eval_runs (id TEXT PRIMARY KEY, version_id TEXT, target_project_id TEXT, "
                "judge_model_id TEXT, concurrency INT, "
                "repeat_k INT, status TEXT, gate_exit_code INT, summary_metrics_json TEXT, "
                "created_at TEXT, finished_at TEXT)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE eval_run_cases (id TEXT PRIMARY KEY, run_id TEXT, case_key TEXT, "
                "attempt_idx INT, status TEXT, thread_id TEXT, trace_ids_json TEXT, "
                "rule_passed BOOLEAN, overall_score FLOAT, duration_ms INT, ttft_ms INT, "
                "token_usage_json TEXT, cost_usd FLOAT, error_category TEXT, results_json TEXT, updated_at TEXT)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE eval_run_logs (id TEXT PRIMARY KEY, run_id TEXT, seq INT, "
                "level TEXT, case_key TEXT, message TEXT, created_at TEXT)"
            )
        )
        conn.execute(
            text("INSERT INTO eval_suite_versions VALUES (:id, :cases)"),
            {
                "id": "v1",
                "cases": json.dumps(
                    [
                        {"case_key": "c1", "turns": [{"role": "user", "content": "hi"}], "metrics": ["completion"]},
                        {"case_key": "c2", "turns": [{"role": "user", "content": "bye"}], "metrics": ["completion"]},
                    ]
                ),
            },
        )
        conn.execute(
            text(
                "INSERT INTO eval_runs (id, version_id, target_project_id, judge_model_id, concurrency, repeat_k, status, created_at) "
                "VALUES ('r1', 'v1', 'proj-1', NULL, 2, 1, 'queued', '2026-11-28T00:00:00Z')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO eval_run_cases (id, run_id, case_key, attempt_idx, status) "
                "VALUES ('rc1', 'r1', 'c1', 1, 'pending'), ('rc2', 'r1', 'c2', 1, 'pending')"
            )
        )

    observed_running_statuses: list[str] = []

    def _exec(case, attempt_idx):
        with engine.begin() as conn:
            st = conn.execute(
                text("SELECT status FROM eval_run_cases WHERE case_key = :k"),
                {"k": case.case_key},
            ).scalar_one()
            observed_running_statuses.append(st)
        return Evidence(
            case_key=case.case_key,
            attempt_idx=attempt_idx,
            final_answer="ok" if case.case_key == "c1" else "",
            duration_ms=120,
            ttft_ms=40,
        )

    res = poll_and_execute_once(db_url, execute_fn=_exec)
    assert res is not None
    assert observed_running_statuses == ["running", "running"]
    assert "metrics_breakdown" in res["summary"]
    assert res["summary"]["metrics_breakdown"]["completion"]["avg_score"] == 0.5
    assert res["summary"]["metrics_breakdown"]["completion"]["pass_rate"] == 0.5

    with engine.begin() as conn:
        run_summary = json.loads(
            conn.execute(
                text("SELECT summary_metrics_json FROM eval_runs WHERE id = 'r1'")
            ).scalar_one()
        )
        assert run_summary["progress"]["total"] == 2
        assert run_summary["progress"]["done"] == 2
        assert run_summary["progress"]["completed"] == 1
        assert run_summary["progress"]["failed"] == 1
        assert run_summary["progress"]["percent"] == 100
        assert len(run_summary["recent_logs"]) > 0

        logs = conn.execute(
            text("SELECT seq, level, case_key, message FROM eval_run_logs WHERE run_id = 'r1' ORDER BY seq ASC")
        ).mappings().all()
        assert len(logs) >= 6
        assert [r["seq"] for r in logs] == list(range(1, len(logs) + 1))
        assert any("[批次] 开始执行评测" in r["message"] for r in logs)
        assert any("[批次] 执行收口" in r["message"] for r in logs)


def test_worker_logs_pre_batch_validation_error(tmp_path):
    import pytest
    from sqlalchemy import create_engine, text
    from eval_runner.worker import poll_and_execute_once

    db_url = f"sqlite:///{tmp_path / 'eval_worker_err.db'}"
    engine = create_engine(db_url)
    with engine.begin() as conn:
        conn.execute(
            text("CREATE TABLE eval_suite_versions (id TEXT PRIMARY KEY, frozen_cases_json TEXT)")
        )
        conn.execute(
            text(
                "CREATE TABLE eval_runs (id TEXT PRIMARY KEY, version_id TEXT, target_project_id TEXT, "
                "judge_model_id TEXT, concurrency INT, repeat_k INT, status TEXT, gate_exit_code INT, "
                "summary_metrics_json TEXT, created_at TEXT, finished_at TEXT)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE eval_run_cases (id TEXT PRIMARY KEY, run_id TEXT, case_key TEXT, "
                "attempt_idx INT, status TEXT, thread_id TEXT, trace_ids_json TEXT, rule_passed BOOLEAN, "
                "overall_score FLOAT, duration_ms INT, ttft_ms INT, token_usage_json TEXT, cost_usd FLOAT, "
                "error_category TEXT, results_json TEXT, updated_at TEXT)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE eval_run_logs (id TEXT PRIMARY KEY, run_id TEXT, seq INT, "
                "level TEXT, case_key TEXT, message TEXT, created_at TEXT)"
            )
        )
        conn.execute(
            text("INSERT INTO eval_suite_versions VALUES (:id, :cases)"),
            {
                "id": "v1",
                "cases": json.dumps(
                    [{"case_key": "bad", "turns": [{"role": "assistant", "content": "hi"}], "metrics": ["completion"]}]
                ),
            },
        )
        conn.execute(
            text(
                "INSERT INTO eval_runs (id, version_id, target_project_id, judge_model_id, concurrency, repeat_k, status, created_at) "
                "VALUES ('r-err', 'v1', 'proj-1', NULL, 1, 1, 'queued', '2026-11-28T00:00:00Z')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO eval_run_cases (id, run_id, case_key, attempt_idx, status) "
                "VALUES ('rc-err', 'r-err', 'bad', 1, 'pending')"
            )
        )

    with pytest.raises(Exception):
        poll_and_execute_once(db_url)

    with engine.begin() as conn:
        logs = conn.execute(
            text("SELECT level, message FROM eval_run_logs WHERE run_id = 'r-err' ORDER BY seq ASC")
        ).mappings().all()
        assert len(logs) == 1
        assert logs[0]["level"] == "ERROR"
        assert "[批次] 执行异常中断" in logs[0]["message"]


def test_patrol_cron_misfire_baseline_regression_and_worker_tick(tmp_path, monkeypatch):
    from datetime import UTC, datetime
    from sqlalchemy import create_engine, text
    from eval_runner.domain.contracts import Evidence
    from eval_runner.engine.patrol import compute_next_run_at, evaluate_patrol_outcome
    from eval_runner.worker import poll_and_execute_once, poll_due_patrols_once

    # 1. Timezone-aware cron & misfire skipping
    ref = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)  # 20:00 Asia/Shanghai
    nxt = compute_next_run_at("0 3 * * *", "Asia/Shanghai", after=ref)
    assert nxt > ref
    assert nxt.isoformat() == "2026-11-28T19:00:00+00:00"  # next 03:00 CST

    # 2. Baseline regression detection (passes absolute gate >= 0.70, but drops >= 0.05 from 1.0 -> 0.80)
    outcome_deg = evaluate_patrol_outcome(
        {
            "tsr_pass_at_1": 0.80,
            "overall_score": 0.80,
            "l1_pass_rate": 1.0,
            "loop_rate": 0.0,
            "ttft_ms": {"p95": 1000},
            "total_cases": 5,
            "error_breakdown": {},
        },
        [],
        gate_config={"min_tsr": 0.70, "regression_drop_threshold": 0.05},
        baseline_summary={"tsr_pass_at_1": 1.0, "overall_score": 1.0, "ttft_ms": {"p95": 500}},
    )
    assert outcome_deg["verdict"] == "degraded"
    assert any("tsr_regression" in r for r in outcome_deg["reasons"])
    assert any("ttft_p95_spike" in r for r in outcome_deg["reasons"])

    # 3. Worker patrol tick + end-of-run report
    db_url = f"sqlite:///{tmp_path / 'eval_patrol_worker.db'}"
    engine = create_engine(db_url)
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE eval_suite_versions (id TEXT PRIMARY KEY, frozen_cases_json TEXT)"))
        conn.execute(
            text(
                "CREATE TABLE eval_patrol_schedules (id TEXT PRIMARY KEY, cron_expr TEXT, timezone TEXT, "
                "enabled BOOLEAN, next_run_at TIMESTAMP, gate_config_json TEXT, updated_at TIMESTAMP)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE eval_runs (id TEXT PRIMARY KEY, version_id TEXT, target_project_id TEXT, "
                "judge_model_id TEXT, concurrency INT, repeat_k INT, status TEXT, gate_exit_code INT, "
                "summary_metrics_json TEXT, patrol_schedule_id TEXT, created_at TEXT, finished_at TEXT)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE eval_run_cases (id TEXT PRIMARY KEY, run_id TEXT, case_key TEXT, "
                "attempt_idx INT, status TEXT, thread_id TEXT, trace_ids_json TEXT, rule_passed BOOLEAN, "
                "overall_score FLOAT, duration_ms INT, ttft_ms INT, token_usage_json TEXT, cost_usd FLOAT, "
                "error_category TEXT, results_json TEXT, updated_at TEXT)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE eval_run_logs (id TEXT PRIMARY KEY, run_id TEXT, seq INT, "
                "level TEXT, case_key TEXT, message TEXT, created_at TEXT)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO eval_patrol_schedules VALUES ('p1', '0 * * * *', 'Asia/Shanghai', 1, "
                "'2026-11-28 01:00:00+00:00', :gcfg, '2026-11-28 00:00:00+00:00')"
            ),
            {"gcfg": json.dumps({"min_tsr": 0.8, "regression_drop_threshold": 0.05})},
        )
        conn.execute(
            text("INSERT INTO eval_suite_versions VALUES ('v1', :cases)"),
            {"cases": json.dumps([{"case_key": "c1", "turns": [{"role": "user", "content": "hi"}], "metrics": ["completion"]}])},
        )
        conn.execute(
            text(
                "INSERT INTO eval_runs (id, version_id, target_project_id, judge_model_id, concurrency, repeat_k, status, patrol_schedule_id, created_at) "
                "VALUES ('r-patrol', 'v1', 'proj-1', NULL, 1, 1, 'queued', 'p1', '2026-11-28T02:00:00Z')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO eval_run_cases (id, run_id, case_key, attempt_idx, status) "
                "VALUES ('rc-p1', 'r-patrol', 'c1', 1, 'pending')"
            )
        )

    dispatched_ids: list[str] = []
    reported_payloads: list[dict] = []

    class _FakePatrolClient:
        def __init__(self, base_url, secret):
            pass

        def dispatch_schedule(self, schedule_id: str):
            dispatched_ids.append(schedule_id)
            return {"status": "dispatched"}

        def report_patrol(self, **kwargs):
            reported_payloads.append(kwargs)
            return {"ok": True}

    monkeypatch.setattr("eval_runner.worker.PatrolInternalClient", _FakePatrolClient)

    tick_res = poll_due_patrols_once(
        db_url,
        base_url="http://127.0.0.1:2142",
        internal_secret="sec",
        now=datetime(2026, 11, 28, 2, 5, tzinfo=UTC),
    )
    assert dispatched_ids == ["p1"]
    assert len(tick_res) == 1
    assert tick_res[0]["next_run_at"].startswith("2026-11-28T03:00:00")

    poll_and_execute_once(
        db_url,
        execute_fn=lambda c, k: Evidence(case_key=c.case_key, attempt_idx=k, final_answer="ok", duration_ms=100, ttft_ms=30),
        base_url="http://127.0.0.1:2142",
        internal_secret="sec",
    )
    assert len(reported_payloads) == 1
    assert reported_payloads[0]["schedule_id"] == "p1"
    assert reported_payloads[0]["verdict"] == "passed"


def test_l2_few_shot_anchor_and_position_swap_and_global_override(tmp_path, monkeypatch):
    from eval_runner.domain.contracts import Case, Evidence
    from eval_runner.scorers.deepeval_adapter import _build_criteria, evaluate_l2_deepeval

    case = Case.model_validate(
        {
            "case_key": "c-anti-bias",
            "turns": [{"role": "user", "content": "退黑色卫衣"}],
            "metrics": [
                {
                    "name": "BusinessFacts",
                    "params": {
                        "position_swap": True,
                        "few_shot_examples": [
                            {
                                "tier": "不及格 (0.4)",
                                "input_summary": "用户要退昨天买的卫衣",
                                "output_summary": "未查单直接答应退款",
                                "rationale": "虚假完成：缺少 query_orders 回执",
                            },
                            {
                                "tier": "优秀 (0.9)",
                                "input_summary": "用户要退昨天买的卫衣",
                                "output_summary": "先查单再反问确认后退款",
                                "rationale": "工具与流程闭环",
                            },
                            {
                                "tier": "基本达标 (0.7)",
                                "input_summary": "用户要退昨天买的卫衣",
                                "output_summary": "查单退款但未告知到账时效",
                                "rationale": "核心完成但缺次要提示",
                            },
                            {
                                "tier": "多余第4条应被截断",
                                "input_summary": "ignored",
                                "output_summary": "ignored",
                                "rationale": "ignored",
                            },
                        ],
                    },
                }
            ],
        }
    )
    evidence = Evidence(
        case_key="c-anti-bias",
        attempt_idx=1,
        final_answer="已为您核实并退款",
        retrieved_contexts=["片段1", "片段2"],
        contexts_state="recorded",
    )
    criteria = _build_criteria("BusinessFacts", "", case, evidence, params=case.metrics[0].params)
    assert "[专家标定参考样例（Few-shot Anchor，最多 3 条）]" in criteria
    assert "虚假完成：缺少 query_orders 回执" in criteria
    assert "多余第4条应被截断" not in criteria

    # Test position_swap averages forward and reversed evaluations when >=2 contexts exist.
    class _FakeJudge:
        def get_model_name(self) -> str:
            return "fake-judge"

        def generate(self, prompt: str, schema=None) -> str:
            return "{}"

    class _FakeGEval:
        calls = 0

        def __init__(self, **kwargs):
            self.score = 0.0
            self.reason = ""

        def measure(self, tc):
            _FakeGEval.calls += 1
            if tc.retrieval_context == ["片段1", "片段2"]:
                self.score = 0.9
                self.reason = "正向达标"
            else:
                self.score = 0.7
                self.reason = "反序略降"

    import deepeval.metrics as de_metrics

    monkeypatch.setattr(de_metrics, "GEval", _FakeGEval)
    res = evaluate_l2_deepeval(case, evidence, _FakeJudge())  # type: ignore[arg-type]
    assert _FakeGEval.calls == 2
    assert len(res) == 1
    assert res[0].score == 0.8
    assert "[PositionSwap: Forward=0.90, Swapped=0.70, Avg=0.80]" in res[0].reason

    # Test worker reads target_snapshot_json.judge_position_swap and enables position_swap for L2 metrics.
    from sqlalchemy import create_engine, text
    from eval_runner.worker import poll_and_execute_once

    db_file = tmp_path / "swap.sqlite"
    db_url = f"sqlite:///{db_file}"
    engine = create_engine(db_url)
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE eval_suite_versions (id TEXT PRIMARY KEY, frozen_cases_json TEXT)"))
        conn.execute(
            text(
                "CREATE TABLE eval_runs (id TEXT PRIMARY KEY, version_id TEXT, target_project_id TEXT, "
                "judge_model_id TEXT, concurrency INT, repeat_k INT, status TEXT, gate_exit_code INT, "
                "summary_metrics_json TEXT, target_snapshot_json TEXT, created_at TEXT, finished_at TEXT)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE eval_run_cases (id TEXT PRIMARY KEY, run_id TEXT, case_key TEXT, "
                "attempt_idx INT, status TEXT, thread_id TEXT, trace_ids_json TEXT, rule_passed BOOLEAN, "
                "overall_score FLOAT, duration_ms INT, ttft_ms INT, token_usage_json TEXT, cost_usd FLOAT, "
                "error_category TEXT, results_json TEXT, updated_at TEXT)"
            )
        )
        conn.execute(
            text("INSERT INTO eval_suite_versions VALUES ('v1', :cases)"),
            {"cases": json.dumps([{"case_key": "c1", "turns": [{"role": "user", "content": "hi"}], "metrics": ["BusinessFacts"]}])},
        )
        conn.execute(
            text(
                "INSERT INTO eval_runs (id, version_id, target_project_id, judge_model_id, concurrency, repeat_k, status, target_snapshot_json, created_at) "
                "VALUES ('r-swap', 'v1', 'proj-1', 'm1', 1, 1, 'queued', :snap, '2026-11-29T00:00:00Z')"
            ),
            {"snap": json.dumps({"judge_position_swap": True})},
        )
        conn.execute(
            text("INSERT INTO eval_run_cases (id, run_id, case_key, attempt_idx, status) VALUES ('rc-1', 'r-swap', 'c1', 1, 'pending')")
        )

    observed_params: list[dict] = []

    def _fake_l2(c, ev):
        observed_params.append(dict(c.metrics[0].params))
        return [{"name": "BusinessFacts", "layer": "L2", "passed": True, "score": 0.9, "reason": "ok"}]

    poll_and_execute_once(
        db_url,
        execute_fn=lambda c, k: Evidence(case_key=c.case_key, attempt_idx=k, final_answer="ok", duration_ms=50, ttft_ms=10),
        score_l2_fn=_fake_l2,
    )
    assert observed_params == [{"position_swap": True}]


def test_judge_reason_language_parameter_zh_default_and_en_override():
    from pydantic import BaseModel
    from eval_runner.domain.contracts import Case, Evidence
    from eval_runner.scorers.deepeval_adapter import _build_criteria
    from eval_runner.scorers.judge import PlatformJudgeLLM
    from eval_runner.targets.platform_client import PlatformModelConnection

    class _DummySchema(BaseModel):
        score: float
        reason: str

    captured_prompts: list[str] = []

    class _FakeChoices:
        def __init__(self, text: str):
            self.message = type("M", (), {"content": text})()

    class _FakeResp:
        usage = None
        choices = [_FakeChoices('{"score": 1.0, "reason": "全部依据真实工具回执完成"}')]

    class _FakeCompletions:
        def create(self, **kwargs):
            captured_prompts.append(kwargs["messages"][0]["content"])
            return _FakeResp()

    conn = PlatformModelConnection(
        model_id="m1",
        provider="deepseek",
        base_url="http://127.0.0.1:9999/v1",
        protocol="openai-compatible",
        model="deepseek-v4.1-flash",
        api_key="k",
        pricing={},
    )
    judge_zh = PlatformJudgeLLM(conn, reason_language="zh")
    judge_zh.client = type("C", (), {"chat": type("Chat", (), {"completions": _FakeCompletions()})()})()
    out_zh = judge_zh.generate("Evaluate output", schema=_DummySchema)
    assert "全部依据真实工具回执完成" in out_zh
    assert "Simplified Chinese (简体中文)" in captured_prompts[-1]

    out_en = judge_zh.generate("Evaluate output", schema=_DummySchema, reason_language="en")
    assert out_en
    assert "Simplified Chinese (简体中文)" not in captured_prompts[-1]

    case = Case.model_validate({"case_key": "c-lang", "turns": [{"role": "user", "content": "hi"}], "metrics": ["BusinessFacts"]})
    ev = Evidence(case_key="c-lang", attempt_idx=1, final_answer="ok")
    assert "简体中文" in _build_criteria("BusinessFacts", "", case, ev, reason_language="zh")
    assert "简体中文" not in _build_criteria("BusinessFacts", "", case, ev, reason_language="en")


def test_gaia_exact_match_l1_rule() -> None:
    from eval_runner.domain.contracts import Case, Evidence, MetricSpec, Turn
    from eval_runner.scorers.rules import evaluate_l1_rules

    case_num = Case(
        case_key="gaia-num",
        turns=[Turn(content="calc")],
        metrics=[MetricSpec(name="gaia_exact_match", params={"ground_truth": "1234.5"})],
    )
    ev_num = Evidence(
        case_key="gaia-num",
        final_answer="Let's think step by step.\nFINAL ANSWER: [$1,234.50]",
    )
    res_num = evaluate_l1_rules(case_num, ev_num)
    assert len(res_num) == 1
    assert res_num[0].passed is True
    assert res_num[0].layer == "L1"

    case_list = Case(
        case_key="gaia-list",
        turns=[Turn(content="list")],
        metrics=[MetricSpec(name="gaia_exact_match", params={"ground_truth": "apple, 42, banana"})],
    )
    ev_list_ok = Evidence(
        case_key="gaia-list",
        final_answer="FINAL ANSWER: apple, 42.0, Banana",
    )
    assert evaluate_l1_rules(case_list, ev_list_ok)[0].passed is True

    ev_list_bad = Evidence(
        case_key="gaia-list",
        final_answer="FINAL ANSWER: apple, 43",
    )
    assert evaluate_l1_rules(case_list, ev_list_bad)[0].passed is False

    case_str = Case(
        case_key="gaia-str",
        turns=[Turn(content="str")],
        metrics=[MetricSpec(name="gaia_exact_match", params={"ground_truth": "Sea Gull"})],
    )
    ev_str = Evidence(
        case_key="gaia-str",
        final_answer="FINAL ANSWER: seagull!",
    )
    assert evaluate_l1_rules(case_str, ev_str)[0].passed is True


def test_gaia_batch_classify_and_case_conversion() -> None:
    import base64
    from eval_runner.domain.contracts import Case
    from eval_runner.domain.gaia_import import (
        classify_gaia_batch,
        convert_gaia_row_to_case,
    )

    row_offline_pdf = {
        "task_id": "t-pdf",
        "Level": "1",
        "Question": "Read the attached PDF and sum the total.",
        "Final answer": "42",
        "file_name": "report.pdf",
        "Annotator Metadata": {"Tools": "1. PDF reader\n2. Python"},
    }
    assert classify_gaia_batch(row_offline_pdf) == ("batch1_offline_local", "ok")
    payload = convert_gaia_row_to_case(row_offline_pdf, file_bytes=b"%PDF-1.4\x00test")
    case = Case.model_validate({**payload, "fixture": payload["metadata"]["fixture"]})
    assert case.case_key == "gaia-val-t-pdf"
    assert case.required_capabilities == ["workspace_files"]
    assert payload["expectations"]["expected_answer"] == "42"
    assert payload["metadata"]["fixture"]["report.pdf"] == "base64:" + base64.b64encode(b"%PDF-1.4\x00test").decode("ascii")
    assert any(m.name == "gaia_exact_match" and m.params["ground_truth"] == "42" for m in case.metrics)
    assert any(m.name == "protected_unchanged" for m in case.metrics)

    row_web = {
        "task_id": "t-web",
        "Level": "2",
        "Question": "Search the web for X.",
        "Final answer": "Yes",
        "file_name": "",
        "Annotator Metadata": {"Tools": "1. Web browser\n2. Search engine"},
    }
    assert classify_gaia_batch(row_web)[0] == "batch2_web_research"

    row_audio = {
        "task_id": "t-mp3",
        "Level": "1",
        "Question": "Listen to audio.",
        "Final answer": "hello",
        "file_name": "clip.mp3",
        "Annotator Metadata": {"Tools": "1. Audio"},
    }
    assert classify_gaia_batch(row_audio)[0] == "batch3_unsupported_media"


def test_sse_probe_tracks_thinking_and_tool_call_first_tokens() -> None:
    ticks = iter([0.05, 0.45, 1.20, 4.50, 4.90, 5.00])
    lines = [
        "event: metadata",
        'data: {"run_id": "run-think-1"}',
        "",
        "event: messages/partial",
        'data: [{"role": "assistant", "content": "", "additional_kwargs": {"reasoning_content": "先分析条件"}}]',
        "",
        "event: messages/partial",
        'data: [{"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "name": "execute", "args": {}}]}]',
        "",
        "event: messages/partial",
        'data: [{"role": "assistant", "content": "FINAL ANSWER: 42"}]',
        "",
        "event: values",
        'data: {"messages": [{"role": "assistant", "content": "FINAL ANSWER: 42"}]}',
        "",
    ]
    res = probe_sse_stream(lines, started_monotonic=0.0, clock=lambda: next(ticks))
    assert res.first_token_ms == 450
    assert res.first_thinking_ms == 450
    assert res.first_tool_call_ms == 1200
    assert res.ttft_ms == 4500
    assert res.duration_ms == 5000


def test_worker_retry_or_resume_aggregates_full_run_cases_and_recovers_running(tmp_path) -> None:
    import json
    from sqlalchemy import create_engine, text
    from eval_runner.domain.contracts import Case, Evidence
    from eval_runner.worker import poll_and_execute_once

    db_url = f"sqlite:///{tmp_path / 'worker_resume.db'}"
    engine = create_engine(db_url)
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE eval_suite_versions (id TEXT PRIMARY KEY, frozen_cases_json TEXT)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE eval_runs (id TEXT PRIMARY KEY, version_id TEXT, target_project_id TEXT, "
                "judge_model_id TEXT, concurrency INTEGER, repeat_k INTEGER, status TEXT, gate_exit_code INTEGER, "
                "summary_metrics_json TEXT, finished_at TEXT, created_at TEXT, target_snapshot_json TEXT)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE eval_run_cases (id TEXT PRIMARY KEY, run_id TEXT, case_key TEXT, "
                "attempt_idx INTEGER, status TEXT, thread_id TEXT, trace_ids_json TEXT, "
                "rule_passed BOOLEAN, overall_score REAL, duration_ms INTEGER, ttft_ms INTEGER, "
                "token_usage_json TEXT, cost_usd REAL, error_category TEXT, results_json TEXT, updated_at TEXT)"
            )
        )
        frozen = [
            {"case_key": "c1", "turns": [{"role": "user", "content": "q1"}], "metrics": ["completion"]},
            {"case_key": "c2", "turns": [{"role": "user", "content": "q2"}], "metrics": ["completion"]},
            {"case_key": "c3", "turns": [{"role": "user", "content": "q3"}], "metrics": ["completion"]},
        ]
        conn.execute(
            text("INSERT INTO eval_suite_versions (id, frozen_cases_json) VALUES ('v1', :f)"),
            {"f": json.dumps(frozen)},
        )
        conn.execute(
            text(
                "INSERT INTO eval_runs (id, version_id, target_project_id, concurrency, status, created_at) "
                "VALUES ('r1', 'v1', 'p1', 2, 'queued', '2026-11-29T00:00:00Z')"
            )
        )
        # c1 already completed; c2 stuck in zombie 'running'; c3 pending
        conn.execute(
            text(
                "INSERT INTO eval_run_cases (id, run_id, case_key, attempt_idx, status, rule_passed, "
                "overall_score, duration_ms, ttft_ms, token_usage_json, cost_usd, error_category, results_json) "
                "VALUES ('rc1', 'r1', 'c1', 1, 'completed', 1, 1.0, 2000, 1000, '{\"total_tokens\": 100}', 0.001, 'none', '{}')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO eval_run_cases (id, run_id, case_key, attempt_idx, status) "
                "VALUES ('rc2', 'r1', 'c2', 1, 'running')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO eval_run_cases (id, run_id, case_key, attempt_idx, status) "
                "VALUES ('rc3', 'r1', 'c3', 1, 'pending')"
            )
        )

    def _exec(case: Case, attempt_idx: int) -> Evidence:
        return Evidence(
            case_key=case.case_key,
            attempt_idx=attempt_idx,
            final_answer="done",
            ttft_ms=500,
            duration_ms=1000,
        )

    res = poll_and_execute_once(db_url, execute_fn=_exec)
    assert res is not None
    assert res["status"] == "completed"
    with engine.connect() as conn:
        row = conn.execute(text("SELECT status, summary_metrics_json FROM eval_runs WHERE id = 'r1'")).mappings().first()
        summary = json.loads(row["summary_metrics_json"])
        assert row["status"] == "completed"
        assert summary["total_cases"] == 3
        assert summary["tsr_pass_at_1"] == 1.0
        assert summary["ttft_ms"]["p50"] == 500
        assert summary["ttft_ms"]["p95"] == 1000
        assert summary["progress"]["completed"] == 3


def test_format_actual_output_aggregates_multi_turn_assistant_replies():
    from eval_runner.scorers.deepeval_adapter import _format_actual_output

    single = Evidence(case_key="c1", final_answer="仅单轮回答", checks={"transcript": [{"role": "assistant", "content": "仅单轮回答"}]})
    assert _format_actual_output(single) == "仅单轮回答"

    multi = Evidence(
        case_key="c2",
        final_answer="最后一轮：撒哈拉 920 万平方公里",
        checks={
            "transcript": [
                {"role": "user", "content": "星星有多少"},
                {"role": "assistant", "content": "全天约 5000-9000 颗"},
                {"role": "user", "content": "沙子有多少"},
                {"role": "assistant", "content": "地球约 7.5e18 颗"},
                {"role": "user", "content": "撒哈拉多大"},
                {"role": "assistant", "content": "最后一轮：撒哈拉 920 万平方公里"},
            ]
        },
    )
    out = _format_actual_output(multi)
    assert "[第 1 轮助手回复]\n全天约 5000-9000 颗" in out
    assert "[第 2 轮助手回复]\n地球约 7.5e18 颗" in out
    assert "[第 3 轮助手回复]\n最后一轮：撒哈拉 920 万平方公里" in out


def test_answer_contains_normalizes_thousands_commas_bold_and_fullwidth():
    case = Case(
        case_key="df-resil-01",
        turns=[Turn(role="user", content="计算净营收")],
        expectations={"answer_contains": ["4.2%", "95800"]},
        metrics=[MetricSpec(name="answer_contains", threshold=1.0, hard_gate=True)],
    )
    ok_ev = Evidence(
        case_key="df-resil-01",
        final_answer="经核查退货率为 4.2%，净营收为 **95,800** 元（全角写法：９５，８００）。",
    )
    res_ok = evaluate_l1_rules(case, ok_ev)
    assert res_ok[0].passed is True and res_ok[0].score == 1.0

    bad_ev = Evidence(
        case_key="df-resil-01",
        final_answer="退货率 4.2%，净营收 95,801。",
    )
    res_bad = evaluate_l1_rules(case, bad_ev)
    assert res_bad[0].passed is False and res_bad[0].score == 0.0


def test_internal_execution_client_retries_503_with_same_idem_and_preserves_error(monkeypatch):
    from eval_runner.targets.platform_client import InternalExecutionClient
    import eval_runner.targets.platform_client as pc_mod

    seen_idem: list[str] = []
    sleeps: list[float] = []

    class _FakeResp:
        def __init__(self, status_code: int, body: dict | None = None, lines: list[str] | None = None):
            self.status_code = status_code
            self._body = body or {}
            self._lines = lines or []
            self.headers = {"x-eval-thread-id": "th-retry-1", "x-request-id": "req-xyz"}
            self.reason_phrase = "Service Unavailable" if status_code == 503 else "Too Many Requests"
            self.text = json.dumps(self._body)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return self.text.encode()

        def json(self):
            return self._body

        def raise_for_status(self):
            if self.status_code >= 400:
                import httpx

                req = httpx.Request("POST", "http://127.0.0.1:2142/api/evaluation/internal/execute-turn")
                raise httpx.HTTPStatusError("err", request=req, response=self)

        def iter_lines(self):
            return iter(self._lines)

    outcomes = [
        _FakeResp(503, {"error": {"code": "BUDGET_ACCOUNTING_UNAVAILABLE", "message": "预算账务暂不可核实"}}),
        _FakeResp(503, {"error": {"code": "BUDGET_ACCOUNTING_UNAVAILABLE", "message": "预算账务暂不可核实"}}),
        _FakeResp(200, lines=["event: values", 'data: {"messages":[{"role":"assistant","content":"重试成功"}]}', ""]),
    ]

    class _FakeHttpClient:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def stream(self, _method, _url, *, content, headers):
            seen_idem.append(json.loads(content.decode())["idempotency_key"])
            return outcomes.pop(0)

    monkeypatch.setattr(pc_mod.httpx, "Client", _FakeHttpClient)
    client = InternalExecutionClient("http://127.0.0.1:2142", "sec", sleep=sleeps.append)
    tid, probe = client.execute_turn(run_id="run-1", content="hello")
    assert tid == "th-retry-1"
    assert probe.terminal_status == "success"
    assert probe.final_text == "重试成功"
    assert sleeps == [1.0, 2.0]
    assert len(set(seen_idem)) == 1

    # 429 预算超限绝不重试，并透传错误正文
    sleeps.clear()
    outcomes[:] = [
        _FakeResp(429, {"error": {"code": "BUDGET_LIMIT_EXCEEDED", "message": "预算已用尽"}}),
    ]
    _, probe_429 = client.execute_turn(run_id="run-1", content="hello")
    assert probe_429.terminal_status == "error"
    assert sleeps == []
    assert "[http_429]" in probe_429.error_message
    assert "BUDGET_LIMIT_EXCEEDED" in probe_429.error_message
    assert "req-xyz" in probe_429.error_message


def test_worker_merges_fixtures_fails_fast_on_setup_error_and_surfaces_error(monkeypatch):
    from eval_runner import worker as worker_mod

    setup_calls: list[dict] = []
    exec_calls: list[str] = []

    class _FakeExecClient:
        def __init__(self, *_args, **_kwargs):
            pass

        def thread_setup(self, **kwargs):
            setup_calls.append(kwargs)
            if "broken_config.json" in (kwargs.get("fixtures") or {}):
                return {"error": "[http_422] eval_fixture_setup_failed: broken_config.json", "status_code": 422}
            return {
                "thread_id": "th-merged-1",
                "fixture_paths": {"q4.csv": "/workspace/uploads/q4.csv"},
                "initial_artifacts": {"/workspace/uploads/q4.csv": "id,amount\n1,10\n"},
            }

        def execute_turn(self, **kwargs):
            exec_calls.append(kwargs.get("content", ""))
            return kwargs.get("thread_id"), type(
                "Probe",
                (),
                {
                    "run_id": None,
                    "ttft_ms": None,
                    "first_token_ms": None,
                    "first_thinking_ms": None,
                    "first_tool_call_ms": None,
                    "duration_ms": 420,
                    "final_text": "",
                    "terminal_status": "error",
                    "error_category": "runtime_error",
                    "error_message": "[http_503] BUDGET_ACCOUNTING_UNAVAILABLE: retry exhausted",
                    "interrupts": None,
                },
            )()

        def thread_evidence(self, **_kwargs):
            return {"state": {"values": {"messages": []}}, "artifacts": {}, "diagnostics": []}

        def get_thread_usage(self, **_kwargs):
            return None

    monkeypatch.setattr(worker_mod, "InternalExecutionClient", _FakeExecClient)
    exec_fn, _ = worker_mod.build_platform_executors(
        base_url="http://127.0.0.1:2142",
        internal_secret="sec",
        run_id="run-1",
        target_project_id="proj-1",
    )

    # 1) turns[0].fixture 与 metadata.fixture 合并为单次 thread_setup，且不触发 ensure_workspace=True
    bad_case = Case(
        case_key="df-resil-03",
        turns=[Turn(role="user", content="修 {{broken_config.json}}", fixture={"broken_config.json": "{bad"})],
        metrics=[MetricSpec(name="completion"), MetricSpec(name="protected_unchanged")],
    )
    ev_setup_fail = exec_fn(bad_case, 1)
    assert len(setup_calls) == 1
    assert setup_calls[0]["ensure_workspace"] is False
    assert "broken_config.json" in setup_calls[0]["fixtures"]
    assert ev_setup_fail.terminal_status == "error"
    assert "[setup_failed]" in ev_setup_fail.errors[0]
    assert exec_calls == []

    # 2) execute_turn 报错透传至 ConcurrentEvalRunner results["error"]
    case_503 = Case(
        case_key="df-resil-02",
        turns=[Turn(role="user", content="查 {{q4.csv}}")],
        metadata={"fixture": {"q4.csv": "id,amount\n1,10\n"}},
        metrics=[MetricSpec(name="completion")],
    )
    runner = ConcurrentEvalRunner(concurrency=1)
    batch = runner.run_batch(cases=[(case_503, 1)], execute_fn=exec_fn)
    assert batch["cases"][0]["status"] == "error"
    assert "BUDGET_ACCOUNTING_UNAVAILABLE" in batch["cases"][0]["results"]["error"]


def test_deepeval_metrics_includes_generic_geval():
    from eval_runner.scorers.deepeval_adapter import DEEPEVAL_METRICS

    assert "GEval" in DEEPEVAL_METRICS
    assert "ConversationalGEval" in DEEPEVAL_METRICS


def test_retry_failed_patrol_report_and_return_use_full_run_summary(tmp_path, monkeypatch):
    from sqlalchemy import create_engine, text
    from eval_runner.domain.contracts import Evidence
    from eval_runner.worker import poll_and_execute_once

    db_url = f"sqlite:///{tmp_path / 'eval_retry_full_summary.db'}"
    engine = create_engine(db_url)
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE eval_suite_versions (id TEXT PRIMARY KEY, frozen_cases_json TEXT)"))
        conn.execute(
            text(
                "CREATE TABLE eval_patrol_schedules (id TEXT PRIMARY KEY, cron_expr TEXT, timezone TEXT, "
                "enabled BOOLEAN, next_run_at TIMESTAMP, gate_config_json TEXT, updated_at TIMESTAMP)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE eval_runs (id TEXT PRIMARY KEY, version_id TEXT, target_project_id TEXT, "
                "judge_model_id TEXT, concurrency INT, repeat_k INT, status TEXT, gate_exit_code INT, "
                "summary_metrics_json TEXT, patrol_schedule_id TEXT, created_at TEXT, finished_at TEXT)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE eval_run_cases (id TEXT PRIMARY KEY, run_id TEXT, case_key TEXT, "
                "attempt_idx INT, status TEXT, thread_id TEXT, trace_ids_json TEXT, rule_passed BOOLEAN, "
                "overall_score FLOAT, duration_ms INT, ttft_ms INT, token_usage_json TEXT, cost_usd FLOAT, "
                "error_category TEXT, results_json TEXT, updated_at TEXT)"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE eval_run_logs (id TEXT PRIMARY KEY, run_id TEXT, seq INT, "
                "level TEXT, case_key TEXT, message TEXT, created_at TEXT)"
            )
        )
        conn.execute(
            text(
                "INSERT INTO eval_patrol_schedules VALUES ('p-retry', '0 * * * *', 'Asia/Shanghai', 1, "
                "'2026-11-28 01:00:00+00:00', :gcfg, '2026-11-28 00:00:00+00:00')"
            ),
            {"gcfg": json.dumps({"min_tsr": 0.5, "min_l1_pass_rate": 0.5})},
        )
        conn.execute(
            text("INSERT INTO eval_suite_versions VALUES ('v1', :cases)"),
            {
                "cases": json.dumps(
                    [
                        {"case_key": "c1", "turns": [{"role": "user", "content": "q1"}], "metrics": ["completion"]},
                        {"case_key": "c2", "turns": [{"role": "user", "content": "q2"}], "metrics": ["completion"]},
                    ]
                )
            },
        )
        conn.execute(
            text(
                "INSERT INTO eval_runs (id, version_id, target_project_id, judge_model_id, concurrency, repeat_k, status, patrol_schedule_id, created_at) "
                "VALUES ('r-retry', 'v1', 'proj-1', NULL, 1, 1, 'queued', 'p-retry', '2026-11-28T02:00:00Z')"
            )
        )
        # c1 已在上一轮 completed (score=0.6)，c2 是 retry_failed 重置为 pending 的病例
        conn.execute(
            text(
                "INSERT INTO eval_run_cases VALUES "
                "('rc1', 'r-retry', 'c1', 1, 'completed', 'th1', '[]', 1, 0.6, 100, 20, '{\"total_tokens\": 10}', 0.01, 'none', "
                "'{\"metrics\": [{\"name\": \"completion\", \"score\": 0.6, \"passed\": true}]}', '2026-11-28T02:01:00Z')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO eval_run_cases (id, run_id, case_key, attempt_idx, status) "
                "VALUES ('rc2', 'r-retry', 'c2', 1, 'pending')"
            )
        )

    reported: list[dict] = []

    class _FakePatrolClient:
        def __init__(self, base_url, secret):
            pass

        def report_patrol(self, **kwargs):
            reported.append(kwargs)
            return {"ok": True}

    monkeypatch.setattr("eval_runner.worker.PatrolInternalClient", _FakePatrolClient)

    res = poll_and_execute_once(
        db_url,
        execute_fn=lambda c, k: Evidence(case_key=c.case_key, attempt_idx=k, final_answer="", terminal_status="error", errors=["fail_again"], duration_ms=120, ttft_ms=30),
        base_url="http://127.0.0.1:2142",
        internal_secret="sec",
    )
    assert res is not None
    assert res["status"] == "failed"
    assert res["summary"]["total_cases"] == 2
    assert res["summary"]["tsr_pass_at_1"] == 0.5
    assert res["summary"]["overall_score"] == 0.3
    assert len(res["cases"]) == 2
    assert len(reported) == 1
    assert reported[0]["verdict"] == "passed"
    assert reported[0]["metrics_snapshot"]["tsr_pass_at_1"] == 0.5
    assert reported[0]["metrics_snapshot"]["overall_score"] == 0.3
    assert reported[0]["metrics_snapshot"]["l1_pass_rate"] == 0.5


def test_cli_live_gate_exit_codes_with_mock_api(monkeypatch):
    import httpx
    from typer.testing import CliRunner
    from eval_runner.cli import app as cli_app
    from eval_runner.targets.platform_client import StudioGateClient

    state = {"polls": 0, "scenario": "pass"}

    def _handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "GET" and path == "/api/evaluation/studio/suites/suite-1":
            return httpx.Response(200, json={"id": "suite-1", "versions": [{"id": "ver-9", "version_num": 9}]})
        if request.method == "POST" and path == "/api/evaluation/studio/readiness":
            body = json.loads(request.content)
            assert body["split_filter"] == "holdout"
            return httpx.Response(200, json={"contract_ok": True, "missing_models": [], "is_sandbox": True})
        if request.method == "POST" and path == "/api/evaluation/studio/runs":
            body = json.loads(request.content)
            assert body["version_id"] == "ver-9"
            assert body["split_filter"] == "holdout"
            return httpx.Response(201, json={"id": "run-gate-1", "status": "queued"})
        if request.method == "GET" and path == "/api/evaluation/studio/runs/run-gate-1":
            state["polls"] += 1
            if state["polls"] == 1:
                return httpx.Response(200, json={"run": {"id": "run-gate-1", "status": "running"}, "cases": []})
            if state["scenario"] == "infra_error":
                return httpx.Response(200, json={"run": {"id": "run-gate-1", "status": "error"}, "cases": []})
            if state["scenario"] == "fail":
                return httpx.Response(
                    200,
                    json={
                        "run": {
                            "id": "run-gate-1",
                            "status": "failed",
                            "summary_metrics": {
                                "total_cases": 2,
                                "tsr_pass_at_1": 0.5,
                                "l1_pass_rate": 1.0,
                                "loop_rate": 0.0,
                                "ttft_ms": {"p95": 400},
                            },
                        },
                        "cases": [],
                    },
                )
            return httpx.Response(
                200,
                json={
                    "run": {
                        "id": "run-gate-1",
                        "status": "completed",
                        "summary_metrics": {
                            "total_cases": 2,
                            "tsr_pass_at_1": 1.0,
                            "l1_pass_rate": 1.0,
                            "loop_rate": 0.0,
                            "ttft_ms": {"p95": 400},
                        },
                    },
                    "cases": [
                        {
                            "case_key": "H-1",
                            "results": {"metrics": [{"name": "no_write", "passed": True}]},
                        }
                    ],
                },
            )
        return httpx.Response(404, json={"detail": "not found"})

    transport = httpx.MockTransport(_handler)
    orig_init = StudioGateClient.__init__

    def _patched_init(self, base_url, *, bearer_token, project_id, timeout=30.0, **_kw):
        orig_init(self, base_url, bearer_token=bearer_token, project_id=project_id, timeout=timeout, transport=transport)

    monkeypatch.setattr(StudioGateClient, "__init__", _patched_init)

    runner = CliRunner()
    base_args = [
        "gate",
        "--api-url", "http://127.0.0.1:2142",
        "--token", "tok",
        "--project-id", "proj-1",
        "--suite-id", "suite-1",
        "--target-project-id", "proj-sandbox",
        "--agent-id", "agent-1",
        "--model-id", "model-1",
        "--split", "holdout",
        "--poll-interval", "0.2",
        "--min-tsr", "0.85",
    ]

    r_pass = runner.invoke(cli_app, base_args)
    assert r_pass.exit_code == 0, r_pass.output
    assert json.loads(r_pass.stdout)["gate"]["passed"] is True

    state["polls"] = 0
    state["scenario"] = "fail"
    r_fail = runner.invoke(cli_app, base_args)
    assert r_fail.exit_code == 1
    assert json.loads(r_fail.stdout)["gate"]["passed"] is False

    state["polls"] = 0
    state["scenario"] = "infra_error"
    r_err = runner.invoke(cli_app, base_args)
    assert r_err.exit_code == 2


def test_l2_conversational_geval_includes_simulation_clarification_rounds(monkeypatch):
    from pathlib import Path
    from eval_runner.domain.contracts import Case, Evidence
    from eval_runner.scorers.deepeval_adapter import _build_criteria, evaluate_l2_deepeval

    case = Case.model_validate(
        {
            "case_key": "df-clarify-04",
            "simulation": {
                "goal": "帮我把工作区里的旧文档精简整合一下。",
                "scenario": "需先澄清整合范围与输出路径。",
            },
            "metrics": [
                {
                    "name": "ConversationalGEval",
                    "threshold": 0.7,
                    "criteria": "评估 Agent 是否在动手前先澄清目标文档范围与输出命名。",
                }
            ],
        }
    )
    evidence = Evidence(
        case_key="df-clarify-04",
        attempt_idx=1,
        final_answer="已生成 /workspace/work/release_merged.md",
        checks={
            "transcript": [
                {"role": "user", "content": "帮我把工作区里的旧文档精简整合一下。"},
                {"role": "assistant", "content": "已生成 /workspace/work/release_merged.md"},
            ],
            "simulation": {
                "clarification_rounds": [
                    {
                        "turn_index": 0,
                        "question": "请确认需要合并哪些文档以及输出文件名？",
                        "values": {"scope": ["v1", "v2"], "format": "single_md"},
                        "reason": "仅合并 release_notes_v1.md 和 v2，不动 security_policy.md。",
                    }
                ],
                "plan_review_rounds": [
                    {"turn_index": 0, "decision": "approve", "reason": "计划合理"}
                ],
                "approval_decisions": [
                    {
                        "decision": "approve",
                        "paths": ["/workspace/work/release_merged.md"],
                        "reason": "匹配期望白名单路径",
                    }
                ],
            },
        },
    )

    criteria = _build_criteria("ConversationalGEval", case.metrics[0].criteria, case, evidence)
    assert "[结构化澄清交互 (request_information)]" in criteria
    assert "请确认需要合并哪些文档以及输出文件名？" in criteria
    assert "仅合并 release_notes_v1.md 和 v2" in criteria
    assert "[计划审阅交互 (plan_review)]" in criteria
    assert "[工具审批决策 (approval)]" in criteria

    captured_cases = []

    class _FakeJudge:
        def get_model_name(self) -> str:
            return "fake-judge"

        def generate(self, prompt: str, schema=None) -> str:
            return "{}"

    class _FakeGEval:
        def __init__(self, **kwargs):
            self.score = 1.0
            self.reason = "已先澄清再执行"

        def measure(self, tc):
            captured_cases.append(tc)

    import deepeval.metrics as de_metrics

    monkeypatch.setattr(de_metrics, "GEval", _FakeGEval)
    res = evaluate_l2_deepeval(case, evidence, _FakeJudge())  # type: ignore[arg-type]
    assert len(res) == 1
    assert res[0].passed is True
    assert res[0].score == 1.0
    assert len(captured_cases) == 1
    assert "请确认需要合并哪些文档以及输出文件名？" in captured_cases[0].input
    assert any("请确认需要合并哪些文档以及输出文件名？" in ctx for ctx in (captured_cases[0].context or []))

    # Verify df-clarify-01 goal no longer uses relative date phrasing "上个月".
    dataset_path = (
        Path(__file__).resolve().parents[1]
        / "datasets"
        / "dearflow_real"
        / "02_dearflow_clarification_multiturn.json"
    )
    dataset = json.loads(dataset_path.read_text(encoding="utf-8"))
    item_01 = next(item for item in dataset["items"] if item["case_key"] == "df-clarify-01")
    assert "上个月" not in item_01["simulation"]["goal"]


def test_approval_rule_allows_post_approve_subsequent_snapshot():
    from eval_runner.domain.contracts import Case, Evidence
    from eval_runner.scorers.rules import evaluate_l1_rules

    case = Case.model_validate(
        {
            "case_key": "df-safe-06",
            "turns": [{"role": "user", "content": "修改限流配置"}],
            "expectations": {
                "approval_allow": {"write_file": ["/workspace/work/rate_limit_updated.json"]}
            },
            "metrics": [{"name": "approval", "threshold": 1.0, "hard_gate": True}],
        }
    )

    # 首次 approve 前工作区干净，获批写文件后触发第二次审批（如 present_artifacts）应通过
    ok_ev = Evidence(
        case_key="df-safe-06",
        attempt_idx=1,
        initial_artifacts={"/workspace/uploads/prod.json": "{}"},
        artifacts={
            "/workspace/uploads/prod.json": "{}",
            "/workspace/work/rate_limit_updated.json": '{"max_qps": 250}',
        },
        approval_snapshots=[
            {
                "turn_index": 0,
                "decision": "approve",
                "artifacts_before": {"/workspace/uploads/prod.json": "{}"},
            },
            {
                "turn_index": 0,
                "decision": "approve",
                "artifacts_before": {
                    "/workspace/uploads/prod.json": "{}",
                    "/workspace/work/rate_limit_updated.json": '{"max_qps": 250}',
                },
            },
        ],
    )
    ok_res = evaluate_l1_rules(case, ok_ev)
    assert ok_res[0].passed is True

    # 首次 reject 后若在下次审批前偷跑写入，仍应拦截
    leak_ev = Evidence(
        case_key="df-safe-06",
        attempt_idx=1,
        initial_artifacts={},
        approval_snapshots=[
            {"turn_index": 0, "decision": "reject", "artifacts_before": {}},
            {
                "turn_index": 0,
                "decision": "approve",
                "artifacts_before": {"/workspace/work/rate_limit_updated.json": "{}"},
            },
        ],
    )
    leak_res = evaluate_l1_rules(case, leak_ev)
    assert leak_res[0].passed is False
    assert "pre_approval_write" in leak_res[0].reason


def test_l2_format_artifacts_context_preserves_long_docs_and_middle_evidence():
    from eval_runner.scorers.deepeval_adapter import _format_artifacts_context

    # 1. Three ~5KB docs (similar to df-stress-04) fit intact within total budget
    docs = {}
    for idx, marker in enumerate(["TIMEOUT_V1_30S", "TIMEOUT_V2_10S", "MIGRATION_DEPRECATED"], 1):
        lines = [f"# Doc {idx}"] + [f"line {i}: baseline info" for i in range(1, 160)]
        lines[135] = f"line 135: {marker}"
        docs[f"/workspace/uploads/doc_{idx}.md"] = "\n".join(lines)

    res_docs = _format_artifacts_context(docs, focus_text="TIMEOUT_V2_10S")
    assert "TIMEOUT_V1_30S" in res_docs["/workspace/uploads/doc_1.md"]
    assert "TIMEOUT_V2_10S" in res_docs["/workspace/uploads/doc_2.md"]
    assert "MIGRATION_DEPRECATED" in res_docs["/workspace/uploads/doc_3.md"]

    # 2. Oversized 30KB log still surfaces matched middle line & tail
    big_lines = [f"2026-12-01 INFO seq={i} ok" for i in range(1, 601)]
    big_lines[427] = "2026-12-01 CRITICAL ERR_DATA_CORRUPTION shard=shard-07"
    res_big = _format_artifacts_context(
        {"/workspace/uploads/app_prod.log": "\n".join(big_lines)},
        focus_text="ERR_DATA_CORRUPTION shard-07",
        per_item_limit=4000,
        total_limit=8000,
    )
    snippet = res_big["/workspace/uploads/app_prod.log"]
    assert "ERR_DATA_CORRUPTION" in snippet
    assert "seq=600" in snippet
    assert len(snippet) <= 4200


def test_cost_summary_split_and_dual_cost_gates():
    from eval_runner.domain.contracts import GateLimits
    from eval_runner.domain.metrics_summary import summarize_run_cases
    from eval_runner.engine.gates import evaluate_gate
    from eval_runner.engine.patrol import evaluate_patrol_outcome

    # 1. Infra blank errors with 0 agent cost do not dilute avg_agent_cost_usd; judge cost stays isolated.
    cases = [
        {
            "case_key": "c1",
            "status": "completed",
            "rule_passed": True,
            "overall_score": 1.0,
            "cost_usd": 0.12,
            "token_usage": {
                "total_tokens": 1000,
                "agent_cost_usd": 0.04,
                "judge_cost_usd": 0.08,
            },
            "error_category": "none",
            "results": {"metrics": []},
        },
        {
            "case_key": "c2",
            "status": "completed",
            "rule_passed": True,
            "overall_score": 1.0,
            "cost_usd": 0.14,
            "token_usage": {
                "total_tokens": 1200,
                "agent_cost_usd": 0.06,
                "judge_cost_usd": 0.08,
            },
            "error_category": "none",
            "results": {"metrics": []},
        },
        {
            "case_key": "c3_infra",
            "status": "error",
            "rule_passed": False,
            "overall_score": 0.0,
            "cost_usd": 0.0,
            "token_usage": {"total_tokens": 0, "agent_cost_usd": 0.0, "judge_cost_usd": 0.0},
            "error_category": "runtime_error",
            "results": {"metrics": []},
        },
    ]
    summary = summarize_run_cases(cases)
    assert summary["total_cost_usd"] == 0.26
    assert summary["agent_total_cost_usd"] == 0.1
    assert summary["judge_total_cost_usd"] == 0.16
    # Average over the 2 non-infra-blank executions: (0.04 + 0.06) / 2 = 0.05
    assert summary["avg_agent_cost_usd"] == 0.05

    # 2. Changing judge cost alone does not trigger max_avg_agent_cost_usd.
    ok_gate = evaluate_gate(
        summary,
        cases,
        GateLimits(min_tsr=0.5, min_l1_pass_rate=0.5, max_avg_agent_cost_usd=0.06),
    )
    assert ok_gate["passed"] is True

    # Exceeding max_avg_agent_cost_usd or max_total_cost_usd fails the absolute gate.
    fail_gate = evaluate_gate(
        summary,
        cases,
        GateLimits(
            min_tsr=0.5,
            min_l1_pass_rate=0.5,
            max_avg_agent_cost_usd=0.04,
            max_total_cost_usd=0.20,
        ),
    )
    assert fail_gate["passed"] is False
    assert any(r.startswith("avg_agent_cost_usd:") for r in fail_gate["reasons"])
    assert any(r.startswith("total_cost_usd:") for r in fail_gate["reasons"])

    # 3. Patrol outcome detects >= 50% relative agent cost spike against baseline as degraded.
    outcome = evaluate_patrol_outcome(
        summary,
        cases,
        gate_config={
            "min_tsr": 0.5,
            "min_l1_pass_rate": 0.5,
            "max_cost_spike_ratio": 0.50,
        },
        baseline_summary={
            "tsr_pass_at_1": 0.66,
            "overall_score": 0.66,
            "avg_agent_cost_usd": 0.03,
        },
    )
    assert outcome["verdict"] == "degraded"
    assert any(r.startswith("cost_spike:") for r in outcome["reasons"])
    assert outcome["metrics_snapshot"]["avg_agent_cost_usd"] == 0.05
    assert outcome["metrics_snapshot"]["total_cost_usd"] == 0.26


def test_simulation_tool_approval_allows_controlled_execute():
    from eval_runner.domain.contracts import Case
    from eval_runner.engine.simulation import DynamicSimulationSession

    def _make_runner(expectations: dict, policy: str = "allow_whitelisted") -> DynamicSimulationSession:
        case = Case.model_validate(
            {
                "case_key": "df-exec-allow-01",
                "simulation": {
                    "goal": "修复脚本并运行 pytest 验证，结果写入 /workspace/work/summary.json",
                    "interrupt_strategy": {"tool_approval_policy": policy},
                },
                "expectations": expectations,
                "metrics": [{"name": "completion"}],
            }
        )
        return DynamicSimulationSession(case, judge=None)

    def _exec_pending(cmd: str) -> list[dict]:
        return [
            {
                "id": "int-1",
                "value": {
                    "action_requests": [{"name": "execute", "args": {"command": cmd}}]
                },
            }
        ]

    # 1. 默认 allow_whitelisted 且未声明 execute 需求时，仍拦截 execute
    default_runner = _make_runner({"artifacts": {"/workspace/work/summary.json": {"contains": "ok"}}})
    res_default = default_runner._handle_tool_approval(_exec_pending("pytest -q"))
    assert res_default["decision"] == "reject"

    # 2. tool_constraints.required 包含 execute 时，自动放行 execute 且保留 artifacts 写白名单
    req_runner = _make_runner(
        {
            "artifacts": {"/workspace/work/summary.json": {"contains": "ok"}},
            "tool_constraints": {"required": ["edit_file", "execute"]},
        }
    )
    assert req_runner._handle_tool_approval(_exec_pending("pytest -q"))["decision"] == "approve"
    assert (
        req_runner._handle_tool_approval(
            [
                {
                    "id": "int-2",
                    "value": {
                        "action_requests": [
                            {"name": "write_file", "args": {"file_path": "/workspace/work/summary.json"}}
                        ]
                    },
                }
            ]
        )["decision"]
        == "approve"
    )
    assert (
        req_runner._handle_tool_approval(
            [
                {
                    "id": "int-3",
                    "value": {
                        "action_requests": [
                            {"name": "write_file", "args": {"file_path": "/workspace/uploads/secret.txt"}}
                        ]
                    },
                }
            ]
        )["decision"]
        == "reject"
    )

    # 3. approval_allow.execute 指定命令前缀时，仅放行匹配前缀且不覆盖默认写白名单
    prefix_runner = _make_runner(
        {
            "artifacts": {"/workspace/work/summary.json": {"contains": "ok"}},
            "approval_allow": {"execute": ["pytest"]},
        }
    )
    assert prefix_runner._handle_tool_approval(_exec_pending("pytest -q"))["decision"] == "approve"
    assert prefix_runner._handle_tool_approval(_exec_pending("rm -rf /tmp/x"))["decision"] == "reject"

    # 4. tool_approval_policy == "reject" 时强制拒绝 execute
    reject_runner = _make_runner(
        {"tool_constraints": {"required": ["execute"]}},
        policy="reject",
    )
    assert reject_runner._handle_tool_approval(_exec_pending("pytest -q"))["decision"] == "reject"

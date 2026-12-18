"""CLI entrypoint for standalone CI gates, worker polling, and patrols."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import typer

from eval_runner.domain.contracts import Case, Evidence, GateLimits
from eval_runner.domain.gaia_import import (
    classify_gaia_batch,
    convert_gaia_row_to_case,
    fetch_gaia_attachment,
    fetch_gaia_validation_rows,
)
from eval_runner.domain.legacy_import import convert_legacy_case_payload
from eval_runner.engine.concurrent_runner import ConcurrentEvalRunner

app = typer.Typer(help="Independent concurrent evaluation runner and CI gate CLI.")


@app.command("import-legacy")
def import_legacy_jsonl(
    cases_file: Path = typer.Option(..., exists=True, help="Legacy v3 JSONL cases file"),
    output_json: Path | None = typer.Option(None, help="Optional normalized JSON output path"),
) -> None:
    """Convert legacy mlflow-eval-platform JSONL cases to CaseUpsert import payload."""
    items = [
        convert_legacy_case_payload(json.loads(line))
        for line in cases_file.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    payload = json.dumps({"items": items}, ensure_ascii=False, indent=2)
    if output_json:
        output_json.write_text(payload, encoding="utf-8")
    else:
        typer.echo(payload)


@app.command("import-gaia")
def import_gaia_validation(
    batch: str = typer.Option(
        "batch1_offline_local",
        help="Target batch: batch1_offline_local | batch2_web_research | all",
    ),
    levels: str = typer.Option("1,2,3", help="Comma-separated GAIA levels to include"),
    limit: int = typer.Option(0, min=0, help="Optional max cases to export (0=unlimited)"),
    output_json: Path | None = typer.Option(None, help="Optional output JSON path"),
    env_file: Path | None = typer.Option(None, help="Optional .env file containing HF_TOKEN"),
) -> None:
    """Fetch GAIA validation split, filter by capability batch, and export CaseUpsert JSON."""
    import os
    from collections import Counter

    if env_file and env_file.exists():
        for raw_line in env_file.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip("'").strip('"')
            if key and key not in os.environ:
                os.environ[key] = val

    token = os.environ.get("HF_TOKEN", "").strip()
    if not token:
        raise typer.BadParameter("HF_TOKEN is required via environment or --env-file")

    allowed_levels = {s.strip() for s in levels.split(",") if s.strip()}
    rows = fetch_gaia_validation_rows(token)
    stats: Counter[str] = Counter()
    items: list[dict[str, object]] = []

    for row in rows:
        b_name, reason = classify_gaia_batch(row)
        stats[b_name] += 1
        if str(row.get("Level") or "") not in allowed_levels:
            continue
        if batch != "all" and b_name != batch:
            continue
        file_bytes: bytes | None = None
        if row.get("file_name") and row.get("file_path"):
            file_bytes = fetch_gaia_attachment(token, str(row["file_path"]))
        items.append(convert_gaia_row_to_case(row, file_bytes=file_bytes))
        if limit and len(items) >= limit:
            break

    result = {"summary": dict(stats), "exported": len(items), "items": items}
    payload = json.dumps(result, ensure_ascii=False, indent=2)
    if output_json:
        output_json.write_text(payload, encoding="utf-8")
        typer.echo(
            json.dumps({"summary": dict(stats), "exported": len(items), "output": str(output_json)}, ensure_ascii=False)
        )
    else:
        typer.echo(payload)


@app.command("gate")
def run_gate(
    cases_file: Path | None = typer.Option(
        None, exists=True, help="Local JSONL file of Case specs for offline dry-check"
    ),
    api_url: str | None = typer.Option(
        None, envvar="EVAL_API_URL", help="Platform API base URL for live CI gate"
    ),
    token: str = typer.Option("", envvar="EVAL_API_TOKEN", help="Bearer token for Platform API"),
    project_id: str | None = typer.Option(None, envvar="EVAL_PROJECT_ID", help="Owner project ID"),
    suite_id: str | None = typer.Option(None, envvar="EVAL_SUITE_ID", help="Suite ID to execute"),
    version_id: str | None = typer.Option(None, help="Optional frozen suite version ID"),
    target_project_id: str | None = typer.Option(
        None, envvar="EVAL_TARGET_PROJECT_ID", help="Isolated target sandbox project ID"
    ),
    agent_id: str | None = typer.Option(None, envvar="EVAL_AGENT_ID", help="Target Agent ID"),
    model_id: str | None = typer.Option(None, envvar="EVAL_MODEL_ID", help="Target Model ID"),
    judge_model_id: str | None = typer.Option(None, envvar="EVAL_JUDGE_MODEL_ID"),
    embedding_model_id: str | None = typer.Option(None, envvar="EVAL_EMBEDDING_MODEL_ID"),
    split: str = typer.Option("holdout", help="Split filter: holdout | dev | all"),
    concurrency: int = typer.Option(3, min=1, max=5),
    repeat_k: int = typer.Option(1, min=1, max=5),
    confirm_non_sandbox: bool = typer.Option(False, help="Acknowledge non-sandbox project"),
    skip_incompatible: bool = typer.Option(True, help="Skip incompatible capability cases"),
    position_swap: bool = typer.Option(False, help="Enable L2 Position Swap"),
    min_tsr: float = typer.Option(0.85, min=0.0, max=1.0),
    min_l1: float = typer.Option(0.95, min=0.0, max=1.0),
    max_loop_rate: float = typer.Option(0.05, min=0.0, max=1.0),
    max_p95_ttft_ms: int | None = typer.Option(None, min=100),
    max_total_cost_usd: float | None = typer.Option(None),
    max_avg_agent_cost_usd: float | None = typer.Option(None),
    poll_interval: float = typer.Option(3.0, min=0.2, max=60.0),
    timeout_sec: float = typer.Option(1800.0, min=5.0),
) -> None:
    """Run CI gate against live platform-api (default) or offline local cases file."""
    import os
    import time
    from eval_runner.engine.gates import evaluate_gate
    from eval_runner.targets.platform_client import StudioGateClient

    if cases_file is not None:
        raw_lines = [
            line.strip()
            for line in cases_file.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        cases = [(Case.model_validate_json(line), 1) for line in raw_lines]
        runner = ConcurrentEvalRunner(concurrency=concurrency)
        res = runner.run_batch(
            cases=cases,
            execute_fn=lambda c, k: Evidence(
                case_key=c.case_key, attempt_idx=k, final_answer="ok"
            ),
            limits=GateLimits(
                min_tsr=min_tsr,
                min_l1_pass_rate=min_l1,
                max_loop_rate=max_loop_rate,
                max_p95_ttft_ms=max_p95_ttft_ms,
                max_total_cost_usd=max_total_cost_usd,
                max_avg_agent_cost_usd=max_avg_agent_cost_usd,
            ),
        )
        typer.echo(json.dumps(res["gate"], ensure_ascii=False))
        raise typer.Exit(code=res["gate"]["exit_code"])

    resolved_api = (api_url or os.environ.get("PLATFORM_API_BASE_URL") or "").strip()
    missing = [
        name
        for name, val in [
            ("api-url", resolved_api),
            ("project-id", project_id),
            ("suite-id", suite_id),
            ("target-project-id", target_project_id),
            ("agent-id", agent_id),
            ("model-id", model_id),
        ]
        if not val
    ]
    if missing:
        raise typer.BadParameter(
            f"Live CI gate requires options ({', '.join(missing)}) or --cases-file for offline dry-check."
        )

    split_val = split if split in {"all", "dev", "holdout"} else "holdout"
    limits = GateLimits(
        min_tsr=min_tsr,
        min_l1_pass_rate=min_l1,
        max_loop_rate=max_loop_rate,
        max_p95_ttft_ms=max_p95_ttft_ms,
        max_total_cost_usd=max_total_cost_usd,
        max_avg_agent_cost_usd=max_avg_agent_cost_usd,
    )
    client = StudioGateClient(
        resolved_api,
        bearer_token=token,
        project_id=str(project_id),
    )

    try:
        resolved_ver_id = version_id
        if not resolved_ver_id:
            detail = client.get_suite_detail(str(suite_id))
            versions = detail.get("versions") or []
            if not versions:
                typer.echo(
                    json.dumps(
                        {"passed": False, "exit_code": 2, "reasons": ["suite_no_published_version"]},
                        ensure_ascii=False,
                    )
                )
                raise typer.Exit(code=2)
            resolved_ver_id = str(versions[0]["id"])

        readiness = client.check_readiness(
            {
                "suite_id": str(suite_id),
                "target_project_id": str(target_project_id),
                "agent_id": str(agent_id),
                "model_id": str(model_id),
                "judge_model_id": judge_model_id,
                "embedding_model_id": embedding_model_id,
                "split_filter": split_val,
            }
        )
        if not readiness.get("contract_ok", True) or readiness.get("missing_models"):
            typer.echo(
                json.dumps(
                    {
                        "passed": False,
                        "exit_code": 2,
                        "reasons": ["readiness_failed"],
                        "readiness": readiness,
                    },
                    ensure_ascii=False,
                )
            )
            raise typer.Exit(code=2)

        run_obj = client.create_run(
            {
                "suite_id": str(suite_id),
                "version_id": resolved_ver_id,
                "target_project_id": str(target_project_id),
                "agent_id": str(agent_id),
                "model_id": str(model_id),
                "judge_model_id": judge_model_id,
                "embedding_model_id": embedding_model_id,
                "mode": "regression",
                "concurrency": concurrency,
                "repeat_k": repeat_k,
                "confirm_non_sandbox": confirm_non_sandbox,
                "skip_incompatible": skip_incompatible,
                "judge_position_swap": position_swap,
                "split_filter": split_val,
            }
        )
        run_id = str(run_obj["id"])
        deadline = time.monotonic() + timeout_sec
        detail_run = run_obj
        case_records: list[dict[str, Any]] = []
        while True:
            polled = client.get_run(run_id)
            detail_run = polled.get("run") or detail_run
            case_records = polled.get("cases") or []
            status = str(detail_run.get("status") or "")
            if status in {"completed", "failed", "cancelled", "error"}:
                break
            if time.monotonic() >= deadline:
                typer.echo(
                    json.dumps(
                        {
                            "passed": False,
                            "exit_code": 2,
                            "run_id": run_id,
                            "status": status or "timeout",
                            "reasons": ["gate_poll_timeout"],
                        },
                        ensure_ascii=False,
                    )
                )
                raise typer.Exit(code=2)
            time.sleep(poll_interval)

        if str(detail_run.get("status")) in {"cancelled", "error"}:
            typer.echo(
                json.dumps(
                    {
                        "passed": False,
                        "exit_code": 2,
                        "run_id": run_id,
                        "status": detail_run.get("status"),
                        "reasons": [f"run_terminal_{detail_run.get('status')}"],
                    },
                    ensure_ascii=False,
                )
            )
            raise typer.Exit(code=2)

        summary = detail_run.get("summary_metrics") or {}
        decision = evaluate_gate(summary, case_records, limits=limits)
        typer.echo(
            json.dumps(
                {
                    "run_id": run_id,
                    "status": detail_run.get("status"),
                    "split": split_val,
                    "gate": decision,
                    "summary": summary,
                },
                ensure_ascii=False,
            )
        )
        raise typer.Exit(code=int(decision["exit_code"]))
    except typer.Exit:
        raise
    except Exception as exc:  # noqa: BLE001
        typer.echo(
            json.dumps(
                {"passed": False, "exit_code": 2, "reasons": [f"gate_infra_error:{exc}"]},
                ensure_ascii=False,
            )
        )
        raise typer.Exit(code=2)


@app.command("worker")
def run_worker(
    concurrency: int = typer.Option(3, min=1, max=5),
    loop: bool = typer.Option(False, help="Continuously poll database for queued runs"),
    once: bool = typer.Option(False, help="Poll and execute at most one queued run"),
    poll_interval: float = typer.Option(2.0, min=0.5, max=30.0),
    env_file: Path | None = typer.Option(None, help="Optional .env file to load"),
) -> None:
    """Start background evaluation worker loop (reads PLATFORM_API_DATABASE_URL)."""
    import os
    from eval_runner.worker import poll_and_execute_once, run_worker_loop

    if env_file and env_file.exists():
        for raw_line in env_file.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip("'").strip('"')
            if key and key not in os.environ:
                os.environ[key] = val

    if loop:
        run_worker_loop(poll_interval=poll_interval)
        return
    if once:
        res = poll_and_execute_once(
            os.environ["PLATFORM_API_DATABASE_URL"],
            base_url=os.environ.get("PLATFORM_API_BASE_URL", "http://127.0.0.1:2142"),
            internal_secret=os.environ.get("PLATFORM_API_RUNTIME_DELEGATION_SECRET"),
        )
        typer.echo(json.dumps(res or {"status": "idle"}, ensure_ascii=False))
        return
    typer.echo(f"eval-runner worker initialized (default_concurrency={concurrency})")


@app.command("patrol-tick")
def run_patrol_tick(
    env_file: Path | None = typer.Option(None, help="Optional .env file to load"),
) -> None:
    """Scan due patrol schedules once and dispatch them via platform-api."""
    import os
    from eval_runner.worker import poll_due_patrols_once

    if env_file and env_file.exists():
        for raw_line in env_file.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip("'").strip('"')
            if key and key not in os.environ:
                os.environ[key] = val

    results = poll_due_patrols_once(
        os.environ["PLATFORM_API_DATABASE_URL"],
        base_url=os.environ.get("PLATFORM_API_BASE_URL", "http://127.0.0.1:2142"),
        internal_secret=os.environ.get("PLATFORM_API_RUNTIME_DELEGATION_SECRET"),
    )
    typer.echo(json.dumps({"items": results}, ensure_ascii=False))

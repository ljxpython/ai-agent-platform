"""CLI entrypoint for standalone CI gates, worker polling, and patrols."""

from __future__ import annotations

import json
from pathlib import Path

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
    cases_file: Path = typer.Option(..., exists=True, help="JSONL or JSON list of Case specs"),
    concurrency: int = typer.Option(3, min=1, max=5),
) -> None:
    """Validate and dry-check a local suite file for CI gating."""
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
        limits=GateLimits(),
    )
    typer.echo(json.dumps(res["gate"], ensure_ascii=False))
    raise typer.Exit(code=res["gate"]["exit_code"])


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

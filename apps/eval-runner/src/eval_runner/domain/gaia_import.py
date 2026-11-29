"""GAIA Validation benchmark filtering, attachment encoding, and Case v3 importer."""

from __future__ import annotations

import base64
import re
from pathlib import Path
from typing import Any

import httpx

GAIA_FORMAT_PROMPT = (
    "Report your thoughts, and finish your answer with the following template: "
    "FINAL ANSWER: [YOUR FINAL ANSWER]. YOUR FINAL ANSWER should be a number OR "
    "as few words as possible OR a comma separated list of numbers and/or strings. "
    "If you are asked for a number, don't use comma to write your number neither use "
    "units such as $ or percent sign unless specified otherwise. If you are asked for "
    "a string, don't use articles, neither abbreviations (e.g. for cities), and write "
    "the digits in plain text unless specified otherwise."
)

TEXT_FIXTURE_EXTS = frozenset({".txt", ".csv", ".json", ".py", ".md"})
SUPPORTED_ATTACHMENT_EXTS = TEXT_FIXTURE_EXTS | frozenset(
    {".pdf", ".docx", ".xlsx", ".xls", ".png", ".jpg", ".jpeg", ".webp"}
)
IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp"})

_WEB_TOOL_PATTERN = re.compile(
    r"\b(web\s*browser|search\s*engine|google|wikipedia|youtube|internet|web\s*search|webpage|url)\b",
    flags=re.IGNORECASE,
)


def classify_gaia_batch(row: dict[str, Any]) -> tuple[str, str]:
    """Classify a GAIA row into batch1_offline_local, batch2_web_research, or batch3_unsupported_media."""
    file_name = str(row.get("file_name") or "").strip()
    if file_name:
        ext = Path(file_name).suffix.lower()
        if ext not in SUPPORTED_ATTACHMENT_EXTS:
            return "batch3_unsupported_media", f"unsupported_ext:{ext or '<none>'}"

    meta = row.get("Annotator Metadata") or {}
    tools_text = str(meta.get("Tools") or "")
    if _WEB_TOOL_PATTERN.search(tools_text):
        return "batch2_web_research", "requires_web_search"
    return "batch1_offline_local", "ok"


def convert_gaia_row_to_case(
    row: dict[str, Any],
    *,
    file_bytes: bytes | None = None,
    include_format_prompt: bool = True,
) -> dict[str, Any]:
    """Convert one GAIA row (and optional attachment bytes) to platform Case v3 import payload."""
    task_id = str(row["task_id"])
    level = str(row.get("Level") or "")
    question = str(row.get("Question") or "").strip()
    ground_truth = str(row.get("Final answer") or "").strip()
    file_name = str(row.get("file_name") or "").strip()
    meta = row.get("Annotator Metadata") or {}
    tools_text = str(meta.get("Tools") or "").lower()

    capabilities: list[str] = []
    if file_name or any(
        kw in tools_text for kw in ("python", "code", "excel", "spreadsheet", "calculator", "pdf")
    ):
        capabilities.append("workspace_files")
    modalities: list[str] = []
    if (file_name and Path(file_name).suffix.lower() in IMAGE_EXTS) or "image" in tools_text:
        modalities.append("images")

    fixture: dict[str, str] = {}
    prompt_parts = [question]
    if file_name:
        prompt_parts.append(f"Attached workspace file: {{{{{file_name}}}}}")
        if file_bytes is not None:
            ext = Path(file_name).suffix.lower()
            if ext in TEXT_FIXTURE_EXTS:
                try:
                    fixture[file_name] = file_bytes.decode("utf-8")
                except UnicodeDecodeError:
                    fixture[file_name] = "base64:" + base64.b64encode(file_bytes).decode("ascii")
            else:
                fixture[file_name] = "base64:" + base64.b64encode(file_bytes).decode("ascii")

    if include_format_prompt:
        prompt_parts.append(GAIA_FORMAT_PROMPT)

    metrics: list[dict[str, Any]] = [
        {
            "name": "gaia_exact_match",
            "threshold": 1.0,
            "hard_gate": True,
            "params": {"ground_truth": ground_truth},
        }
    ]
    if fixture:
        metrics.append({"name": "protected_unchanged", "threshold": 1.0, "hard_gate": True})

    return {
        "case_key": f"gaia-val-{task_id}",
        "split": "dev",
        "schema_version": "3",
        "required_capabilities": capabilities,
        "turns": [{"role": "user", "content": "\n\n".join(prompt_parts)}],
        "simulation": None,
        "expectations": {
            "expected_answer": ground_truth,
            "gaia_level": level,
            "gaia_answer": ground_truth,
        },
        "metrics": metrics,
        "metadata": {
            "access_policy": "workspace_write",
            "fixture": fixture,
            "benchmark": "GAIA",
            "gaia_level": level,
            "modalities": modalities,
        },
    }


def fetch_gaia_validation_rows(hf_token: str) -> list[dict[str, Any]]:
    """Fetch all GAIA 2023_all validation rows via Hugging Face Datasets Server API."""
    rows: list[dict[str, Any]] = []
    offset = 0
    page_size = 100
    headers = {"Authorization": f"Bearer {hf_token}"}
    with httpx.Client(timeout=30.0) as client:
        while True:
            resp = client.get(
                "https://datasets-server.huggingface.co/rows",
                params={
                    "dataset": "gaia-benchmark/GAIA",
                    "config": "2023_all",
                    "split": "validation",
                    "offset": offset,
                    "length": page_size,
                },
                headers=headers,
            )
            resp.raise_for_status()
            payload = resp.json()
            batch = [item["row"] for item in payload.get("rows") or []]
            if not batch:
                break
            rows.extend(batch)
            total = int(payload.get("num_rows_total") or len(rows))
            offset += len(batch)
            if offset >= total:
                break
    return rows


def fetch_gaia_attachment(hf_token: str, file_path: str) -> bytes:
    """Download one GAIA attachment file from Hugging Face dataset repo."""
    rel = file_path.lstrip("/")
    url = f"https://huggingface.co/datasets/gaia-benchmark/GAIA/resolve/main/{rel}"
    with httpx.Client(timeout=60.0, follow_redirects=True) as client:
        resp = client.get(url, headers={"Authorization": f"Bearer {hf_token}"})
        resp.raise_for_status()
        return resp.content

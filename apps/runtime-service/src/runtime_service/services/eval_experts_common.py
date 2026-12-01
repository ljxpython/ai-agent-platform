"""Shared internal HMAC client, safe AST calculator, and bundled skill helpers for eval experts."""

from __future__ import annotations

import ast
import hashlib
import hmac
import json
import operator
import os
import time
from importlib.resources import files
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx
from langchain_core.tools import ToolException

_ALLOWED_CALC_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
    ast.USub: operator.neg,
}

_ALLOWED_CALC_FUNCS = {
    "abs": abs,
    "round": lambda val, ndigits=0: round(val, int(ndigits)),
    "min": min,
    "max": max,
}


def _extract_http_error_detail(exc: httpx.HTTPStatusError) -> str:
    try:
        err_body = exc.response.json()
        err_obj = err_body.get("error") if isinstance(err_body, dict) else None
        if isinstance(err_obj, dict) and err_obj.get("message"):
            return str(err_obj["message"])
        if isinstance(err_body, dict) and err_body.get("detail"):
            return str(err_body["detail"])
    except ValueError:
        return exc.response.text[:300]
    return ""


def eval_internal_post(
    purpose: str,
    path: str,
    payload: dict[str, Any],
    *,
    client_cls: type[httpx.Client] = httpx.Client,
) -> dict[str, Any]:
    """Call platform-api /api/evaluation/internal/* via HMAC signature."""

    endpoint = urlsplit(os.getenv("PLATFORM_RUNTIME_MODEL_CONFIG_URL", ""))
    secret = os.getenv("PLATFORM_RUNTIME_DELEGATION_SECRET", "")
    if not endpoint.hostname or not secret:
        raise ToolException("eval_platform_internal_unconfigured")
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    stamp = str(int(time.time()))
    sig = hmac.new(
        secret.encode(),
        b"\n".join([purpose.encode(), stamp.encode(), body]),
        hashlib.sha256,
    ).hexdigest()
    url = urlunsplit((endpoint.scheme, endpoint.netloc, path, "", ""))
    try:
        with client_cls(timeout=30, follow_redirects=False, trust_env=False) as client:
            resp = client.post(
                url,
                content=body,
                headers={
                    "content-type": "application/json",
                    "x-eval-time": stamp,
                    "x-eval-signature": sig,
                },
            )
            resp.raise_for_status()
            return resp.json()
    except httpx.HTTPStatusError as exc:
        detail = _extract_http_error_detail(exc)
        msg = (
            f"HTTP {exc.response.status_code}: {detail}"
            if detail
            else f"HTTP {exc.response.status_code}"
        )
        raise ToolException(msg) from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise ToolException(f"eval_internal_unavailable:{type(exc).__name__}") from exc


def safe_eval_internal_post(
    purpose: str,
    path: str,
    payload: dict[str, Any],
    *,
    poster=eval_internal_post,
) -> dict[str, Any]:
    """Fail-soft wrapper returning structured error dict for expert tools."""

    try:
        return poster(purpose, path, payload)
    except ToolException as exc:
        return {"ok": False, "error": str(exc)}


def safe_calculate(expression: str) -> str:
    """Safely evaluate basic arithmetic expressions without eval(); raise ToolException on invalid input."""

    def _eval(node: ast.AST) -> float:
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.BinOp) and type(node.op) in _ALLOWED_CALC_OPS:
            return _ALLOWED_CALC_OPS[type(node.op)](_eval(node.left), _eval(node.right))
        if isinstance(node, ast.UnaryOp) and type(node.op) in _ALLOWED_CALC_OPS:
            return _ALLOWED_CALC_OPS[type(node.op)](_eval(node.operand))
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in _ALLOWED_CALC_FUNCS
            and not node.keywords
        ):
            fn = _ALLOWED_CALC_FUNCS[node.func.id]
            return float(fn(*(_eval(arg) for arg in node.args)))
        raise ValueError("unsupported_expression")

    try:
        tree = ast.parse(str(expression or "").strip(), mode="eval")
        return str(round(_eval(tree.body), 6))
    except (ValueError, SyntaxError, ZeroDivisionError, TypeError) as exc:
        raise ToolException(
            f"calculate_invalid_expression:{type(exc).__name__}: 仅支持四则运算、幂运算及 abs/round/min/max，不能传入变量或复杂语句。"
        ) from exc


def safe_calculate_batch(expressions: list[str]) -> list[dict[str, str]]:
    """Evaluate a list of arithmetic expressions cleanly in a single tool call."""

    return [
        {"expression": str(expr), "result": safe_calculate(str(expr))}
        for expr in expressions[:20]
    ]


def list_bundled_skills(package_name: str) -> list[dict[str, str]]:
    """List bundled Markdown skills under `<package_name>/skills/`."""

    root = Path(str(files(package_name).joinpath("skills")))
    out: list[dict[str, str]] = []
    if not root.is_dir():
        return out
    for p in sorted(root.glob("*.md")):
        lines = p.read_text(encoding="utf-8").splitlines()
        first_line = lines[0].lstrip("# ").strip() if lines else p.stem
        out.append({"topic": p.stem, "title": first_line})
    return out


def read_bundled_skill(package_name: str, topic: str) -> str:
    """Safely read one bundled skill Markdown file with traversal protection."""

    clean = str(topic or "").strip().removesuffix(".md")
    if not clean or "/" in clean or "\\" in clean or ".." in clean:
        raise ToolException(f"invalid_skill_topic:{topic}")
    root = Path(str(files(package_name).joinpath("skills")))
    target = root / f"{clean}.md"
    if not target.is_file():
        available = ", ".join(
            item["topic"] for item in list_bundled_skills(package_name)
        )
        raise ToolException(f"skill_not_found:{clean}; available=[{available}]")
    return target.read_text(encoding="utf-8")[:12000]

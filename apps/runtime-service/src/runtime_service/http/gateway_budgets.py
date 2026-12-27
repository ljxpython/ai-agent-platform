"""Signed, purpose-bound control-plane budget queries; no end-user authority."""

import asyncio
import os
from datetime import UTC, datetime
from typing import Literal

import psycopg
from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, ValidationError

from runtime_service.db.repositories.usage import _connection
from runtime_service.errors import RuntimeHttpError
from runtime_service.gateway_budget import ledger
from runtime_service.gateway_budget.contracts import PolicySnapshot
from runtime_service.gateway_budget.service import enabled
from runtime_service.gateway_budget.transport import decode, verify

router = APIRouter(prefix="/internal/budgets", tags=["gateway-budgets"])


class Query(BaseModel):
    model_config = ConfigDict(extra="forbid")
    snapshot: PolicySnapshot
    mode: Literal["sync", "status", "check"]
    project_id: str | None = None


def execute(query, nonce):
    snapshot = query.snapshot.model_dump(mode="json")
    if query.mode in {"sync", "check"}:
        states = ledger.synchronize(snapshot, project_id=query.project_id, nonce=nonce)
    else:
        at = datetime.now(UTC)
        states = []
        with _connection() as conn:
            ledger.locked(conn, snapshot["tenant_id"])
            conn.execute(
                "INSERT INTO runtime_budget_nonces(nonce) VALUES(%s)", (nonce,)
            )
            current = conn.execute(
                "SELECT revision FROM runtime_budget_tenants WHERE tenant_id=%s",
                (snapshot["tenant_id"],),
            ).fetchone()
            for policy in snapshot["policies"]:
                if policy.get("deleted_at"):
                    continue
                start, _ = ledger.window(policy["duration"]["unit"], at)
                row = conn.execute(
                    "SELECT * FROM runtime_budget_windows WHERE "
                    "(tenant_id,policy_id,definition_version,window_start)=(%s,%s,%s,%s)",
                    (
                        snapshot["tenant_id"],
                        policy["id"],
                        policy["definition_version"],
                        start,
                    ),
                ).fetchone()
                if row and current and current["revision"] == snapshot["revision"]:
                    states.append(ledger.status(conn, row, at))
    return {
        "version": 1,
        "tenant_id": snapshot["tenant_id"],
        "revision": snapshot["revision"],
        "states": states,
        "capabilities": {"gateway_budget": enabled(), "usage": True},
    }


@router.post("/query")
async def query_endpoint(request: Request):
    if not enabled():
        raise RuntimeHttpError(
            503,
            "gateway_budget_not_enabled",
            "Gateway budget service is not enabled",
            stage="http.gateway_budgets",
            retryable=False,
        )
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > 262144:
            raise RuntimeHttpError(
                413,
                "budget_body_too_large",
                "Budget query payload exceeds 256 KiB limit",
                stage="http.gateway_budgets",
                retryable=False,
            )
    try:
        if request.query_params:
            raise ValueError("unexpected_query")
        nonce = verify(
            os.getenv("PLATFORM_RUNTIME_DELEGATION_SECRET", ""),
            request.url.path,
            request.headers,
            bytes(body),
        )
        query = Query.model_validate(decode(body))
    except (ValueError, ValidationError) as exc:
        raise RuntimeHttpError(
            403,
            "budget_request_denied",
            "Budget request signature or payload rejected",
            error_type=type(exc).__name__,
            stage="http.gateway_budgets.auth",
            retryable=False,
        ) from exc
    try:
        return await asyncio.to_thread(execute, query, nonce)
    except psycopg.errors.UniqueViolation as exc:
        raise RuntimeHttpError(
            409,
            "budget_replay_denied",
            "Budget request nonce was already consumed",
            error_type=type(exc).__name__,
            stage="http.gateway_budgets.execute",
            retryable=False,
        ) from exc
    except (psycopg.Error, ValueError) as exc:
        raise RuntimeHttpError(
            503,
            "budget_accounting_unavailable",
            "Budget accounting storage is temporarily unavailable",
            error_type=type(exc).__name__,
            stage="http.gateway_budgets.execute",
            retryable=True,
        ) from exc

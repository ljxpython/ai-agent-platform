"""Bounded provider reads; no caller-controlled URL, scope or credentials."""

import asyncio
import json
import logging
from uuid import UUID

import httpx

from platform_api.core.errors import NotFoundError, PlatformApiError

logger = logging.getLogger(__name__)


class KnowledgeClient:
    def __init__(self, http: httpx.AsyncClient):
        self.http = http

    async def get(self, connection, path: str, params: dict | None = None):
        try:
            async with (
                asyncio.timeout(10),
                self.http.stream(
                    "GET",
                    connection.base_url + "/internal/knowledge/" + path,
                    params=params,
                    headers={"Authorization": "Bearer " + connection.token},
                ) as response,
            ):
                if response.status_code == 404:
                    raise NotFoundError(
                        code="knowledge_not_found",
                        message="Knowledge resource not found",
                    )
                response.raise_for_status()
                raw = bytearray()
                async for chunk in response.aiter_bytes():
                    raw.extend(chunk)
                    if len(raw) > 1024 * 1024:
                        raise ValueError("knowledge_response_too_large")
                return json.loads(raw)
        except (httpx.HTTPError, ValueError, TimeoutError) as exc:
            raise PlatformApiError(
                code="knowledge_unavailable",
                status_code=502,
                message="Knowledge service unavailable",
            ) from exc


async def sync_project_workspace_meta(
    http: httpx.AsyncClient | None,
    settings,
    *,
    tenant_id: str,
    project_id: str,
    name: str,
    description: str = "",
) -> bool:
    """Best-effort sync of project display metadata to LightRAG gateway; never fails caller."""
    if http is None or settings is None:
        return False
    base_url = (
        (getattr(settings, "knowledge_gateway_base_url", "") or "").strip().rstrip("/")
    )
    secret = (getattr(settings, "knowledge_secret", "") or "").strip()
    clean_name = (name or "").strip()
    if not base_url or not secret or not clean_name:
        return False

    from platform_api.modules.knowledge.authorization import mint_knowledge_jwt

    try:
        kb_id = "kb_" + UUID(str(project_id)).hex
        token = mint_knowledge_jwt(
            secret=secret,
            tenant_id=tenant_id or "__default",
            project_id=str(project_id),
            knowledge_base_id=kb_id,
            project_name=clean_name,
        )
        async with asyncio.timeout(2.5):
            resp = await http.post(
                f"{base_url}/internal/knowledge/workspace-meta",
                headers={"Authorization": f"Bearer {token}"},
                json={"name": clean_name, "description": (description or "").strip()},
            )
            return resp.status_code < 400
    except Exception as exc:
        logger.warning(
            "Best-effort knowledge workspace metadata sync failed for project %s: %s",
            project_id,
            exc,
        )
        return False

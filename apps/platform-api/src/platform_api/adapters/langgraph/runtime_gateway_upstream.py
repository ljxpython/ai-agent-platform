from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Mapping
from typing import Any

from platform_api.adapters.langgraph.graphs_sdk_adapter import LangGraphGraphsSdkAdapter
from platform_api.adapters.langgraph.runs_sdk_adapter import LangGraphRunsSdkAdapter
from platform_api.adapters.langgraph.runtime_client import LangGraphRuntimeClient
from platform_api.adapters.langgraph.threads_sdk_adapter import (
    LangGraphThreadsSdkAdapter,
)
from platform_api.core.errors import PlatformApiError, UpstreamServiceError
from platform_api.modules.runtime_gateway.application.ports import BinaryPayload


class LangGraphRuntimeGatewayUpstream:
    async def usage_analytics(
        self, payload: dict, *, secret: str, runs: bool = False, path: str | None = None
    ):
        import hashlib
        import hmac
        import json
        import time

        if len(secret.encode()) < 32:
            raise PlatformApiError(
                code="usage_query_not_configured",
                status_code=503,
                message="Usage query authentication is not configured",
            )
        if path is None:
            path = "/internal/usage/runs/query" if runs else "/internal/usage/aggregate"
        body = json.dumps(
            payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode()
        stamp = str(int(time.time()))
        signature = hmac.new(
            secret.encode(),
            f"usage-query/v1\n{stamp}\nPOST\n{path}\n".encode() + body,
            hashlib.sha256,
        ).hexdigest()
        client = LangGraphRuntimeClient(base_url=self._base_url, timeout_seconds=5)
        try:
            async with asyncio.timeout(5):
                return await client.request_json(
                    "POST",
                    path,
                    body_bytes=body,
                    forwarded_headers={
                        "content-type": "application/json",
                        "x-usage-query-timestamp": stamp,
                        "x-usage-query-signature": "sha256=" + signature,
                        "x-request-id": payload["request_id"],
                    },
                )
        except TimeoutError as exc:
            raise UpstreamServiceError(
                upstream="langgraph",
                status_code=504,
                code="langgraph_upstream_timeout",
                message="Usage query timed out",
            ) from exc
        except PlatformApiError as exc:
            if exc.code in {
                "usage_aggregate_range_exceeded",
                "invalid_usage_analytics_query",
            }:
                raise
            if exc.status_code < 500:
                raise PlatformApiError(
                    code="usage_backend_rejected",
                    status_code=502,
                    message="Runtime rejected the platform usage query",
                ) from exc
            raise

    def __init__(
        self,
        *,
        base_url: str,
        timeout_seconds: float,
        api_key: str | None = None,
        forwarded_headers: Mapping[str, str] | None = None,
    ) -> None:
        self._base_url = base_url
        self._api_key = api_key
        self._timeout_seconds = timeout_seconds
        self._forwarded_headers = dict(forwarded_headers or {})
        self._http = LangGraphRuntimeClient(
            base_url=base_url,
            timeout_seconds=timeout_seconds,
            api_key=api_key,
            forwarded_headers=forwarded_headers,
        )
        self._graphs = LangGraphGraphsSdkAdapter(
            base_url=base_url,
            api_key=api_key,
            timeout_seconds=timeout_seconds,
            forwarded_headers=forwarded_headers,
        )
        self._threads = LangGraphThreadsSdkAdapter(
            base_url=base_url,
            api_key=api_key,
            timeout_seconds=timeout_seconds,
            forwarded_headers=forwarded_headers,
        )
        self._runs = LangGraphRunsSdkAdapter(
            base_url=base_url,
            api_key=api_key,
            timeout_seconds=timeout_seconds,
            forwarded_headers=forwarded_headers,
        )

    def with_forwarded_headers(
        self, forwarded_headers: Mapping[str, str]
    ) -> LangGraphRuntimeGatewayUpstream:
        """Return a request-scoped upstream with a freshly minted delegation."""
        headers = dict(self._forwarded_headers)
        headers.update(forwarded_headers)
        return LangGraphRuntimeGatewayUpstream(
            base_url=self._base_url,
            api_key=self._api_key,
            timeout_seconds=self._timeout_seconds,
            forwarded_headers=headers,
        )

    async def get_info(self) -> dict[str, Any]:
        return await self._http.require_json("GET", "/info")

    async def create_run_with_acceptance(
        self,
        thread_id: str,
        body_bytes: bytes,
        idempotency_key: str,
        request_digest: str,
    ):
        return await self._runs.acceptance(
            "POST", thread_id, idempotency_key, request_digest, body_bytes
        )

    async def get_run_acceptance(
        self, thread_id: str, idempotency_key: str, request_digest: str
    ):
        return await self._runs.acceptance(
            "GET", thread_id, idempotency_key, request_digest
        )

    async def cron_request(
        self,
        method: str,
        suffix: str = "",
        *,
        payload: dict | None = None,
        thread_id: str | None = None,
    ) -> Any:
        from urllib.parse import quote

        path = (
            f"/threads/{quote(thread_id, safe='')}/runs/crons"
            if thread_id
            else "/runs/crons"
        )
        if suffix:
            path += "/" + quote(suffix, safe="")
        return await self._http.request_json(method, path, payload=payload)

    async def cron_preview(self, payload: dict) -> dict:
        return await self._http.require_json(
            "POST", "/internal/crons/preview", payload=payload
        )

    async def cron_runs(self, task_id: str, *, limit: int, offset: int) -> dict:
        from urllib.parse import quote

        return await self._http.require_json(
            "GET",
            f"/internal/crons/{quote(task_id, safe='')}/runs",
            params={"limit": limit, "offset": offset},
        )

    async def terminal_request(
        self,
        thread_id: str,
        action: str,
        *,
        terminal_id: str | None = None,
        payload: dict | None = None,
        offset: int = 0,
    ) -> dict:
        from urllib.parse import quote

        methods = {
            "create": "POST",
            "list": "GET",
            "output": "GET",
            "input": "POST",
            "resize": "POST",
            "close": "DELETE",
        }
        if action not in methods:
            raise ValueError("invalid_terminal_action")
        path = f"/internal/threads/{quote(thread_id, safe='')}/terminals"
        if action not in {"create", "list"}:
            path += "/" + quote(terminal_id or "", safe="")
            if action != "close":
                path += "/" + action
        return await self._http.require_json(
            methods[action],
            path,
            payload=payload,
            params={"offset": offset} if action == "output" else None,
        )

    async def workspace_json(
        self, thread_id: str, resource: str, params: dict[str, Any]
    ) -> dict[str, Any]:
        from urllib.parse import quote

        if resource not in {"workspace/tree", "artifacts"}:
            raise ValueError("invalid_workspace_resource")
        return await self._http.require_json(
            "GET",
            f"/internal/threads/{quote(thread_id, safe='')}/{resource}",
            params=params,
        )

    async def workspace_file(
        self, thread_id: str, resource: str, path: str
    ) -> BinaryPayload:
        from urllib.parse import quote

        if resource not in {"workspace/content", "workspace/preview"}:
            raise ValueError("invalid_workspace_resource")
        return await self._http.read_file(
            f"/internal/threads/{quote(thread_id, safe='')}/{resource}",
            params={"path": path},
        )

    async def workspace_zip(self, thread_id: str) -> BinaryPayload:
        from urllib.parse import quote

        return await self._http.read_file(
            f"/internal/threads/{quote(thread_id, safe='')}/workspace/zip"
        )

    async def fork_thread_workspace(
        self, target_thread_id: str, source_thread_id: str
    ) -> dict[str, Any]:
        from urllib.parse import quote

        return await self._http.require_json(
            "POST",
            f"/internal/threads/{quote(target_thread_id, safe='')}/workspace/fork",
            payload={"source_thread_id": source_thread_id},
        )

    async def dear_skills(
        self, method: str, suffix: str = "", *, payload=None, params=None
    ):
        return await self._http.request_json(
            method, "/internal/dear/skills" + suffix, payload=payload, params=params
        )

    async def dear_memory(self, *, payload: dict | None = None) -> dict:
        try:
            return await self._http.require_json(
                "GET" if payload is None else "POST",
                "/internal/dear/memory",
                payload=payload,
            )
        except PlatformApiError as exc:
            allowed = {
                "memory_revision_conflict",
                "memory_not_found",
                "memory_expired",
                "memory_duplicate_fact",
                "memory_capacity_exceeded",
                "memory_maintenance_required",
                "memory_storage_unavailable",
                "dear_governance_disabled",
                "dear_memory_scope_denied",
                "runtime.tool.not_allowed",
                "runtime_delegation_rejected",
                "langgraph_upstream_request_failed",
                "langgraph_upstream_unavailable",
                "langgraph_upstream_timeout",
            }
            code = (
                "validation_failed"
                if exc.status_code == 422
                else exc.code
                if exc.code in allowed
                else "memory_upstream_error"
            )
            raise PlatformApiError(
                code=code,
                status_code=exc.status_code,
                message="Memory request failed",
                details=exc.details,
                extra={
                    key: exc.extra[key]
                    for key in ("upstream", "upstream_status_code")
                    if key in exc.extra
                },
            ) from exc

    async def dear_governance(
        self,
        thread_id: str,
        resource: str,
        *,
        payload: dict | None = None,
        query: str = "",
    ) -> dict:
        from urllib.parse import quote

        return await self._http.require_json(
            "GET" if payload is None else "POST",
            f"/internal/threads/{quote(thread_id, safe='')}/dear/{resource}",
            payload=payload,
            params={"query": query}
            if resource == "memory" and payload is None
            else None,
        )

    async def get_graph_capabilities(self, graph_id: str) -> dict[str, Any]:
        from urllib.parse import quote

        return await self._http.require_json(
            "GET", f"/internal/capabilities/graphs/{quote(graph_id, safe='')}"
        )

    async def search_graphs(self, payload: dict[str, Any] | None = None) -> Any:
        return await self._graphs.search(payload)

    async def count_graphs(self, payload: dict[str, Any] | None = None) -> Any:
        return await self._graphs.count(payload)

    async def create_thread(self, payload: dict[str, Any] | None = None) -> Any:
        return await self._http.require_json("POST", "/threads", payload=payload)

    async def search_threads(self, payload: dict[str, Any] | None = None) -> Any:
        return await self._threads.search(payload)

    async def count_threads(self, payload: dict[str, Any] | None = None) -> Any:
        return await self._threads.count(payload)

    async def enqueue_thread_message(
        self, thread_id: str, payload: dict[str, Any]
    ) -> Any:
        """Forward a running-thread message through the scoped Runtime delegation."""
        return await self._http.require_json(
            "POST", f"/internal/threads/{thread_id}/messages", payload=payload
        )

    async def list_thread_messages(
        self, thread_id: str, *, pending_only: bool = False
    ) -> Any:
        return await self._http.require_json(
            "GET",
            f"/internal/threads/{thread_id}/messages",
            params={"pending_only": "true"} if pending_only else None,
        )

    async def get_thread(self, thread_id: str) -> dict[str, Any]:
        value = await self._threads.get(thread_id)
        if isinstance(value, dict):
            return value
        raise PlatformApiError(
            code="langgraph_upstream_invalid_response",
            status_code=502,
            message="LangGraph upstream returned an invalid thread payload",
        )

    async def delete_thread(self, thread_id: str) -> Any:
        return await self._http.request_json("DELETE", f"/threads/{thread_id}")

    async def touch_thread(self, thread_id: str) -> Any:
        return await self._http.require_json(
            "POST", f"/threads/{thread_id}/touch", payload={}
        )

    async def set_thread_retention(self, thread_id: str, policy: dict) -> Any:
        return await self._http.require_json(
            "PATCH", f"/threads/{thread_id}/retention", payload={"policy": policy}
        )

    async def update_thread(self, thread_id: str, payload: dict[str, Any]) -> Any:
        return await self._threads.update(thread_id, payload)

    async def compare_thread_metadata(
        self, thread_id: str, *, metadata: dict[str, Any], expected: dict[str, Any]
    ) -> dict[str, Any]:
        from urllib.parse import quote

        return await self._http.require_json(
            "PATCH",
            f"/threads/{quote(thread_id, safe='')}/metadata/cas",
            payload={"metadata": metadata, "if_metadata": expected},
        )

    async def summarize_thread_title(
        self, thread_id: str, payload: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        from urllib.parse import quote

        return await self._http.require_json(
            "POST",
            f"/internal/threads/{quote(thread_id, safe='')}/title/summarize",
            payload=payload or {},
        )

    async def generate_suggestions(
        self, thread_id: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        from urllib.parse import quote

        return await self._http.require_json(
            "POST",
            f"/internal/threads/{quote(thread_id, safe='')}/suggestions",
            payload=payload,
        )

    async def get_thread_state(
        self,
        thread_id: str,
        payload: dict[str, Any] | None = None,
    ) -> Any:
        return await self._threads.get_state(thread_id, payload)

    async def update_thread_state(
        self,
        thread_id: str,
        payload: dict[str, Any] | None = None,
    ) -> Any:
        return await self._threads.update_state(thread_id, payload)

    async def get_thread_history(
        self,
        thread_id: str,
        payload: dict[str, Any] | None = None,
    ) -> Any:
        return await self._threads.get_history(thread_id, payload)

    async def create_thread_run(
        self,
        thread_id: str,
        payload: dict[str, Any] | None = None,
    ) -> Any:
        return await self._runs.create(thread_id, payload or {})

    async def stream_thread_run(
        self,
        thread_id: str,
        payload: dict[str, Any] | None = None,
    ) -> AsyncIterator[bytes]:
        return await self._runs.stream(thread_id, payload or {})

    async def send_thread_command(
        self,
        thread_id: str,
        payload: dict[str, Any],
    ) -> Any:
        return await self._http.request_json(
            "POST",
            f"/threads/{thread_id}/commands",
            payload=payload,
        )

    async def stream_thread_events(
        self,
        thread_id: str,
        payload: dict[str, Any],
    ) -> AsyncIterator[bytes]:
        return await self._http.stream(
            "POST",
            f"/threads/{thread_id}/stream/events",
            payload=payload,
        )

    async def get_thread_run(self, thread_id: str, run_id: str) -> Any:
        return await self._runs.get(thread_id, run_id)

    async def get_execution_evidence(
        self, thread_id: str, run_id: str
    ) -> dict[str, Any]:
        from urllib.parse import quote

        return await self._http.require_json(
            "GET",
            f"/internal/threads/{quote(thread_id, safe='')}/runs/{quote(run_id, safe='')}/execution-evidence",
        )

    async def get_run_diagnostics(self, thread_id: str, run_id: str) -> dict[str, Any]:
        from urllib.parse import quote

        return await self._http.require_json(
            "GET",
            f"/internal/threads/{quote(thread_id, safe='')}/runs/{quote(run_id, safe='')}/diagnostics",
        )

    async def get_thread_traces(self, thread_id: str) -> dict[str, Any]:
        from urllib.parse import quote

        return await self._http.require_json(
            "GET",
            f"/internal/threads/{quote(thread_id, safe='')}/traces",
        )

    async def get_run_trace_spans(
        self,
        thread_id: str,
        run_id: str,
        *,
        focus: str = "waterfall",
        span_id: str = "",
        offset: int = 0,
        limit: int = 12000,
    ) -> dict[str, Any]:
        from urllib.parse import quote

        return await self._http.require_json(
            "GET",
            f"/internal/threads/{quote(thread_id, safe='')}/runs/{quote(run_id, safe='')}/trace-spans",
            params={
                "focus": focus,
                "span_id": span_id,
                "offset": offset,
                "limit": limit,
            },
        )

    async def stop_thread(self, thread_id: str, key: str) -> dict[str, Any]:
        return await self._http.require_json(
            "POST",
            f"/internal/threads/{thread_id}/cancel",
            payload={},
            forwarded_headers={"Idempotency-Key": key},
        )

    async def get_stop_request(self, thread_id: str, stop_id: str) -> dict[str, Any]:
        return await self._http.require_json(
            "GET", f"/internal/threads/{thread_id}/stop-requests/{stop_id}"
        )

    async def list_stop_requests(self, thread_id: str, params: dict) -> dict[str, Any]:
        return await self._http.require_json(
            "GET", f"/internal/threads/{thread_id}/stop-requests", params=params
        )

    async def list_background_tasks(self, thread_id: str, params: dict) -> dict:
        return await self._http.require_json(
            "GET", f"/internal/threads/{thread_id}/background-tasks", params=params
        )

    async def get_background_task(self, thread_id: str, task_id: str) -> dict:
        return await self._http.require_json(
            "GET", f"/internal/threads/{thread_id}/background-tasks/{task_id}"
        )

    async def get_background_output(self, thread_id: str, task_id: str) -> dict:
        return await self._http.require_json(
            "GET", f"/internal/threads/{thread_id}/background-tasks/{task_id}/output"
        )

    async def cancel_background_task(
        self, thread_id: str, task_id: str, key: str
    ) -> dict:
        return await self._http.require_json(
            "POST",
            f"/internal/threads/{thread_id}/background-tasks/{task_id}/cancel",
            payload={},
            forwarded_headers={"Idempotency-Key": key},
        )

    async def list_thread_runs(
        self,
        thread_id: str,
        params: dict[str, Any] | None = None,
    ) -> Any:
        return await self._runs.list(thread_id, params)

    async def get_run_usage(
        self, thread_id: str, run_id: str, params: dict
    ) -> dict[str, Any]:
        from urllib.parse import quote

        return await self._http.require_json(
            "GET",
            f"/internal/threads/{quote(thread_id, safe='')}/runs/{quote(run_id, safe='')}/usage",
            params=params,
        )

    async def get_thread_usage(self, thread_id: str, params: dict) -> dict[str, Any]:
        from urllib.parse import quote

        return await self._http.require_json(
            "GET",
            f"/internal/threads/{quote(thread_id, safe='')}/usage",
            params=params,
        )

    async def manage_thread_run_queue(
        self, thread_id: str, payload: dict[str, Any]
    ) -> Any:
        return await self._http.require_json(
            "POST", f"/threads/{thread_id}/runs/queue", payload=payload
        )

    async def delete_thread_run(self, thread_id: str, run_id: str) -> Any:
        return await self._runs.delete(thread_id, run_id)

    async def join_thread_run(self, thread_id: str, run_id: str) -> Any:
        return await self._runs.join(thread_id, run_id)

    async def join_thread_run_stream(
        self,
        thread_id: str,
        run_id: str,
        params: dict[str, Any] | None = None,
    ) -> AsyncIterator[bytes]:
        return await self._runs.join_stream(thread_id, run_id, params)

    async def cancel_thread_run(
        self,
        thread_id: str,
        run_id: str,
        payload: dict[str, Any] | None = None,
    ) -> Any:
        return await self._runs.cancel(thread_id, run_id, payload)

    async def upload_thread_image(
        self,
        *,
        graph_id: str,
        thread_id: str,
        sha256: str,
        content_type: str,
        content_length: int,
        body: AsyncIterator[bytes],
        file_name: str | None = None,
    ) -> dict[str, Any]:
        return await self._http.upload_image(
            f"/internal/threads/{thread_id}/images/uploads/{sha256}",
            body=body,
            content_type=content_type,
            content_length=content_length,
            params={"file_name": file_name} if file_name is not None else None,
        )

    async def read_thread_image(
        self,
        *,
        graph_id: str,
        thread_id: str,
        path: str,
    ) -> BinaryPayload:
        return await self._http.read_image(
            f"/internal/threads/{thread_id}/images/content",
            params={"path": path},
        )

    async def upload_thread_file(
        self,
        *,
        graph_id: str,
        thread_id: str,
        sha256: str,
        content_type: str,
        content_length: int,
        body: AsyncIterator[bytes],
        file_name: str | None = None,
        raw: bool = False,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {}
        if file_name:
            params["file_name"] = file_name
        if raw:
            params["raw"] = "true"
        return await self._http.upload_file(
            f"/internal/threads/{thread_id}/files/uploads/{sha256}",
            body=body,
            content_type=content_type,
            content_length=content_length,
            params=params or None,
        )

    async def read_thread_file(
        self,
        *,
        graph_id: str,
        thread_id: str,
        path: str,
    ) -> BinaryPayload:
        return await self._http.read_file(
            f"/internal/threads/{thread_id}/files/content",
            params={"path": path},
        )

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True)
class BinaryPayload:
    body: AsyncIterator[bytes]
    content_type: str
    content_length: int | None = None
    etag: str | None = None
    cache_control: str | None = None
    content_disposition: str | None = None


class RuntimeGatewayUpstreamProtocol(Protocol):
    async def create_run_with_acceptance(
        self,
        thread_id: str,
        body_bytes: bytes,
        idempotency_key: str,
        request_digest: str,
    ) -> dict: ...
    async def get_run_acceptance(
        self, thread_id: str, idempotency_key: str, request_digest: str
    ) -> dict: ...
    async def list_thread_messages(
        self, thread_id: str, *, pending_only: bool = False
    ) -> Any: ...
    async def dear_memory(self, *, payload: dict | None = None) -> dict: ...
    async def dear_skills(
        self, method: str, suffix: str = "", *, payload=None, params=None
    ): ...

    async def dear_governance(
        self,
        thread_id: str,
        resource: str,
        *,
        payload: dict | None = None,
        query: str = "",
    ) -> dict: ...

    async def get_info(self) -> dict[str, Any]: ...

    async def search_graphs(self, payload: dict[str, Any] | None = None) -> Any: ...

    async def count_graphs(self, payload: dict[str, Any] | None = None) -> Any: ...

    async def create_thread(self, payload: dict[str, Any] | None = None) -> Any: ...

    async def search_threads(self, payload: dict[str, Any] | None = None) -> Any: ...

    async def count_threads(self, payload: dict[str, Any] | None = None) -> Any: ...

    async def get_thread(self, thread_id: str) -> dict[str, Any]: ...

    async def delete_thread(self, thread_id: str) -> Any: ...

    async def touch_thread(self, thread_id: str) -> Any: ...

    async def set_thread_retention(self, thread_id: str, policy: dict) -> Any: ...

    async def update_thread(self, thread_id: str, payload: dict[str, Any]) -> Any: ...

    async def compare_thread_metadata(
        self, thread_id: str, *, metadata: dict[str, Any], expected: dict[str, Any]
    ) -> dict[str, Any]: ...

    async def summarize_thread_title(
        self,
        thread_id: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]: ...

    async def generate_suggestions(
        self,
        thread_id: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]: ...

    async def get_thread_state(
        self,
        thread_id: str,
        payload: dict[str, Any] | None = None,
    ) -> Any: ...

    async def update_thread_state(
        self,
        thread_id: str,
        payload: dict[str, Any] | None = None,
    ) -> Any: ...

    async def get_thread_history(
        self,
        thread_id: str,
        payload: dict[str, Any] | None = None,
    ) -> Any: ...

    async def create_thread_run(
        self,
        thread_id: str,
        payload: dict[str, Any] | None = None,
    ) -> Any: ...

    async def stream_thread_run(
        self,
        thread_id: str,
        payload: dict[str, Any] | None = None,
    ) -> AsyncIterator[bytes]: ...

    async def send_thread_command(
        self,
        thread_id: str,
        payload: dict[str, Any],
    ) -> Any: ...

    async def stream_thread_events(
        self,
        thread_id: str,
        payload: dict[str, Any],
    ) -> AsyncIterator[bytes]: ...

    async def get_graph_capabilities(self, graph_id: str) -> dict[str, Any]: ...

    async def get_thread_run(self, thread_id: str, run_id: str) -> Any: ...

    async def get_run_diagnostics(
        self, thread_id: str, run_id: str
    ) -> dict[str, Any]: ...

    async def get_thread_traces(self, thread_id: str) -> dict[str, Any]: ...

    async def get_run_trace_spans(
        self,
        thread_id: str,
        run_id: str,
        *,
        focus: str = "waterfall",
        span_id: str = "",
        offset: int = 0,
        limit: int = 12000,
    ) -> dict[str, Any]: ...

    async def get_execution_evidence(
        self, thread_id: str, run_id: str
    ) -> dict[str, Any]: ...

    async def get_run_usage(
        self, thread_id: str, run_id: str, params: dict
    ) -> dict[str, Any]: ...

    async def get_thread_usage(
        self, thread_id: str, params: dict
    ) -> dict[str, Any]: ...

    async def stop_thread(self, thread_id: str, key: str) -> dict[str, Any]: ...

    async def get_stop_request(
        self, thread_id: str, stop_id: str
    ) -> dict[str, Any]: ...

    async def list_stop_requests(
        self, thread_id: str, params: dict
    ) -> dict[str, Any]: ...

    async def list_background_tasks(self, thread_id: str, params: dict) -> dict: ...
    async def get_background_task(self, thread_id: str, task_id: str) -> dict: ...
    async def get_background_output(self, thread_id: str, task_id: str) -> dict: ...
    async def cancel_background_task(
        self, thread_id: str, task_id: str, key: str
    ) -> dict: ...

    async def list_thread_runs(
        self,
        thread_id: str,
        params: dict[str, Any] | None = None,
    ) -> Any: ...

    async def delete_thread_run(self, thread_id: str, run_id: str) -> Any: ...

    async def join_thread_run(self, thread_id: str, run_id: str) -> Any: ...

    async def join_thread_run_stream(
        self,
        thread_id: str,
        run_id: str,
        params: dict[str, Any] | None = None,
    ) -> AsyncIterator[bytes]: ...

    async def cancel_thread_run(
        self,
        thread_id: str,
        run_id: str,
        payload: dict[str, Any] | None = None,
    ) -> Any: ...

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
    ) -> dict[str, Any]: ...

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
    ) -> dict[str, Any]: ...

    async def read_thread_file(
        self,
        *,
        graph_id: str,
        thread_id: str,
        path: str,
    ) -> BinaryPayload: ...

    async def workspace_json(
        self, thread_id: str, resource: str, params: dict[str, Any]
    ) -> dict[str, Any]: ...

    async def workspace_file(
        self, thread_id: str, resource: str, path: str
    ) -> BinaryPayload: ...
    async def workspace_zip(self, thread_id: str) -> BinaryPayload: ...
    async def fork_thread_workspace(
        self, target_thread_id: str, source_thread_id: str
    ) -> dict[str, Any]: ...

    async def terminal_request(
        self,
        thread_id: str,
        action: str,
        *,
        terminal_id: str | None = None,
        payload: dict | None = None,
        offset: int = 0,
    ) -> dict: ...

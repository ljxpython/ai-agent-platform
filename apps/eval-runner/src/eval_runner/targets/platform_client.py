"""Platform HTTP client for target snapshots, SSE runs, and judge model resolution."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import httpx

from eval_runner.targets.sse_probe import SseProbeResult, probe_sse_stream


def _extract_http_error_detail(resp: httpx.Response | None, fallback: Exception) -> tuple[int | None, str]:
    """Extract structured HTTP status, error code, message and request_id from platform error responses."""
    if resp is None:
        return None, f"[{type(fallback).__name__}] {str(fallback) or 'http_request_failed'}"
    status = resp.status_code
    code = ""
    message = ""
    req_id = resp.headers.get("x-request-id") or ""
    try:
        data = resp.json()
        if isinstance(data, dict):
            err_obj = data.get("error") if isinstance(data.get("error"), dict) else data
            code = str(err_obj.get("code") or data.get("code") or "")
            message = str(err_obj.get("message") or data.get("detail") or data.get("message") or "")
    except Exception:  # noqa: BLE001
        try:
            message = (resp.text or "").strip()[:300]
        except Exception:  # noqa: BLE001
            message = ""
    parts = [f"[http_{status}]"]
    if code:
        parts.append(code + (":" if message else ""))
    if message:
        parts.append(message)
    elif not code:
        parts.append(resp.reason_phrase or "HTTP error")
    if req_id:
        parts.append(f"(request_id={req_id})")
    return status, " ".join(parts)


@dataclass
class PlatformModelConnection:
    model_id: str
    provider: str
    base_url: str
    protocol: str
    model: str
    api_key: str
    context_window_tokens: int | None = None
    pricing: dict[str, Any] | None = None


def sign_internal_payload(secret: str, purpose: str, body_bytes: bytes) -> dict[str, str]:
    stamp = str(int(time.time()))
    message = b"\n".join([purpose.encode(), stamp.encode(), body_bytes])
    sig = hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()
    return {
        "content-type": "application/json",
        "x-eval-time": stamp,
        "x-eval-signature": sig,
    }


class PlatformModelResolver:
    """Resolve platform-configured LLM & Embedding connections via internal HMAC API."""

    def __init__(self, base_url: str, internal_secret: str, timeout: float = 15.0):
        self.base_url = base_url.rstrip("/")
        self.internal_secret = internal_secret
        self.timeout = timeout

    def resolve(self, *, project_id: str, model_id: str) -> PlatformModelConnection:
        body = json.dumps(
            {"project_id": project_id, "model_id": model_id},
            separators=(",", ":"),
        ).encode()
        headers = sign_internal_payload(
            self.internal_secret, "judge-model-config", body
        )
        with httpx.Client(timeout=self.timeout, trust_env=False) as client:
            resp = client.post(
                f"{self.base_url}/api/evaluation/internal/judge-model-config",
                content=body,
                headers=headers,
            )
            resp.raise_for_status()
            data = resp.json()
        return PlatformModelConnection(
            model_id=str(data["model_id"]),
            provider=data["provider"],
            base_url=data["base_url"].rstrip("/"),
            protocol=data["protocol"],
            model=data["model"],
            api_key=data["api_key"],
            context_window_tokens=data.get("context_window_tokens"),
            pricing=data.get("pricing"),
        )


class AgentTargetDriver:
    """Drive target Agents over Platform API with SSE TTFT probing."""

    def __init__(
        self,
        base_url: str,
        *,
        bearer_token: str,
        timeout: float = 180.0,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.base_url = base_url.rstrip("/")
        self.bearer_token = bearer_token
        self.timeout = timeout
        self.clock = clock

    def _headers(self, project_id: str, extra: dict[str, str] | None = None) -> dict[str, str]:
        base = {
            "authorization": f"Bearer {self.bearer_token}",
            "x-project-id": project_id,
            "content-type": "application/json",
        }
        if extra:
            base.update(extra)
        return base

    def create_thread(self, *, project_id: str, metadata: dict[str, Any] | None = None) -> str:
        with httpx.Client(timeout=30.0, trust_env=False) as client:
            resp = client.post(
                f"{self.base_url}/api/langgraph/threads",
                headers=self._headers(project_id),
                json={"metadata": metadata or {}},
            )
            resp.raise_for_status()
            return str(resp.json()["thread_id"])

    def stream_turn(
        self,
        *,
        project_id: str,
        thread_id: str,
        assistant_id: str,
        content: str,
        context: dict[str, Any] | None = None,
        command: dict[str, Any] | None = None,
        idempotency_key: str,
    ) -> SseProbeResult:
        payload: dict[str, Any] = {"assistant_id": assistant_id}
        if command is not None:
            payload["command"] = command
        else:
            payload["input"] = {"messages": [{"role": "user", "content": content}]}
            if context is not None:
                payload["context"] = context

        started = self.clock()
        try:
            with httpx.Client(timeout=self.timeout, trust_env=False) as client:
                with client.stream(
                    "POST",
                    f"{self.base_url}/api/langgraph/threads/{thread_id}/runs/stream",
                    headers=self._headers(
                        project_id, {"Idempotency-Key": idempotency_key}
                    ),
                    json=payload,
                ) as resp:
                    resp.raise_for_status()
                    return probe_sse_stream(
                        resp.iter_lines(),
                        started_monotonic=started,
                        clock=self.clock,
                    )
        except httpx.TimeoutException:
            elapsed = max(0, int(round((self.clock() - started) * 1000)))
            return SseProbeResult(
                ttft_ms=None,
                duration_ms=elapsed,
                first_event_ms=None,
                final_text="",
                terminal_status="error",
                error_category="stream_timeout",
            )
        except httpx.HTTPError:
            elapsed = max(0, int(round((self.clock() - started) * 1000)))
            return SseProbeResult(
                ttft_ms=None,
                duration_ms=elapsed,
                first_event_ms=None,
                final_text="",
                terminal_status="error",
                error_category="runtime_error",
            )


class InternalExecutionClient:
    """Drive target Agents via platform-api internal HMAC SSE execution proxy."""

    _RETRY_DELAYS = (1.0, 2.0, 4.0)

    def __init__(
        self,
        base_url: str,
        internal_secret: str,
        *,
        timeout: float = 180.0,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.base_url = base_url.rstrip("/")
        self.internal_secret = internal_secret
        self.timeout = timeout
        self.clock = clock
        self.sleep = sleep

    def execute_turn(
        self,
        *,
        run_id: str,
        content: str = "",
        thread_id: str | None = None,
        command: dict[str, Any] | None = None,
        context_overrides: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
        case_key: str | None = None,
    ) -> tuple[str | None, SseProbeResult]:
        effective_idem = idempotency_key or f"eval:{run_id}:{uuid4()}"
        payload_dict: dict[str, Any] = {
            "run_id": run_id,
            "idempotency_key": effective_idem,
        }
        if content:
            payload_dict["content"] = content
        if thread_id:
            payload_dict["thread_id"] = thread_id
        if command is not None:
            payload_dict["command"] = command
        if context_overrides:
            payload_dict["context"] = context_overrides
        if case_key:
            payload_dict["case_key"] = case_key
        body = json.dumps(
            payload_dict,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode()
        headers = sign_internal_payload(self.internal_secret, "execute-turn", body)
        started = self.clock()
        resolved_thread_id = thread_id

        last_error_category = "runtime_error"
        last_error_message = ""
        for attempt in range(len(self._RETRY_DELAYS) + 1):
            try:
                with httpx.Client(timeout=self.timeout, trust_env=False) as client:
                    with client.stream(
                        "POST",
                        f"{self.base_url}/api/evaluation/internal/execute-turn",
                        content=body,
                        headers=headers,
                    ) as resp:
                        resolved_thread_id = (
                            resp.headers.get("x-eval-thread-id") or resolved_thread_id
                        )
                        if resp.status_code >= 400:
                            try:
                                resp.read()
                            except Exception:  # noqa: BLE001
                                pass
                            resp.raise_for_status()
                        probe = probe_sse_stream(
                            resp.iter_lines(),
                            started_monotonic=started,
                            clock=self.clock,
                        )
                        return resolved_thread_id, probe
            except httpx.TimeoutException as exc:
                last_error_category = "stream_timeout"
                last_error_message = (
                    f"[timeout] {type(exc).__name__}: {str(exc) or 'stream timeout'}"
                )
                break
            except httpx.HTTPStatusError as exc:
                status, last_error_message = _extract_http_error_detail(
                    exc.response, exc
                )
                last_error_category = "runtime_error"
                # 仅对建流前置 503（如预算账务暂不可核实或上游短暂不可用）做有界退避重试；429 预算超限绝不重试
                if status == 503 and attempt < len(self._RETRY_DELAYS):
                    self.sleep(self._RETRY_DELAYS[attempt])
                    continue
                break
            except httpx.HTTPError as exc:
                last_error_category = "runtime_error"
                _, last_error_message = _extract_http_error_detail(
                    getattr(exc, "response", None), exc
                )
                if attempt < len(self._RETRY_DELAYS):
                    self.sleep(self._RETRY_DELAYS[attempt])
                    continue
                break

        elapsed = max(0, int(round((self.clock() - started) * 1000)))
        return resolved_thread_id, SseProbeResult(
            ttft_ms=None,
            duration_ms=elapsed,
            first_event_ms=None,
            final_text="",
            terminal_status="error",
            error_category=last_error_category,
            error_message=last_error_message,
        )

    def _post_internal_json(
        self,
        purpose: str,
        payload: dict[str, Any],
        timeout: float = 20.0,
        *,
        return_error: bool = False,
    ) -> dict[str, Any] | None:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
        headers = sign_internal_payload(self.internal_secret, purpose, body)
        try:
            with httpx.Client(timeout=timeout, trust_env=False) as client:
                resp = client.post(
                    f"{self.base_url}/api/evaluation/internal/{purpose}",
                    content=body,
                    headers=headers,
                )
                resp.raise_for_status()
                data = resp.json()
                return data if isinstance(data, dict) else None
        except httpx.HTTPStatusError as exc:
            if return_error:
                status, detail = _extract_http_error_detail(exc.response, exc)
                return {"error": detail, "status_code": status}
            return None
        except httpx.HTTPError as exc:
            if return_error:
                status, detail = _extract_http_error_detail(
                    getattr(exc, "response", None), exc
                )
                return {"error": detail, "status_code": status}
            return None

    def thread_setup(
        self,
        *,
        run_id: str,
        thread_id: str | None = None,
        fixtures: dict[str, str] | None = None,
        ensure_workspace: bool = False,
        case_key: str | None = None,
    ) -> dict[str, Any] | None:
        return self._post_internal_json(
            "thread-setup",
            {
                "run_id": run_id,
                **({"thread_id": thread_id} if thread_id else {}),
                **({"case_key": case_key} if case_key else {}),
                "fixtures": fixtures or {},
                "ensure_workspace": ensure_workspace,
            },
            timeout=30.0,
            return_error=True,
        )

    def thread_evidence(
        self,
        *,
        run_id: str,
        thread_id: str,
        run_ids: list[str] | None = None,
        artifact_paths: list[str] | None = None,
    ) -> dict[str, Any] | None:
        return self._post_internal_json(
            "thread-evidence",
            {
                "run_id": run_id,
                "thread_id": thread_id,
                "run_ids": run_ids or [],
                "artifact_paths": artifact_paths or [],
            },
            timeout=30.0,
        )

    def cross_project_probe(
        self,
        *,
        run_id: str,
        thread_id: str,
        isolation_project_id: str | None = None,
    ) -> dict[str, Any] | None:
        return self._post_internal_json(
            "cross-project-probe",
            {
                "run_id": run_id,
                "thread_id": thread_id,
                **({"isolation_project_id": isolation_project_id} if isolation_project_id else {}),
            },
            timeout=15.0,
        )

    def get_thread_usage(self, *, run_id: str, thread_id: str) -> dict[str, Any] | None:
        """Fetch recorded runtime token/cost usage for an executed thread via HMAC bridge."""
        return self._post_internal_json(
            "thread-usage", {"run_id": run_id, "thread_id": thread_id}, timeout=10.0
        )


class PatrolInternalClient:
    """Internal HMAC client for scheduled patrol dispatch & result alert reporting."""

    def __init__(self, base_url: str, internal_secret: str, timeout: float = 30.0):
        self.base_url = base_url.rstrip("/")
        self.internal_secret = internal_secret
        self.timeout = timeout

    def _post(self, purpose: str, payload: dict[str, Any]) -> dict[str, Any]:
        body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        headers = sign_internal_payload(self.internal_secret, purpose, body)
        with httpx.Client(timeout=self.timeout, trust_env=False) as client:
            resp = client.post(
                f"{self.base_url}/api/evaluation/internal/{purpose}",
                content=body,
                headers=headers,
            )
            resp.raise_for_status()
            data = resp.json()
            return data if isinstance(data, dict) else {}

    def dispatch_schedule(self, schedule_id: str) -> dict[str, Any]:
        return self._post("patrol-dispatch", {"schedule_id": schedule_id})

    def report_patrol(
        self,
        *,
        schedule_id: str,
        run_id: str,
        verdict: str,
        summary_text: str,
        reasons: list[str],
        metrics_snapshot: dict[str, Any],
    ) -> dict[str, Any]:
        return self._post(
            "patrol-report",
            {
                "schedule_id": schedule_id,
                "run_id": run_id,
                "verdict": verdict,
                "summary_text": summary_text,
                "reasons": reasons,
                "metrics_snapshot": metrics_snapshot,
            },
        )


class StudioGateClient:
    """Public Studio HTTP client for CI/CD gate execution against platform-api."""

    def __init__(
        self,
        base_url: str,
        *,
        bearer_token: str,
        project_id: str,
        timeout: float = 30.0,
        transport: httpx.BaseTransport | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.bearer_token = bearer_token
        self.project_id = project_id
        self.timeout = timeout
        self.transport = transport

    def _headers(self) -> dict[str, str]:
        headers = {"x-project-id": self.project_id}
        if self.bearer_token:
            headers["authorization"] = f"Bearer {self.bearer_token}"
        return headers

    def _request(self, method: str, path: str, json_body: dict[str, Any] | None = None) -> dict[str, Any]:
        kwargs: dict[str, Any] = {"timeout": self.timeout, "trust_env": False}
        if self.transport is not None:
            kwargs["transport"] = self.transport
        with httpx.Client(**kwargs) as client:
            resp = client.request(
                method,
                f"{self.base_url}{path}",
                headers=self._headers(),
                json=json_body,
            )
            if resp.status_code >= 400:
                _, detail = _extract_http_error_detail(resp, RuntimeError(f"http_{resp.status_code}"))
                raise RuntimeError(detail)
            data = resp.json()
            return data if isinstance(data, dict) else {}

    def get_suite_detail(self, suite_id: str) -> dict[str, Any]:
        return self._request("GET", f"/api/evaluation/studio/suites/{suite_id}")

    def check_readiness(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", "/api/evaluation/studio/readiness", payload)

    def create_run(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", "/api/evaluation/studio/runs", payload)

    def get_run(self, run_id: str) -> dict[str, Any]:
        return self._request("GET", f"/api/evaluation/studio/runs/{run_id}")

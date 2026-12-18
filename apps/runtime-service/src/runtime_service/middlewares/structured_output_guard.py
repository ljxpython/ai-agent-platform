"""Shared SchemaAdapter and fail-soft StructuredOutputGuardMiddleware for structured-output agents."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import is_dataclass, replace
from typing import Any

from langchain.agents.middleware import AgentMiddleware, ModelRequest
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langgraph.errors import GraphBubbleUp
from pydantic import BaseModel, ValidationError

from runtime_service.observability.logging import log_context_metric

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.IGNORECASE)

FallbackFactory = Callable[[str, list[dict[str, str]]], Mapping[str, Any] | BaseModel]


def extract_json_candidate(raw: Any) -> str:
    """Extract raw JSON payload from string, fenced markdown block, or mixed prose."""
    if isinstance(raw, Mapping):
        return json.dumps(dict(raw), ensure_ascii=False)
    if isinstance(raw, list):
        parts: list[str] = []
        for item in raw:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, Mapping) and isinstance(item.get("text"), str):
                parts.append(item["text"])
        raw = "\n".join(parts)
    text = str(raw or "").strip()
    if not text:
        return ""
    fenced = _JSON_FENCE_RE.search(text)
    if fenced:
        text = fenced.group(1).strip()
    if text.startswith("{") or text.startswith("["):
        return text
    first_obj = text.find("{")
    last_obj = text.rfind("}")
    if first_obj != -1 and last_obj > first_obj:
        return text[first_obj : last_obj + 1]
    return text


def format_validation_errors(exc: Exception, *, limit: int = 8) -> list[dict[str, str]]:
    """Convert Pydantic/JSON errors into compact field-level feedback without stacktraces."""
    if isinstance(exc, ValidationError):
        compact: list[dict[str, str]] = []
        for err in exc.errors()[:limit]:
            loc = ".".join(str(part) for part in err.get("loc", ())) or "<root>"
            msg = str(err.get("msg", "validation error"))[:160]
            compact.append({"loc": loc, "msg": msg})
        return compact or [{"loc": "<root>", "msg": "schema validation failed"}]
    return [{"loc": "<json>", "msg": str(exc)[:160] or "invalid JSON"}]


class SchemaAdapter:
    """Unified adapter wrapping a Pydantic v2 BaseModel for prompt hint, parse, and canonical JSON."""

    def __init__(self, schema: type[BaseModel]) -> None:
        if not (isinstance(schema, type) and issubclass(schema, BaseModel)):
            raise TypeError("SchemaAdapter requires a Pydantic BaseModel subclass")
        self.schema = schema

    def field_summary(self) -> str:
        """Render concise field & type summary for bounded repair prompts."""
        json_schema = self.schema.model_json_schema()
        props = json_schema.get("properties") or {}
        required = set(json_schema.get("required") or [])
        lines: list[str] = []
        for name, spec in props.items():
            req = "required" if name in required else "optional"
            enum_vals = spec.get("enum")
            if enum_vals:
                desc = f"enum={enum_vals}"
            else:
                desc = str(spec.get("type") or "any")
            lines.append(f"- {name} ({desc}, {req})")
        return "\n".join(lines)

    def validate(self, raw: Any) -> BaseModel:
        """Parse JSON candidate and validate against the Pydantic schema."""
        candidate = extract_json_candidate(raw)
        if not candidate:
            raise ValueError("empty response; expected a single JSON object")
        return self.schema.model_validate_json(candidate)

    def to_canonical_json(self, model: BaseModel) -> str:
        """Serialize validated model to canonical UTF-8 JSON string."""
        return json.dumps(model.model_dump(mode="json"), ensure_ascii=False)


def _message_text(msg: BaseMessage) -> str:
    content = getattr(msg, "content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, Mapping) and isinstance(block.get("text"), str):
                parts.append(block["text"])
        return "\n".join(parts)
    return str(content or "")


def _last_ai_message(response: Any) -> AIMessage | None:
    if isinstance(response, AIMessage):
        return response
    result = getattr(response, "result", None)
    if isinstance(result, list):
        for msg in reversed(result):
            if isinstance(msg, AIMessage):
                return msg
    return None


def _replace_ai_message(
    response: Any,
    content: str,
    *,
    extra_metadata: Mapping[str, Any] | None = None,
) -> Any:
    def _clone(ai: AIMessage) -> AIMessage:
        meta = dict(getattr(ai, "response_metadata", None) or {})
        if extra_metadata:
            meta.update(extra_metadata)
        return ai.model_copy(update={"content": content, "response_metadata": meta})

    if isinstance(response, AIMessage):
        return _clone(response)
    result = getattr(response, "result", None)
    if isinstance(result, list):
        updated = list(result)
        for idx in range(len(updated) - 1, -1, -1):
            if isinstance(updated[idx], AIMessage):
                updated[idx] = _clone(updated[idx])
                break
        if is_dataclass(response):
            return replace(response, result=updated)
        if hasattr(response, "model_copy"):
            return response.model_copy(update={"result": updated})
    return AIMessage(content=content, response_metadata=dict(extra_metadata or {}))


def _repair_message(
    adapter: SchemaAdapter, errors: list[dict[str, str]]
) -> HumanMessage:
    err_json = json.dumps(errors, ensure_ascii=False)
    return HumanMessage(
        content=(
            "你上一条输出未能通过结构化 JSON Schema 校验，请立即仅输出一个合法的 JSON 对象（不要任何解释或多余前后缀）。\n"
            f"校验错误：{err_json}\n"
            f"期望字段：\n{adapter.field_summary()}"
        )
    )


def _budget_low(request: ModelRequest) -> bool:
    if request.tool_choice == "none" or request.tool_choice == {"type": "none"}:
        return True
    state = getattr(request, "state", None)
    if isinstance(state, Mapping):
        if state.get("runtime_budget_wrapup"):
            return True
        remaining = state.get("remaining_steps")
        if isinstance(remaining, int) and remaining <= 1:
            return True
    return False


class StructuredOutputGuardMiddleware(AgentMiddleware):
    """Validate final structured JSON responses and run bounded self-repair before falling back.

    Designed exclusively for structured-output subagents or machine-consumed steps; do NOT attach
    to user-facing prose agents.
    """

    def __init__(
        self,
        schema: type[BaseModel] | SchemaAdapter,
        *,
        max_repairs: int = 2,
        fallback_factory: FallbackFactory | None = None,
        enabled: bool = True,
        graph_key: str = "agent",
    ) -> None:
        super().__init__()
        self.adapter = (
            schema if isinstance(schema, SchemaAdapter) else SchemaAdapter(schema)
        )
        self.max_repairs = max(0, int(max_repairs))
        self.fallback_factory = fallback_factory
        self.enabled = bool(enabled)
        self.graph_key = graph_key

    def _build_fallback_response(
        self,
        base_response: Any,
        raw_text: str,
        errors: list[dict[str, str]],
    ) -> Any:
        if self.fallback_factory is None:
            return base_response
        payload = self.fallback_factory(raw_text, errors)
        validated = (
            payload
            if isinstance(payload, self.adapter.schema)
            else self.adapter.schema.model_validate(dict(payload))
        )
        canonical = self.adapter.to_canonical_json(validated)
        log_context_metric(
            {
                "event": "runtime.structured_output.fallback_used",
                "graph_key": self.graph_key,
                "schema": self.adapter.schema.__name__,
                "error_count": len(errors),
            }
        )
        return _replace_ai_message(
            base_response,
            canonical,
            extra_metadata={
                "structured_output_fallback": True,
                "structured_output_errors": errors,
            },
        )

    def _validate_or_errors(
        self, response: Any
    ) -> tuple[bool, Any, str, list[dict[str, str]]]:
        ai = _last_ai_message(response)
        if ai is None or getattr(ai, "tool_calls", None):
            return True, response, "", []
        raw_text = _message_text(ai)
        try:
            validated = self.adapter.validate(raw_text)
        except Exception as exc:
            return False, ai, raw_text, format_validation_errors(exc)
        canonical = self.adapter.to_canonical_json(validated)
        return True, _replace_ai_message(response, canonical), raw_text, []

    def wrap_model_call(self, request: ModelRequest, handler):
        if not self.enabled:
            return handler(request)
        response = handler(request)
        ok, processed, raw_text, errors = self._validate_or_errors(response)
        if ok:
            return processed

        current_messages = list(request.messages or [])
        last_ai = processed
        last_response = response
        allow_repairs = 0 if _budget_low(request) else self.max_repairs

        for attempt in range(1, allow_repairs + 1):
            log_context_metric(
                {
                    "event": "runtime.structured_output.repair_attempt",
                    "graph_key": self.graph_key,
                    "schema": self.adapter.schema.__name__,
                    "attempt": attempt,
                    "errors": errors,
                }
            )
            current_messages = [
                *current_messages,
                last_ai,
                _repair_message(self.adapter, errors),
            ]
            try:
                retry_req = request.override(messages=current_messages)
                last_response = handler(retry_req)
            except GraphBubbleUp:
                raise
            except Exception as exc:
                errors = format_validation_errors(exc)
                break
            ok, processed, raw_text, errors = self._validate_or_errors(last_response)
            if ok:
                return processed
            last_ai = processed

        log_context_metric(
            {
                "event": "runtime.structured_output.validation_failed",
                "graph_key": self.graph_key,
                "schema": self.adapter.schema.__name__,
                "errors": errors,
            }
        )
        return self._build_fallback_response(last_response, raw_text, errors)

    async def awrap_model_call(self, request: ModelRequest, handler):
        if not self.enabled:
            return await handler(request)
        response = await handler(request)
        ok, processed, raw_text, errors = self._validate_or_errors(response)
        if ok:
            return processed

        current_messages = list(request.messages or [])
        last_ai = processed
        last_response = response
        allow_repairs = 0 if _budget_low(request) else self.max_repairs

        for attempt in range(1, allow_repairs + 1):
            log_context_metric(
                {
                    "event": "runtime.structured_output.repair_attempt",
                    "graph_key": self.graph_key,
                    "schema": self.adapter.schema.__name__,
                    "attempt": attempt,
                    "errors": errors,
                }
            )
            current_messages = [
                *current_messages,
                last_ai,
                _repair_message(self.adapter, errors),
            ]
            try:
                retry_req = request.override(messages=current_messages)
                last_response = await handler(retry_req)
            except GraphBubbleUp:
                raise
            except Exception as exc:
                errors = format_validation_errors(exc)
                break
            ok, processed, raw_text, errors = self._validate_or_errors(last_response)
            if ok:
                return processed
            last_ai = processed

        log_context_metric(
            {
                "event": "runtime.structured_output.validation_failed",
                "graph_key": self.graph_key,
                "schema": self.adapter.schema.__name__,
                "errors": errors,
            }
        )
        return self._build_fallback_response(last_response, raw_text, errors)


__all__ = [
    "FallbackFactory",
    "SchemaAdapter",
    "StructuredOutputGuardMiddleware",
    "extract_json_candidate",
    "format_validation_errors",
]

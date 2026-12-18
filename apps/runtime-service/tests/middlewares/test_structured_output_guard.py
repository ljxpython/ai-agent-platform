"""Tests for SchemaAdapter and StructuredOutputGuardMiddleware."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Literal

from langchain.agents.middleware import ModelRequest
from langchain_core.language_models.fake_chat_models import FakeListChatModel
from langchain_core.messages import AIMessage, HumanMessage
from pydantic import BaseModel, Field

from runtime_service.middlewares import (
    SchemaAdapter,
    StructuredOutputGuardMiddleware,
)


class _AuditSample(BaseModel):
    case_key: str = Field(..., min_length=1)
    verdict: Literal["pass", "fail"]
    notes: list[str] = Field(..., min_length=1)


def _fallback(raw_text: str, errors: list[dict[str, str]]) -> dict:
    return {
        "case_key": "fallback-case",
        "verdict": "fail",
        "notes": [f"fallback:{len(errors)}:{raw_text[:20]}"],
    }


def _request(*, state: dict | None = None, tool_choice=None) -> ModelRequest:
    return ModelRequest(
        model=FakeListChatModel(responses=["ok"]),
        messages=[HumanMessage(content="请输出审计结果")],
        state=state or {},
        tool_choice=tool_choice,
        runtime=SimpleNamespace(context=None),
    )


def test_schema_adapter_extracts_fenced_json_and_formats_compact_errors() -> None:
    adapter = SchemaAdapter(_AuditSample)
    validated = adapter.validate(
        '前言说明\n```json\n{"case_key": "c1", "verdict": "pass", "notes": ["ok"]}\n```\n结束'
    )
    assert validated.case_key == "c1"
    canonical = json.loads(adapter.to_canonical_json(validated))
    assert canonical == {"case_key": "c1", "verdict": "pass", "notes": ["ok"]}
    assert "case_key" in adapter.field_summary()

    try:
        adapter.validate('{"case_key": "", "verdict": "maybe"}')
        raise AssertionError("expected ValidationError")
    except Exception as exc:
        from runtime_service.middlewares.structured_output_guard import (
            format_validation_errors,
        )

        errs = format_validation_errors(exc)
        assert errs
        assert all("loc" in item and "msg" in item for item in errs)


def test_structured_output_guard_skips_tool_call_turns() -> None:
    mw = StructuredOutputGuardMiddleware(_AuditSample, max_repairs=2)
    tool_ai = AIMessage(
        content="",
        tool_calls=[{"name": "read_case", "args": {"id": "1"}, "id": "tc-1"}],
    )
    calls = 0

    def handler(_req):
        nonlocal calls
        calls += 1
        return tool_ai

    out = mw.wrap_model_call(_request(), handler)
    assert calls == 1
    assert out is tool_ai


def test_structured_output_guard_repairs_invalid_output_within_budget() -> None:
    mw = StructuredOutputGuardMiddleware(
        _AuditSample, max_repairs=2, fallback_factory=_fallback
    )
    attempts: list[ModelRequest] = []
    responses = [
        AIMessage(content="not json at all"),
        AIMessage(content='{"case_key": "c-2", "verdict": "invalid", "notes": ["n1"]}'),
        AIMessage(
            content='```json\n{"case_key": "c-2", "verdict": "fail", "notes": ["n1"]}\n```'
        ),
    ]

    def handler(req: ModelRequest):
        attempts.append(req)
        return responses[len(attempts) - 1]

    out = mw.wrap_model_call(_request(), handler)
    assert len(attempts) == 3
    # Repair prompt includes field validation hints.
    assert "校验错误" in attempts[1].messages[-1].content
    assert json.loads(out.content) == {
        "case_key": "c-2",
        "verdict": "fail",
        "notes": ["n1"],
    }


def test_structured_output_guard_async_uses_fallback_when_repairs_exhausted() -> None:
    mw = StructuredOutputGuardMiddleware(
        _AuditSample, max_repairs=1, fallback_factory=_fallback
    )
    calls = 0

    async def handler(_req: ModelRequest):
        nonlocal calls
        calls += 1
        return AIMessage(content="{broken json")

    out = asyncio.run(mw.awrap_model_call(_request(), handler))
    assert calls == 2
    parsed = json.loads(out.content)
    assert parsed["case_key"] == "fallback-case"
    assert out.response_metadata["structured_output_fallback"] is True


def test_structured_output_guard_skips_repair_when_budget_low() -> None:
    mw = StructuredOutputGuardMiddleware(
        _AuditSample, max_repairs=2, fallback_factory=_fallback
    )
    calls = 0

    def handler(_req: ModelRequest):
        nonlocal calls
        calls += 1
        return AIMessage(content="bad output")

    out = mw.wrap_model_call(
        _request(state={"remaining_steps": 1}),
        handler,
    )
    assert calls == 1
    assert json.loads(out.content)["case_key"] == "fallback-case"

"""Shared Pydantic argument validation and response helpers for vertical office domains."""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ValidationError


def validate_args[ModelT: BaseModel](
    model_cls: type[ModelT], raw_args: Mapping[str, Any]
) -> tuple[ModelT | None, dict[str, Any] | None]:
    """Validate domain tool input args against a Pydantic model."""
    try:
        return model_cls.model_validate(dict(raw_args)), None
    except ValidationError as exc:
        issues = [
            f"{'.'.join(str(p) for p in err['loc']) or '<root>'}: {err['msg']}"
            for err in exc.errors()
        ]
        return None, {
            "status": "error",
            "error": "invalid_args",
            "details": issues[:6],
        }


def utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S")


def next_record_id(prefix: str) -> str:
    stamp = datetime.now(UTC).strftime("%Y%m%d")
    suffix = uuid.uuid4().hex[:6].upper()
    return f"{prefix}-{stamp}-{suffix}"


def decode_json_list(raw: Any) -> list[Any]:
    if isinstance(raw, list):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                return parsed
        except ValueError:
            pass
    return []


def decode_json_dict(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return parsed
        except ValueError:
            pass
    return {}

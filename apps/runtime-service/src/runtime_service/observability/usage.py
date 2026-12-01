"""Provider usage facts and fail-soft, native-Run-bound collection."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
from collections import Counter
from collections.abc import Mapping
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation, localcontext
from math import ceil
from typing import Any

from langchain_core.callbacks import AsyncCallbackHandler, BaseCallbackHandler
from langchain_core.messages.utils import count_tokens_approximately
from langgraph.config import get_config

from runtime_service.errors import (
    TokenBudgetExceededError,
    TokenBudgetUnverifiableError,
)
from runtime_service.observability.diagnostics import uuid_string
from runtime_service.observability.logging import log_context_metric
from runtime_service.runtime.token_budget import (
    RunTokenBudget,
    TokenBudgetPolicy,
    resolve_token_budget_policy,
)

logger = logging.getLogger(__name__)
MAX_TOKEN = 2**53 - 1
TOKEN_FIELDS = (
    "input_tokens",
    "output_tokens",
    "total_tokens",
    "cache_read_tokens",
    "cache_creation_tokens",
    "cache_creation_5m_tokens",
    "cache_creation_1h_tokens",
    "reasoning_tokens",
)
EXCLUDED_OPERATIONS = ["suggestions", "title", "non_llm_provider_fees"]
_metrics: Counter = Counter()


def usage_enabled() -> bool:
    return os.getenv("RUNTIME_USAGE_ENABLED", "false").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def empty_tokens(value=None) -> dict:
    return dict.fromkeys(TOKEN_FIELDS, value)


def _estimate_input_tokens(messages, tools, response_format=None) -> int:
    conversations = (
        messages if messages and isinstance(messages[0], (list, tuple)) else [messages]
    )
    estimate = sum(
        count_tokens_approximately(conversation, chars_per_token=4.0, tools=tools)
        for conversation in conversations
    )
    if response_format is not None:
        estimate += ceil(len(json.dumps(response_format, ensure_ascii=False)) / 4)
    # shortcut: the generic estimate is model-agnostic, retain 25% margin until provider tokenizers are available.
    return ceil(estimate * 1.25)


def _request_profile(messages, tools, response_format=None) -> dict:
    """Count model-bound input without exporting prompts, arguments, or schemas."""
    conversations = (
        messages if messages and isinstance(messages[0], (list, tuple)) else [messages]
    )
    grouped = {key: [] for key in ("system", "user", "assistant", "tool", "other")}
    roles = {"system": "system", "human": "user", "ai": "assistant", "tool": "tool"}
    for conversation in conversations:
        for message in conversation:
            grouped[roles.get(getattr(message, "type", None), "other")].append(message)
    components = {}
    for role, items in grouped.items():
        texts, nontext = [], 0
        for message in items:
            content = message.content
            if isinstance(content, str):
                texts.append(content)
            elif isinstance(content, list):
                for block in content:
                    if isinstance(block, str):
                        texts.append(block)
                    elif isinstance(block, Mapping) and block.get("type") == "text":
                        texts.append(block.get("text", ""))
                    else:
                        nontext += 1
        components[role] = {
            "messages": len(items),
            "text_chars": sum(len(text) for text in texts),
            "text_bytes": sum(len(text.encode()) for text in texts),
            "nontext_blocks": nontext,
            "estimated_tokens": count_tokens_approximately(items) if items else 0,
        }
    schema = json.dumps(
        tools or [], ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    response_schema = (
        json.dumps(
            response_format, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        if response_format is not None
        else ""
    )
    return {
        "boundary": "model_callback",
        "estimate_method": "langchain_approximate",
        "injection_provenance": "unavailable",
        "components": components,
        "tool_schema_count": len(tools or []),
        "tool_schema_chars": len(schema),
        "tool_schema_bytes": len(schema.encode()),
        "tool_schema_sha256": hashlib.sha256(schema.encode()).hexdigest(),
        "response_schema_chars": len(response_schema),
        "response_schema_bytes": len(response_schema.encode()),
        "response_schema_sha256": hashlib.sha256(response_schema.encode()).hexdigest()
        if response_schema
        else None,
        "response_schema_estimated_tokens": ceil(len(response_schema) / 4),
        "nontext_token_estimate": "unavailable",
        "estimated_input_tokens": sum(
            count_tokens_approximately(conversation, tools=tools)
            for conversation in conversations
        )
        + ceil(len(response_schema) / 4),
    }


def _usage_payload(response: Any) -> tuple[Mapping, str]:
    if isinstance(response, Mapping):
        return response, "provider_usage"
    for batch in getattr(response, "generations", []) or []:
        for generation in batch:
            message = getattr(generation, "message", None)
            usage = getattr(message, "usage_metadata", None)
            if isinstance(usage, Mapping) and usage:
                return usage, "usage_metadata"
            metadata = getattr(message, "response_metadata", {}) or {}
            if not isinstance(metadata, Mapping):
                continue
            for key in ("token_usage", "usage"):
                if isinstance(metadata.get(key), Mapping) and metadata[key]:
                    return metadata[key], "response_metadata"
    output = getattr(response, "llm_output", {}) or {}
    if isinstance(output, Mapping):
        for key in ("token_usage", "usage"):
            if isinstance(output.get(key), Mapping) and output[key]:
                return output[key], "llm_output"
    return {}, "missing"


def _count(value):
    if value is None:
        return None
    if type(value) is not int or not 0 <= value <= MAX_TOKEN:
        raise ValueError("invalid_usage")
    return value


def _pick(data: Mapping, *keys):
    for key in keys:
        if key in data and data[key] is not None:
            return _count(data[key])
    return None


def _pick_positive(data: Mapping, *keys):
    for key in keys:
        if key in data and data[key] is not None:
            val = _count(data[key])
            if val is not None and val > 0:
                return val
    for key in keys:
        if key in data and data[key] is not None:
            return _count(data[key])
    return None


def _details(usage: Mapping, *names) -> Mapping:
    for name in names:
        value = usage.get(name)
        if value is not None:
            if not isinstance(value, Mapping):
                raise ValueError("invalid_usage")
            return value
    return {}


def _token_counts(usage: Mapping, source: str, provider: str) -> dict:
    inputs = _details(usage, "input_token_details", "prompt_tokens_details")
    outputs = _details(usage, "output_token_details", "completion_tokens_details")
    ttl = _details(usage, "cache_creation")
    tokens = empty_tokens()
    tokens.update(
        input_tokens=_pick_positive(usage, "input_tokens", "prompt_tokens"),
        output_tokens=_pick_positive(usage, "output_tokens", "completion_tokens"),
        total_tokens=_pick(usage, "total_tokens"),
        cache_read_tokens=_pick(inputs, "cache_read", "cached_tokens"),
        cache_creation_tokens=_pick(inputs, "cache_creation"),
        cache_creation_5m_tokens=_pick(inputs, "ephemeral_5m_input_tokens"),
        cache_creation_1h_tokens=_pick(inputs, "ephemeral_1h_input_tokens"),
        reasoning_tokens=_pick(outputs, "reasoning", "reasoning_tokens"),
    )
    aliases = {
        "cache_read_tokens": ("cache_read_input_tokens", "prompt_cache_hit_tokens"),
        "cache_creation_tokens": ("cache_creation_input_tokens",),
    }
    for field, names in aliases.items():
        if tokens[field] is None:
            tokens[field] = _pick(usage, *names)
    for field, key in (
        ("cache_creation_5m_tokens", "ephemeral_5m_input_tokens"),
        ("cache_creation_1h_tokens", "ephemeral_1h_input_tokens"),
    ):
        if tokens[field] is None:
            tokens[field] = _pick(ttl, key)
    w5, w1 = tokens["cache_creation_5m_tokens"], tokens["cache_creation_1h_tokens"]
    if w5 is not None and w1 is not None:
        write = tokens["cache_creation_tokens"]
        # Anthropic's official adapter replaces the generic bucket with zero.
        if write is None or source == "usage_metadata" and write == 0:
            tokens["cache_creation_tokens"] = _count(w5 + w1)
        elif write != w5 + w1:
            raise ValueError("invalid_usage")
    if source != "usage_metadata" and "cache_read_input_tokens" in usage:
        values = [
            tokens[k]
            for k in ("input_tokens", "cache_read_tokens", "cache_creation_tokens")
        ]
        if all(v is not None for v in values):
            tokens["input_tokens"] = _count(sum(values))
    # OpenAI/DeepSeek and third-party compatible proxies have no cache-write buckets.
    # If cache_creation_tokens is absent, absence is provably zero.
    non_write_providers = {
        "openai",
        "deepseek",
        "gpt-proxy",
        "deepseek-proxy",
        "xiaok",
        "maomaoai",
        "chickener",
        "bailian",
        "qwen",
        "doubao",
        "minimax",
    }
    if (
        provider in non_write_providers
        or provider.endswith(("-proxy", "-compatible"))
        or source == "usage_metadata"
    ):
        if tokens["cache_creation_tokens"] is None:
            tokens["cache_creation_tokens"] = 0
    # Third-party proxies often omit prompt_tokens_details entirely.
    # For non-strict third-party providers or real runtime usage_metadata, missing cache_read is safely treated as 0 cache hit.
    third_party_proxies = {
        "xiaok",
        "maomaoai",
        "chickener",
        "bailian",
        "qwen",
        "doubao",
        "minimax",
        "gpt-proxy",
        "deepseek-proxy",
    }
    is_third_party = (
        provider in third_party_proxies
        or provider.endswith(("-proxy", "-compatible"))
        or (bool(provider) and provider != "openai")
    )
    if is_third_party or source == "usage_metadata":
        if tokens["cache_read_tokens"] is None:
            tokens["cache_read_tokens"] = 0
    if tokens["cache_creation_tokens"] == 0:
        tokens["cache_creation_5m_tokens"] = tokens["cache_creation_5m_tokens"] or 0
        tokens["cache_creation_1h_tokens"] = tokens["cache_creation_1h_tokens"] or 0
    return tokens


def normalize_usage(response: Any, *, provider: str = "") -> dict:
    usage, source = _usage_payload(response)
    if not usage:
        return {"tokens": empty_tokens(), "quality": "missing", "source": "missing"}
    try:
        tokens = _token_counts(usage, source, provider)
        inp, out, total = (tokens[k] for k in TOKEN_FIELDS[:3])
        quality = "reported" if total is not None else "derived_from_reported"
        if inp is None or out is None:
            quality = "partial"
        else:
            computed = _count(inp + out)
            if total is not None and total != computed:
                quality = "partial"
            tokens["total_tokens"] = computed
        read, write = tokens["cache_read_tokens"], tokens["cache_creation_tokens"]
        if (
            inp is not None
            and read is not None
            and write is not None
            and read + write > inp
        ):
            raise ValueError("invalid_usage")
        if (
            out is not None
            and tokens["reasoning_tokens"] is not None
            and tokens["reasoning_tokens"] > out
        ):
            raise ValueError("invalid_usage")
        details = {}
        for direction, names in (
            ("input", ("input_token_details", "prompt_tokens_details")),
            ("output", ("output_token_details", "completion_tokens_details")),
        ):
            raw = _details(usage, *names)
            details[direction] = {
                key: _count(value)
                for key, value in raw.items()
                if key
                in {
                    "audio",
                    "audio_tokens",
                    "image",
                    "image_tokens",
                    "text",
                    "text_tokens",
                }
            }
        return {
            "tokens": tokens,
            "quality": quality,
            "source": source,
            "details": details,
        }
    except (ValueError, TypeError, OverflowError):
        return {"tokens": empty_tokens(), "quality": "invalid", "source": source}


def safe_pricing(value: Any) -> dict | None:
    if not isinstance(value, Mapping):
        return None
    if (
        value.get("currency") != "USD"
        or value.get("basis") != "per_million_tokens"
        or value.get("source") != "configured_catalog"
    ):
        return None
    if not uuid_string(value.get("version")):
        return None
    result = {k: value[k] for k in ("currency", "basis", "source", "version")}
    try:
        timestamp = datetime.fromisoformat(str(value.get("updated_at")))
        if timestamp.utcoffset() is None:
            return None
        result["updated_at"] = timestamp.astimezone(UTC).isoformat()
    except ValueError:
        return None
    for key in (
        "input",
        "output",
        "cache_read",
        "cache_write",
        "cache_write_5m",
        "cache_write_1h",
    ):
        rate = value.get(key)
        if rate is not None and (
            not isinstance(rate, str)
            or not re.fullmatch(r"[0-9]{1,10}(?:\.[0-9]{1,10})?", rate)
        ):
            return None
        result[key] = rate
    return result


def estimate_usage_cost(
    usage: dict, pricing: Any, outcome: str | None = None
) -> tuple[str | None, str | None]:
    if outcome in {"failed", "cancelled"} and usage.get("quality") == "missing":
        return "0.000000000000", "zero_cost_on_failure"
    price = safe_pricing(pricing)
    if usage["quality"] not in {"reported", "derived_from_reported"}:
        return None, "missing_or_invalid_usage"
    if price is None:
        return None, "missing_pricing"
    if any(
        value
        for details in usage.get("details", {}).values()
        for key, value in details.items()
        if key.startswith(("audio", "image"))
    ):
        return None, "unsupported_pricing"
    tokens = usage["tokens"]
    inp, out, read, write = (
        tokens[k]
        for k in (
            "input_tokens",
            "output_tokens",
            "cache_read_tokens",
            "cache_creation_tokens",
        )
    )
    if any(v is None for v in (inp, out, read, write)):
        return None, "missing_cache_details"
    w5, w1 = tokens["cache_creation_5m_tokens"], tokens["cache_creation_1h_tokens"]
    if w5 is not None or w1 is not None:
        if w5 is None or w1 is None or w5 + w1 != write:
            return None, "incomplete_cache_ttl"
        generic = 0
    else:
        generic, w5, w1 = write, 0, 0
    buckets = {
        "input": inp - read - write,
        "output": out,
        "cache_read": read,
        "cache_write": generic,
        "cache_write_5m": w5,
        "cache_write_1h": w1,
    }
    if any(v < 0 for v in buckets.values()):
        return None, "invalid_usage"
    if any(value and price[key] is None for key, value in buckets.items()):
        return None, "missing_rate"
    try:
        with localcontext() as ctx:
            ctx.prec = 64
            cost = sum(
                Decimal(value) * Decimal(price[key] or "0")
                for key, value in buckets.items()
            ) / Decimal(1_000_000)
            cost = cost.quantize(Decimal("0.000000000001"))
            if cost >= Decimal("10000000000000000"):
                return None, "cost_overflow"
            return format(cost, ".12f"), None
    except (InvalidOperation, ValueError):
        return None, "invalid_pricing"


def _identifier(value: Any) -> str | None:
    return (
        value
        if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_:.-]{1,128}", value)
        else None
    )


class RuntimeUsageCallback(AsyncCallbackHandler):
    def __init__(self, identity: dict):
        self.identity = identity
        self._root = None
        self._calls: dict = {}
        self._usage_providers: dict = {}
        self._degraded = False
        self._active = False
        policy = resolve_token_budget_policy()
        self.token_budget = RunTokenBudget(policy) if policy else None
        from runtime_service.gateway_budget.service import enabled

        self.gateway_budget = enabled()
        self._gateway_leases = {}
        self._gateway_admitted = set()
        self.run_inline = policy is not None or self.gateway_budget
        self._budget_writer = None
        self._budget_ready = False

    async def _write(self, function: str, *args) -> bool:
        from runtime_service.db.repositories import usage as repository

        try:
            await asyncio.to_thread(getattr(repository, function), self.identity, *args)
            _metrics["usage_write_succeeded"] += 1
            return True
        except Exception:
            self._degraded = True
            _metrics["usage_write_failed"] += 1
            logger.warning(
                "runtime_usage_write_failed",
                extra={"code": "usage_persistence_failed", **self.identity},
            )
            if self.token_budget:
                self.token_budget.mark_unverifiable()
            return False

    async def _load_budget(self):
        from runtime_service.db.repositories import usage as repository

        try:
            snapshot = await asyncio.to_thread(repository.read_budget, self.identity)
            if snapshot is None or snapshot["policy"] is None:
                raise ValueError("missing frozen token budget policy")
            self.token_budget.load(
                policy=TokenBudgetPolicy.from_dict(snapshot["policy"]),
                used_tokens=int(snapshot["used_tokens"]),
                unverifiable=snapshot["unverifiable"],
                stop_code=snapshot["stop_code"],
                calls=snapshot["calls"],
            )
            if self._degraded:
                self.token_budget.mark_unverifiable()
        except Exception:
            self._degraded = True
            self.token_budget.mark_unverifiable()
        self._budget_ready = True

    def bind_budget_writer(self, writer):
        if self._budget_writer is None:
            self._budget_writer = writer

    def check_budget(self, *, optional=False):
        budget = self.token_budget
        if budget is None:
            return "ok"
        state = budget.check() if self._budget_ready else "unverifiable"
        if optional and state in {"exhausted", "unverifiable"}:
            return state
        if state != "ok":
            code = "token_budget_" + state
            if state in {"exhausted", "unverifiable"}:
                budget.mark_stop(code)
            self._emit_budget_notice(code)
        if state == "exhausted":
            raise TokenBudgetExceededError()
        if state == "unverifiable":
            raise TokenBudgetUnverifiableError()
        return state

    def mark_budget_stop(self, code):
        if self.token_budget is None:
            return
        self.token_budget.mark_stop(code)
        self._emit_budget_notice(code)

    def reserve_model_call(self, run_id, messages, *, invocation_params, metadata):
        budget = self.token_budget
        if budget is None:
            return
        call_id = str(run_id)
        if budget.has_reservation(call_id):
            if budget.unverifiable or budget.stop_code == "token_budget_unverifiable":
                self.check_budget()
            return
        self.check_budget()
        params = invocation_params if isinstance(invocation_params, Mapping) else {}
        metadata = metadata if isinstance(metadata, Mapping) else {}
        model_metadata = metadata.get("runtime_usage_model") or {}
        model_metadata = model_metadata if isinstance(model_metadata, Mapping) else {}
        max_output_tokens = params.get("max_tokens") or params.get(
            "max_completion_tokens"
        )
        if max_output_tokens is None:
            max_output_tokens = model_metadata.get("max_output_tokens")
        if type(max_output_tokens) is not int or max_output_tokens <= 0:
            budget.mark_unverifiable()
            self.check_budget()
        tools = params.get("tools")
        if tools is not None and not isinstance(tools, list):
            budget.mark_unverifiable()
            self.check_budget()
        try:
            estimated_input = _estimate_input_tokens(
                messages, tools, params.get("response_format")
            )
        except Exception:
            budget.mark_unverifiable()
            self.check_budget()
        reservation = estimated_input + max_output_tokens
        if not budget.reserve_call(call_id, reservation):
            self.mark_budget_stop("token_budget_exhausted")
            raise TokenBudgetExceededError()

    def _emit_budget_notice(self, code):
        from runtime_service.middlewares.execution_budget import (
            build_budget_notice,
            emit_budget_notice,
        )

        if self._budget_writer is None or not self.token_budget.claim_notice(code):
            return
        snapshot = self.token_budget.public_snapshot()
        notice = build_budget_notice(
            code=code,
            budget_scope="run",
            unit="tokens_total",
            graph_key=self.identity["graph_id"],
            limit=snapshot["max_tokens"],
            used=snapshot["known_used_tokens"],
            remaining=snapshot["remaining_tokens"],
        )
        if notice is not None:
            notice["run_id"] = self.identity["run_id"]
            notice["notice_id"] = (
                f"budget:{self.identity['run_id']}:tokens_total:run:{code}"
            )
            emit_budget_notice(notice, None, writer=self._budget_writer)

    async def on_chain_start(
        self, serialized, inputs, *, run_id, parent_run_id=None, **kwargs
    ):
        if not self._active:
            self._root = run_id
            self._active = True
            if self.token_budget:
                await self._write(
                    "begin_collection", self.token_budget.policy.as_dict()
                )
                await self._load_budget()
            else:
                await self._write("begin_collection")

    async def on_chain_end(self, outputs, *, run_id, **kwargs):
        if run_id == self._root:
            await self._finish_collection(self._degraded)
            self._active = False

    async def on_chain_error(self, error, *, run_id, **kwargs):
        if run_id == self._root:
            await self._finish_collection(
                self._degraded
                if self.gateway_budget
                or isinstance(
                    error, (TokenBudgetExceededError, TokenBudgetUnverifiableError)
                )
                else True
            )
            self._active = False

    async def _finish_collection(self, degraded):
        if self.gateway_budget:
            from runtime_service.gateway_budget.service import release

            for call_id, stop in list(self._gateway_leases.items()):
                call = self._calls.get(call_id)
                # 后台辅助任务（如异步 memory_extraction）可能晚于主图结束才完成模型调用，
                # 此时不可提前删掉其活跃租约，由其自身的 _finish_call 写完金额后再释放，
                # 否则连续下一轮对话/评测会在预算预检窗口被误判为 unverifiable (503)。
                if (
                    call is not None
                    and call.get("outcome") == "started"
                    and call.get("scope") == "auxiliary"
                ):
                    continue
                stop.set()
                try:
                    await asyncio.to_thread(release, self.identity, call_id)
                except Exception:
                    degraded = True
                self._gateway_leases.pop(call_id, None)
        if self.token_budget:
            await self._write(
                "finish_collection", degraded, self.token_budget.stop_code
            )
        else:
            await self._write("finish_collection", degraded)

    async def on_chat_model_start(
        self,
        serialized,
        messages,
        *,
        run_id,
        parent_run_id=None,
        metadata=None,
        tags=None,
        **kwargs,
    ):
        if self.token_budget:
            self.reserve_model_call(
                run_id,
                messages,
                invocation_params=kwargs.get("invocation_params"),
                metadata=metadata,
            )
        if run_id in self._calls:
            return
        metadata = metadata or {}
        model = metadata.get("runtime_usage_model") or {}
        model = model if isinstance(model, Mapping) else {}
        protocol = model.get("protocol")
        raw_provider = _identifier(model.get("provider")) or ""
        if protocol in {
            "openai-compatible",
            "openai_compatible",
        } or raw_provider.endswith(("-proxy", "-compatible")):
            self._usage_providers[run_id] = raw_provider or "openai-compatible"
        elif protocol == "deepseek":
            self._usage_providers[run_id] = raw_provider or "deepseek"
        elif protocol == "openai":
            self._usage_providers[run_id] = raw_provider or "openai"
        else:
            self._usage_providers[run_id] = raw_provider
        segments = [
            p
            for p in str(metadata.get("langgraph_checkpoint_ns") or "").split("|")
            if p
        ]
        namespace = [
            _identifier(p if index < len(segments) - 1 else p.split(":", 1)[0])
            for index, p in enumerate(segments)
        ]
        namespace = [p for p in namespace if p][:8]
        purpose = metadata.get("runtime_usage_purpose", "agent")
        if purpose not in {
            "agent",
            "summarization",
            "memory_extraction",
            "vision",
            "other",
        }:
            purpose = "other"
        if (
            purpose == "agent"
            and "summar" in str(metadata.get("langgraph_node", "")).lower()
        ):
            purpose = "summarization"
        call = {
            "model_call_id": str(run_id),
            "parent_call_id": uuid_string(parent_run_id),
            "model_id": uuid_string(model.get("model_id")),
            "provider": _identifier(model.get("provider")),
            "model_name": _identifier(model.get("model_name")),
            "scope": "auxiliary"
            if purpose in {"vision", "memory_extraction", "summarization"}
            else "subagent"
            if len(namespace) > 1
            else "primary",
            "purpose": purpose,
            "namespace": namespace,
            "pricing_snapshot": safe_pricing(model.get("pricing"))
            if uuid_string(model.get("model_id"))
            else None,
            "started_at": datetime.now(UTC).isoformat(),
            "ended_at": None,
            "outcome": "started",
            "tokens": empty_tokens(),
            "quality": "missing",
            "token_details": {},
            "usage_source": "missing",
            "estimated_cost_usd": None,
            "cost_reason": "incomplete_call",
        }
        self._calls[run_id] = call
        try:
            params = kwargs.get("invocation_params") or {}
            profile = _request_profile(
                messages, params.get("tools"), params.get("response_format")
            )
            profile_payload = {
                "event": "runtime.model_request.profile",
                "run_id": self.identity.get("run_id"),
                "project_id": self.identity.get("project_id"),
                "thread_id": self.identity.get("thread_id"),
                "model_call_id": str(run_id),
                "scope": call["scope"],
                "namespace": namespace,
                **profile,
            }
            for corr_key in ("platform_trace_id", "request_id"):
                corr_val = _identifier(metadata.get(corr_key))
                if corr_val:
                    profile_payload[corr_key] = corr_val
            log_context_metric(profile_payload)
        except Exception:
            logger.debug("Model request profile unavailable")
        if self.token_budget:
            self.token_budget.begin_call(str(run_id))
        if not self.gateway_budget:
            await self._write("upsert_call", call)

    async def _finish_call(self, run_id, response, outcome):
        if self.gateway_budget and run_id not in self._gateway_admitted:
            return
        call = self._calls.get(run_id)
        if call is None:
            self._degraded = True
            if self.token_budget:
                self.token_budget.release_call(str(run_id))
                self.token_budget.mark_unverifiable()
            return
        usage = normalize_usage(response, provider=self._usage_providers[run_id])
        if call["outcome"] != "started" and (
            call["quality"] in {"reported", "derived_from_reported"}
            or usage["quality"] not in {"reported", "derived_from_reported"}
        ):
            return
        if self.token_budget:
            self.token_budget.record_call(
                str(run_id),
                total_tokens=usage["tokens"]["total_tokens"],
                quality=usage["quality"],
            )
        _metrics["usage_" + usage["quality"]] += 1
        cost, reason = estimate_usage_cost(
            usage, call["pricing_snapshot"], outcome=outcome
        )
        call.update(
            tokens=usage["tokens"],
            quality=usage["quality"],
            usage_source=usage["source"],
            token_details=usage.get("details", {}),
            estimated_cost_usd=cost,
            cost_reason=reason,
            outcome=outcome,
            ended_at=datetime.now(UTC).isoformat(),
        )
        await self._write("upsert_call", call)
        if self.gateway_budget:
            from runtime_service.gateway_budget.service import release

            task = self._gateway_leases.pop(run_id, None)
            if task:
                task.set()
            try:
                await asyncio.to_thread(release, self.identity, run_id)
            except Exception:
                self._degraded = True
        if self.token_budget and self.token_budget.check() == "approaching":
            self._emit_budget_notice("token_budget_approaching")

    async def on_llm_end(self, response, *, run_id, **kwargs):
        await self._finish_call(run_id, response, "completed")

    async def on_llm_error(self, error, *, run_id, **kwargs):
        outcome = "cancelled" if isinstance(error, asyncio.CancelledError) else "failed"
        await self._finish_call(run_id, kwargs.get("response"), outcome)


class _TokenBudgetDispatchGuard(BaseCallbackHandler):
    """Sync guard because LangChain's sync bridge swallows coroutine errors."""

    raise_error = True
    # Let the async usage callback persist or refuse its preflight first.
    run_inline = False

    def __init__(self, usage: RuntimeUsageCallback):
        self.usage = usage

    def on_chat_model_start(self, serialized, messages, *, run_id, **kwargs):
        self.usage.reserve_model_call(
            run_id,
            messages,
            invocation_params=kwargs.get("invocation_params"),
            metadata=kwargs.get("metadata"),
        )


def with_runtime_usage(
    graph, config, *, graph_id: str, trusted_metadata: Mapping | None = None
):
    from runtime_service.gateway_budget.service import (
        GatewayBudgetUnverifiableError,
        enabled,
    )

    gateway_budget = enabled()
    policy = resolve_token_budget_policy()
    if not usage_enabled():
        return graph.with_config(config)
    metadata = config.get("metadata") or {}
    trusted = trusted_metadata or {}
    identity = {
        key: _identifier(trusted.get(key)) for key in ("tenant_id", "project_id")
    }
    identity.update(
        graph_id=_identifier(graph_id),
        thread_id=uuid_string(metadata.get("thread_id")),
        run_id=uuid_string(metadata.get("run_id")),
    )
    if not all(identity.values()):
        if policy:
            raise TokenBudgetUnverifiableError()
        if gateway_budget:
            raise GatewayBudgetUnverifiableError()
        return graph.with_config(config)
    callbacks = list(config.get("callbacks") or [])
    if not any(
        isinstance(c, RuntimeUsageCallback) and c.identity == identity
        for c in callbacks
    ):
        usage = RuntimeUsageCallback(identity)
        if usage.token_budget:
            callbacks.append(_TokenBudgetDispatchGuard(usage))
        if usage.gateway_budget:
            from runtime_service.gateway_budget.service import (
                GatewayBudgetDispatchGuard,
            )

            callbacks.append(GatewayBudgetDispatchGuard(usage))
        callbacks.append(usage)
    existing = (getattr(graph, "config", None) or {}).get("callbacks") or []
    return graph.with_config(
        {**config, "callbacks": [c for c in callbacks if c not in existing]}
    )


def usage_only_config(purpose: str) -> dict:
    """Preserve trusted usage handlers in hidden calls without adding content exporters."""
    from runtime_service.gateway_budget.service import GatewayBudgetDispatchGuard

    try:
        callbacks = get_config().get("callbacks") or []
    except RuntimeError:
        callbacks = []
    handlers = getattr(callbacks, "handlers", callbacks)
    return {
        "callbacks": [
            c
            for c in handlers
            if isinstance(
                c,
                (
                    RuntimeUsageCallback,
                    _TokenBudgetDispatchGuard,
                    GatewayBudgetDispatchGuard,
                ),
            )
        ],
        "metadata": {"runtime_usage_purpose": purpose},
    }


def current_runtime_usage_callback() -> RuntimeUsageCallback | None:
    try:
        callbacks = get_config().get("callbacks") or []
    except RuntimeError:
        return None
    handlers = getattr(callbacks, "handlers", callbacks)
    return next((c for c in handlers if isinstance(c, RuntimeUsageCallback)), None)


__all__ = [
    "RuntimeUsageCallback",
    "normalize_usage",
    "estimate_usage_cost",
    "with_runtime_usage",
    "usage_only_config",
    "current_runtime_usage_callback",
]

"""Shared in-state PII-safe summarization middleware without disk workspace offloading."""

from __future__ import annotations

from typing import Any

from deepagents.backends import StateBackend
from deepagents.middleware.summarization import compute_summarization_defaults

from runtime_service.middlewares.pii_redaction import PiiSummarizationMiddleware
from runtime_service.runtime.pii import PiiRedactionConfig


class InMemorySummarizationMiddleware(PiiSummarizationMiddleware):
    """Run PII-safe in-state summarization without disk offloading warnings."""

    def _offload_to_backend(self, backend: Any, messages: Any, session_id: str):
        return None

    async def _aoffload_to_backend(self, backend: Any, messages: Any, session_id: str):
        return None


def build_in_memory_summarization(
    model: Any,
    *,
    summary_prompt: str,
    pii_config: PiiRedactionConfig | None = None,
) -> InMemorySummarizationMiddleware:
    """Create a non-mutating, PII-safe in-state summarization middleware."""

    defaults = compute_summarization_defaults(model)
    return InMemorySummarizationMiddleware(
        model,
        StateBackend(),
        pii_config=pii_config,
        trigger=defaults["trigger"],
        keep=defaults["keep"],
        truncate_args_settings=defaults["truncate_args_settings"],
        summary_prompt=summary_prompt,
    )


__all__ = ["InMemorySummarizationMiddleware", "build_in_memory_summarization"]

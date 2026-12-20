"""Direct domain: Email retrieval (fenced as untrusted external content) and HITL-gated sending."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from runtime_service.services.enterprise_workflow_hybrid.backends.protocol import (
    DomainBackend,
)
from runtime_service.services.enterprise_workflow_hybrid.domain_registry import (
    DomainSpec,
    DomainToolSpec,
)
from runtime_service.services.enterprise_workflow_hybrid.domains._helpers import (
    fence_text,
    idem_key_from,
)


class SearchEmailsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(min_length=1, max_length=120)


class SendEmailInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    to: str = Field(min_length=3, max_length=160)
    subject: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=4000)


def _search_emails(args: dict[str, Any], backend: DomainBackend) -> dict[str, Any]:
    res = backend.search_emails(args["query"])
    for item in res.get("emails") or []:
        eid = item.get("email_id", "unknown")
        item["body"] = fence_text(item.get("body", ""), source=f"email:{eid}")
    return res


def _send_email(args: dict[str, Any], backend: DomainBackend) -> dict[str, Any]:
    return backend.send_email(
        to=args["to"],
        subject=args["subject"],
        body=args["body"],
        idempotency_key=idem_key_from(args),
    )


def build_email_domain() -> DomainSpec:
    return DomainSpec(
        domain="email",
        description="往来邮件检索（外部正文强隔离）与邮件发送",
        execution_mode="direct",
        tools=(
            DomainToolSpec(
                domain="email",
                name="search_emails",
                description="检索相关往来邮件及供应商声明",
                input_model=SearchEmailsInput,
                handler=_search_emails,
                action_kind="read",
            ),
            DomainToolSpec(
                domain="email",
                name="send_email",
                description="对外或对内发送正式邮件（HITL 确认后执行）",
                input_model=SendEmailInput,
                handler=_send_email,
                action_kind="write",
                risk_level="high",
            ),
        ),
    )

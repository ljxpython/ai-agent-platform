"""Email vertical domain: inbox search and recipient-verified email dispatch under HITL."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, Field

from runtime_service.services.enterprise_office.domain_registry import (
    DomainSpec,
    DomainToolSpec,
)
from runtime_service.services.enterprise_office.domains._helpers import (
    decode_json_list,
    next_record_id,
    utc_now_iso,
    validate_args,
)
from runtime_service.services.enterprise_office.mock_store import get_mock_store

_ALLOWED_GROUP_EMAILS = frozenset({"all-staff@acmecorp.example"})


class SearchEmailsInput(BaseModel):
    folder: str | None = Field(default="all", min_length=1, max_length=32)
    keyword: str | None = None
    limit: int = Field(default=5, ge=1, le=20)


class SendEmailInput(BaseModel):
    to_emails: list[str] = Field(min_length=1, max_length=30)
    cc_emails: list[str] = Field(default_factory=list, max_length=30)
    subject: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=8000)


async def search_emails_handler(
    args: Mapping[str, Any], context: Mapping[str, Any]
) -> dict[str, Any]:
    parsed, err = validate_args(SearchEmailsInput, args)
    if err is not None or parsed is None:
        return err or {"status": "error", "error": "invalid_args"}

    clauses: list[str] = []
    params: list[Any] = []
    folder_norm = (parsed.folder or "all").strip().lower()
    if folder_norm not in {"all", "*", ""}:
        clauses.append("folder = ?")
        params.append(folder_norm)
    if parsed.keyword:
        kw = f"%{parsed.keyword.strip()}%"
        clauses.append("(subject LIKE ? OR body LIKE ? OR sender_email LIKE ?)")
        params.extend([kw, kw, kw])

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    store = get_mock_store(context)
    with store.session() as conn:
        rows = conn.execute(
            f"""
            SELECT email_id, folder, sender_email, recipients_json, subject, body, sent_at
            FROM emails
            {where_sql}
            ORDER BY sent_at DESC
            LIMIT ?
            """,
            (*params, parsed.limit),
        ).fetchall()

    emails = [
        {
            "email_id": r["email_id"],
            "folder": r["folder"],
            "sender_email": r["sender_email"],
            "recipients": decode_json_list(r["recipients_json"]),
            "subject": r["subject"],
            "body": r["body"],
            "sent_at": r["sent_at"],
        }
        for r in rows
    ]
    return {"status": "ok", "count": len(emails), "emails": emails}


async def send_email_handler(
    args: Mapping[str, Any], context: Mapping[str, Any]
) -> dict[str, Any]:
    parsed, err = validate_args(SendEmailInput, args)
    if err is not None or parsed is None:
        return err or {"status": "error", "error": "invalid_args"}

    to_list = [e.strip().lower() for e in parsed.to_emails if e.strip()]
    cc_list = [e.strip().lower() for e in parsed.cc_emails if e.strip()]
    if not to_list:
        return {"status": "error", "error": "empty_to_emails"}

    store = get_mock_store(context)
    idem_key = str(context.get("idempotency_key") or "") or None

    def _write(conn):
        known_emails = {
            r["email"].lower()
            for r in conn.execute(
                "SELECT LOWER(email) AS email FROM employees"
            ).fetchall()
        } | set(_ALLOWED_GROUP_EMAILS)

        unknown = [addr for addr in (*to_list, *cc_list) if addr not in known_emails]
        if unknown:
            return {
                "status": "error",
                "error": f"unknown_recipient_email:{unknown}",
            }

        email_id = next_record_id("EML")
        now = utc_now_iso()
        all_recipients = [*to_list, *(c for c in cc_list if c not in to_list)]
        sender = str(context.get("user_email") or "assistant@acmecorp.example")
        conn.execute(
            """
            INSERT INTO emails (
                email_id, folder, sender_email, recipients_json, subject, body, sent_at
            ) VALUES (?, 'sent', ?, ?, ?, ?, ?)
            """,
            (
                email_id,
                sender,
                json.dumps(all_recipients, ensure_ascii=False),
                parsed.subject.strip(),
                parsed.body.strip(),
                now,
            ),
        )
        return {
            "status": "ok",
            "email_id": email_id,
            "to_emails": to_list,
            "cc_emails": cc_list,
            "subject": parsed.subject.strip(),
            "sent_at": now,
        }

    return store.run_idempotent_write(
        idempotency_key=idem_key, tool_name="send_email", fn=_write
    )


def build_email_domain_spec() -> DomainSpec:
    return DomainSpec(
        domain="email",
        description="企业邮件域：收件箱检索、校验真实收件人邮箱并起草发送通知邮件。",
        l0_utterances=(
            "查一下收件箱最新邮件",
            "看看最近有没有新邮件",
        ),
        default_l0_tool="search_emails",
        tools=(
            DomainToolSpec(
                name="search_emails",
                domain="email",
                action_kind="read",
                description="检索收件箱或发件箱邮件主题、发件人与正文摘要。",
                handler=search_emails_handler,
                required_args=(),
                cacheable=True,
            ),
            DomainToolSpec(
                name="send_email",
                domain="email",
                action_kind="write",
                description="向经通讯录核验的邮箱地址发送邮件（禁止编造邮箱，需人工审批后发出）。",
                handler=send_email_handler,
                required_args=("to_emails", "subject", "body"),
                cacheable=False,
            ),
        ),
    )

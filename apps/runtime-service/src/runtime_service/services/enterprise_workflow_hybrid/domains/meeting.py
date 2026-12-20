"""Direct domain: Meeting & Calendar."""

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


class SearchMeetingsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(min_length=1, max_length=120)


class CheckCalendarConflictsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    start_time: str = Field(min_length=4, max_length=40)
    end_time: str = Field(min_length=4, max_length=40)


class SaveMeetingMinutesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    meeting_id: str = Field(min_length=1, max_length=64)
    minutes: str = Field(min_length=1, max_length=2000)


class ScheduleMeetingInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=2, max_length=160)
    start_time: str = Field(min_length=4, max_length=40)
    end_time: str = Field(min_length=4, max_length=40)
    participants: list[str] = Field(min_length=1, max_length=20)


def _search_meetings(args: dict[str, Any], backend: DomainBackend) -> dict[str, Any]:
    res = backend.search_meetings(args["query"])
    for item in res.get("meetings") or []:
        if "minutes" in item:
            item["minutes"] = fence_text(
                item["minutes"], source=f"meeting:{item.get('meeting_id', 'unknown')}"
            )
    return res


def _check_conflicts(args: dict[str, Any], backend: DomainBackend) -> dict[str, Any]:
    return backend.check_calendar_conflicts(
        start_time=args["start_time"], end_time=args["end_time"]
    )


def _save_minutes(args: dict[str, Any], backend: DomainBackend) -> dict[str, Any]:
    return backend.save_meeting_minutes(
        meeting_id=args["meeting_id"],
        minutes=args["minutes"],
        idempotency_key=idem_key_from(args),
    )


def _schedule_meeting(args: dict[str, Any], backend: DomainBackend) -> dict[str, Any]:
    return backend.schedule_meeting(
        title=args["title"],
        start_time=args["start_time"],
        end_time=args["end_time"],
        participants=list(args["participants"]),
        idempotency_key=idem_key_from(args),
    )


def build_meeting_domain() -> DomainSpec:
    return DomainSpec(
        domain="meeting",
        description="会议纪要检索、日程冲突检查、纪要保存与预约会议",
        execution_mode="direct",
        tools=(
            DomainToolSpec(
                domain="meeting",
                name="search_meetings",
                description="检索历史会议与口头纪要",
                input_model=SearchMeetingsInput,
                handler=_search_meetings,
                action_kind="read",
            ),
            DomainToolSpec(
                domain="meeting",
                name="check_calendar_conflicts",
                description="检查指定时间窗内的会议冲突",
                input_model=CheckCalendarConflictsInput,
                handler=_check_conflicts,
                action_kind="read",
            ),
            DomainToolSpec(
                domain="meeting",
                name="save_meeting_minutes",
                description="保存会议纪要（HITL 确认后写入）",
                input_model=SaveMeetingMinutesInput,
                handler=_save_minutes,
                action_kind="write",
                risk_level="medium",
            ),
            DomainToolSpec(
                domain="meeting",
                name="schedule_meeting",
                description="预约新会议（HITL 确认后写入）",
                input_model=ScheduleMeetingInput,
                handler=_schedule_meeting,
                action_kind="write",
                risk_level="medium",
            ),
        ),
    )

"""Request and response schemas for on-call schedules and their overrides.

A schedule is layers in rising priority, read in one timezone. Each layer hands
off between its participants every `rotation_days` at a local time, and may be
restricted to chosen weekdays and hours. Whether each participant is in the
workspace and whether the timezone exists is held by `app.common.oncall_schedules`.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal, Optional

from pydantic import AwareDatetime, BaseModel, Field, field_validator, model_validator

from app.common.db.dynamo.team_oncall import OncallOverride, OncallSchedule
from app.common.oncall_rotation import OnCall, Span, Timeline

TIME_PATTERN = r"^([01][0-9]|2[0-3]):[0-5][0-9]$"

MAX_LAYERS = 10
"""The most layers one schedule may hold."""

MAX_PARTICIPANTS = 50
"""The most participants one layer may rotate through."""


class ParticipantBody(BaseModel):
    """One participant of a rotation: a person, by user id."""

    kind: Literal["user"] = "user"
    id: str = Field(min_length=1, max_length=64)


class RestrictionBody(BaseModel):
    """The local weekdays and hours a layer covers; `end` at or before `start` wraps past midnight."""

    weekdays: list[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4, 5, 6], min_length=1)
    start: str = Field(default="00:00", pattern=TIME_PATTERN)
    end: str = Field(default="00:00", pattern=TIME_PATTERN)

    @field_validator("weekdays")
    @classmethod
    def check_weekdays(cls, value: list[int]) -> list[int]:
        """Hold weekdays to distinct values from 0 (Monday) to 6, in order."""
        if any(not 0 <= day <= 6 for day in value):
            raise ValueError("weekdays run from 0 (Monday) to 6 (Sunday)")
        return sorted(set(value))


class LayerBody(BaseModel):
    """One rotation as a client sends it. A layer without `layer_id` is given one."""

    layer_id: Optional[str] = Field(default=None, min_length=1, max_length=64)
    name: str = Field(default="", max_length=120)
    participants: list[ParticipantBody] = Field(min_length=1, max_length=MAX_PARTICIPANTS)
    rotation_days: int = Field(default=7, ge=1, le=365)
    handoff_time: str = Field(default="09:00", pattern=TIME_PATTERN)
    starts_on: date
    restriction: Optional[RestrictionBody] = None


class ScheduleCreate(BaseModel):
    """The body a schedule create takes. `timezone` defaults to UTC."""

    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)
    timezone: str = Field(default="UTC", min_length=1, max_length=64)
    layers: list[LayerBody] = Field(default_factory=list, max_length=MAX_LAYERS)


class ScheduleUpdate(BaseModel):
    """The body a schedule patch takes: only the fields sent change, and `layers` replaces them whole."""

    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    description: Optional[str] = Field(default=None, max_length=2000)
    timezone: Optional[str] = Field(default=None, min_length=1, max_length=64)
    layers: Optional[list[LayerBody]] = Field(default=None, max_length=MAX_LAYERS)


class OverrideCreate(BaseModel):
    """The body an override create takes: who covers, from when, until when."""

    user_id: str = Field(min_length=1, max_length=64)
    starts_at: AwareDatetime
    ends_at: AwareDatetime

    @model_validator(mode="after")
    def check_window(self) -> "OverrideCreate":
        """Hold the override to a window that ends after it starts."""
        if self.ends_at <= self.starts_at:
            raise ValueError("ends_at must be after starts_at")
        return self


class ParticipantRead(BaseModel):
    """One participant as the API returns it."""

    kind: Literal["user"]
    id: str


class RestrictionRead(BaseModel):
    """A layer's restriction as the API returns it."""

    weekdays: list[int]
    start: str
    end: str


class LayerRead(BaseModel):
    """One layer as the API returns it."""

    layer_id: str
    name: str
    participants: list[ParticipantRead]
    rotation_days: int
    handoff_time: str
    starts_on: date
    restriction: Optional[RestrictionRead] = None


class ScheduleRead(BaseModel):
    """One schedule as the API returns it; layers rise in priority in list order."""

    id: str
    team_id: str
    name: str
    description: str
    timezone: str
    layers: list[LayerRead]
    created_by: str
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_row(cls, row: OncallSchedule) -> "ScheduleRead":
        """Build the response shape from a stored row.

        Args:
            row: The stored schedule.

        Returns:
            The schedule as the API returns it.
        """
        return cls(
            id=row.schedule_id,
            team_id=row.team_id,
            name=row.name,
            description=row.description,
            timezone=row.timezone,
            layers=[LayerRead.model_validate(layer.model_dump()) for layer in row.layers],
            created_by=row.created_by,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )


class ScheduleListRead(BaseModel):
    """Every schedule of a team, oldest first."""

    schedules: list[ScheduleRead]


class OverrideRead(BaseModel):
    """One override as the API returns it."""

    id: str
    schedule_id: str
    user_id: str
    starts_at: datetime
    ends_at: datetime
    created_by: str
    created_at: datetime

    @classmethod
    def from_row(cls, row: OncallOverride) -> "OverrideRead":
        """Build the response shape from a stored row.

        Args:
            row: The stored override.

        Returns:
            The override as the API returns it.
        """
        return cls(
            id=row.override_id,
            schedule_id=row.schedule_id,
            user_id=row.user_id,
            starts_at=row.starts_at,
            ends_at=row.ends_at,
            created_by=row.created_by,
            created_at=row.created_at,
        )


class OverrideListRead(BaseModel):
    """Every override of a schedule, earliest start first."""

    overrides: list[OverrideRead]


class OnCallRead(BaseModel):
    """Who is on call for a schedule at one instant; `user_id` is `None` when nobody covers it."""

    schedule_id: str
    at: datetime
    user_id: Optional[str] = None
    source: Optional[Literal["override", "layer"]] = None
    layer_id: Optional[str] = None
    override_id: Optional[str] = None

    @classmethod
    def from_resolution(cls, schedule_id: str, at: datetime, resolved: Optional[OnCall]) -> "OnCallRead":
        """Build the response shape from a resolution.

        Args:
            schedule_id: The schedule resolved.
            at: The instant resolved.
            resolved: Who covers it, or `None`.

        Returns:
            The resolution as the API returns it.
        """
        if resolved is None:
            return cls(schedule_id=schedule_id, at=at)
        return cls(
            schedule_id=schedule_id,
            at=at,
            user_id=resolved.user_id,
            source=resolved.source,
            layer_id=resolved.layer_id,
            override_id=resolved.override_id,
        )


class TimelineSpanRead(BaseModel):
    """One stretch of a timeline: who covers it, from when until when, and what put them there."""

    starts_at: datetime
    ends_at: datetime
    user_id: str
    source: Literal["override", "layer"]
    layer_id: Optional[str] = None
    override_id: Optional[str] = None

    @classmethod
    def from_span(cls, span: Span) -> "TimelineSpanRead":
        """Build the response shape from a resolved span.

        Args:
            span: The resolved span.

        Returns:
            The span as the API returns it.
        """
        return cls(
            starts_at=span.starts_at,
            ends_at=span.ends_at,
            user_id=span.user_id,
            source=span.source,
            layer_id=span.layer_id,
            override_id=span.override_id,
        )


class LayerTimelineRead(BaseModel):
    """What one layer alone puts on call over the window, before overrides and higher layers."""

    layer_id: str
    name: str
    spans: list[TimelineSpanRead]


class TimelineRead(BaseModel):
    """A schedule resolved over a window.

    `spans` is who is actually on call, a gap meaning nobody; `layers` is each
    layer's own rotation in rising priority; `overrides` is every override that
    meets the window, clipped to it.
    """

    schedule_id: str
    timezone: str
    starts_at: datetime
    ends_at: datetime
    spans: list[TimelineSpanRead]
    layers: list[LayerTimelineRead]
    overrides: list[TimelineSpanRead]

    @classmethod
    def from_timeline(
        cls, schedule: OncallSchedule, starts_at: datetime, ends_at: datetime, timeline: Timeline
    ) -> "TimelineRead":
        """Build the response shape from a resolved timeline.

        Args:
            schedule: The schedule resolved.
            starts_at: The window's start.
            ends_at: The window's end.
            timeline: The resolution.

        Returns:
            The timeline as the API returns it.
        """
        return cls(
            schedule_id=schedule.schedule_id,
            timezone=schedule.timezone,
            starts_at=starts_at,
            ends_at=ends_at,
            spans=[TimelineSpanRead.from_span(span) for span in timeline.spans],
            layers=[
                LayerTimelineRead(
                    layer_id=layer.layer_id,
                    name=layer.name,
                    spans=[TimelineSpanRead.from_span(span) for span in layer.spans],
                )
                for layer in timeline.layers
            ],
            overrides=[TimelineSpanRead.from_span(span) for span in timeline.overrides],
        )

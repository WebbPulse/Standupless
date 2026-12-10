"""Request and response schemas for escalation policies.

A policy is steps in order, each naming whom to notify and how long to wait for
an acknowledgement before the next, run through `repeat` more times after the
first pass. Whether each target exists is held by `app.common.escalation_policies`.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field

from app.common.db.dynamo.team_escalation import EscalationPolicy

MAX_STEPS = 20
"""The most steps one policy may hold."""

MAX_TARGETS = 10
"""The most targets one step may notify."""

MAX_REPEAT = 9
"""The most extra passes a policy may run."""


class TargetBody(BaseModel):
    """One target: a schedule of the same team, or a workspace member."""

    kind: Literal["schedule", "user"]
    id: str = Field(min_length=1, max_length=64)


class StepBody(BaseModel):
    """One step: whom to notify, and how many minutes to wait before the next."""

    targets: list[TargetBody] = Field(min_length=1, max_length=MAX_TARGETS)
    delay_minutes: int = Field(default=30, ge=1, le=1440)


class PolicyCreate(BaseModel):
    """The body a policy create takes."""

    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)
    steps: list[StepBody] = Field(min_length=1, max_length=MAX_STEPS)
    repeat: int = Field(default=0, ge=0, le=MAX_REPEAT)


class PolicyUpdate(BaseModel):
    """The body a policy patch takes: only the fields sent change, and `steps` replaces them whole."""

    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    description: Optional[str] = Field(default=None, max_length=2000)
    steps: Optional[list[StepBody]] = Field(default=None, min_length=1, max_length=MAX_STEPS)
    repeat: Optional[int] = Field(default=None, ge=0, le=MAX_REPEAT)


class TargetRead(BaseModel):
    """One target as the API returns it."""

    kind: Literal["schedule", "user"]
    id: str


class StepRead(BaseModel):
    """One step as the API returns it."""

    targets: list[TargetRead]
    delay_minutes: int


class PolicyRead(BaseModel):
    """One policy as the API returns it."""

    id: str
    team_id: str
    name: str
    description: str
    steps: list[StepRead]
    repeat: int
    created_by: str
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_row(cls, row: EscalationPolicy) -> "PolicyRead":
        """Build the response shape from a stored row.

        Args:
            row: The stored policy.

        Returns:
            The policy as the API returns it.
        """
        return cls(
            id=row.policy_id,
            team_id=row.team_id,
            name=row.name,
            description=row.description,
            steps=[StepRead.model_validate(step.model_dump()) for step in row.steps],
            repeat=row.repeat,
            created_by=row.created_by,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )


class PolicyListRead(BaseModel):
    """Every policy of a team, oldest first."""

    escalation_policies: list[PolicyRead]


class PositionRead(BaseModel):
    """Where a run of a policy begun at `started_at` stands at `at`, and whom it notifies there."""

    policy_id: str
    started_at: datetime
    at: datetime
    acknowledged_at: Optional[datetime] = None
    step_index: int
    cycle: int
    step_started_at: datetime
    next_escalation_at: Optional[datetime] = None
    exhausted: bool
    responders: list[str]

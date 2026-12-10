"""On-call schedule rows of the `team_config` table.

A team's schedules are rows at `team#<tid>#oncall_schedule#<id>`, each holding
its layers whole, since a schedule is read and written as one document. An
override is its own row at `team#<tid>#oncall_override#<sid>#<id>`, so adding
one never rewrites the schedule a teammate may be editing.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal, Optional

from boto3.dynamodb.conditions import Attr, Key
from pydantic import BaseModel, Field
from webbpulse.dynamodb import ConditionFailed, Repository

from app.common.db.dynamo.base import as_item, utc_now

ONCALL_SCHEDULE = "oncall_schedule"
"""The `kind` an on-call schedule row carries."""

ONCALL_OVERRIDE = "oncall_override"
"""The `kind` an on-call override row carries."""

ParticipantKind = Literal["user"]


def schedule_prefix(team_id: str) -> str:
    """The sort key prefix every on-call schedule of one team shares."""
    return f"team#{team_id}#oncall_schedule#"


def schedule_key(team_id: str, schedule_id: str) -> str:
    """The sort key of one on-call schedule."""
    return f"{schedule_prefix(team_id)}{schedule_id}"


def override_prefix(team_id: str, schedule_id: str = "") -> str:
    """The sort key prefix of one schedule's overrides, or of every override of the team."""
    base = f"team#{team_id}#oncall_override#"
    return f"{base}{schedule_id}#" if schedule_id else base


def override_key(team_id: str, schedule_id: str, override_id: str) -> str:
    """The sort key of one on-call override."""
    return f"{override_prefix(team_id, schedule_id)}{override_id}"


class Participant(BaseModel):
    """Who takes a turn in a rotation. Only people today; agents join once they have an identity."""

    kind: ParticipantKind = "user"
    id: str


class Restriction(BaseModel):
    """The local hours a layer covers, on chosen weekdays.

    `end` at or before `start` wraps past midnight, and the weekday is the one
    the window opened on.
    """

    weekdays: list[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4, 5, 6])
    start: str = "00:00"
    end: str = "00:00"


class Layer(BaseModel):
    """One rotation: participants take turns of `rotation_days`, handing off at `handoff_time`."""

    layer_id: str
    name: str = ""
    participants: list[Participant]
    rotation_days: int = 7
    handoff_time: str = "09:00"
    starts_on: date
    restriction: Optional[Restriction] = None


class OncallSchedule(BaseModel):
    """A team's on-call schedule: layers in rising priority, read in one timezone."""

    workspace_id: str
    config_key: str
    schedule_id: str
    team_id: str
    kind: str = ONCALL_SCHEDULE
    name: str
    description: str = ""
    timezone: str = "UTC"
    layers: list[Layer] = Field(default_factory=list)
    created_by: str
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class OncallOverride(BaseModel):
    """One person covering a schedule from `starts_at` until `ends_at`, ahead of every layer."""

    workspace_id: str
    config_key: str
    override_id: str
    schedule_id: str
    team_id: str
    kind: str = ONCALL_OVERRIDE
    user_id: str
    starts_at: datetime
    ends_at: datetime
    created_by: str
    created_at: datetime = Field(default_factory=utc_now)


class OncallRows:
    """The on-call schedule reads and writes of `TeamConfigRepository`, kept in one place."""

    _repository: Repository

    def get_oncall_schedule(self, workspace_id: str, team_id: str, schedule_id: str) -> OncallSchedule | None:
        """One on-call schedule of a team, or `None`."""
        if not workspace_id or not team_id or not schedule_id:
            return None
        item = self._repository.get({"workspace_id": workspace_id, "config_key": schedule_key(team_id, schedule_id)})
        return OncallSchedule.model_validate(dict(item)) if item is not None else None

    def list_oncall_schedules(self, workspace_id: str, team_id: str, *, limit: int = 200) -> list[OncallSchedule]:
        """Every on-call schedule of one team, oldest first."""
        if not workspace_id or not team_id:
            return []
        items = self._repository.iter_query(
            Key("workspace_id").eq(workspace_id) & Key("config_key").begins_with(schedule_prefix(team_id)),
            max_items=limit,
        )
        rows = [OncallSchedule.model_validate(dict(item)) for item in items]
        return sorted(rows, key=lambda row: (row.created_at, row.schedule_id))

    def create_oncall_schedule(self, row: OncallSchedule) -> OncallSchedule:
        """Store one new on-call schedule, raising `ConditionFailed` on a key collision."""
        self._repository.put(as_item(row), condition=Attr("config_key").not_exists())
        return row

    def replace_oncall_schedule(self, row: OncallSchedule) -> OncallSchedule | None:
        """Store an edited schedule whole, or `None` when it was deleted meanwhile."""
        stored = row.model_copy(update={"updated_at": utc_now()})
        try:
            self._repository.put(as_item(stored), condition=Attr("config_key").exists())
        except ConditionFailed:
            return None
        return stored

    def delete_oncall_schedule(self, workspace_id: str, team_id: str, schedule_id: str) -> bool:
        """Remove one schedule and its overrides, reporting whether the schedule was there."""
        key = {"workspace_id": workspace_id, "config_key": schedule_key(team_id, schedule_id)}
        if self._repository.get(key) is None:
            return False
        self._delete_prefix(workspace_id, override_prefix(team_id, schedule_id))
        self._repository.delete(key)
        return True

    def list_oncall_overrides(self, workspace_id: str, team_id: str, schedule_id: str) -> list[OncallOverride]:
        """Every override of one schedule, earliest start first."""
        items = self._repository.iter_query(
            Key("workspace_id").eq(workspace_id) & Key("config_key").begins_with(override_prefix(team_id, schedule_id)),
        )
        rows = [OncallOverride.model_validate(dict(item)) for item in items]
        return sorted(rows, key=lambda row: (row.starts_at, row.override_id))

    def create_oncall_override(self, row: OncallOverride) -> OncallOverride:
        """Store one new override, raising `ConditionFailed` on a key collision."""
        self._repository.put(as_item(row), condition=Attr("config_key").not_exists())
        return row

    def delete_oncall_override(self, workspace_id: str, team_id: str, schedule_id: str, override_id: str) -> bool:
        """Remove one override, reporting whether one was there."""
        key = {"workspace_id": workspace_id, "config_key": override_key(team_id, schedule_id, override_id)}
        if self._repository.get(key) is None:
            return False
        self._repository.delete(key)
        return True

    def delete_team_oncall(self, workspace_id: str, team_id: str) -> int:
        """Remove every on-call schedule and override of one team, for the team purge."""
        return self._delete_prefix(workspace_id, override_prefix(team_id)) + self._delete_prefix(
            workspace_id, schedule_prefix(team_id)
        )

    def _delete_prefix(self, workspace_id: str, prefix: str) -> int:
        """Delete every row of one workspace whose sort key starts with `prefix`."""
        keys = [
            {"workspace_id": workspace_id, "config_key": str(item["config_key"])}
            for item in self._repository.iter_query(
                Key("workspace_id").eq(workspace_id) & Key("config_key").begins_with(prefix),
            )
        ]
        return self._repository.delete_many(keys) if keys else 0

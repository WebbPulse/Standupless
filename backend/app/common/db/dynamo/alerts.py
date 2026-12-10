"""The `alerts` table: alerts a team's integrations raised, and the dedup rows that find them.

Two row kinds share a workspace partition, told apart by the `alert_key` prefix:

- `team#<tid>#alert#<id>`: one alert, holding its events and its escalation run whole.
- `team#<tid>#dedup#<integration>#<digest>`: the alert a dedup key currently names.
  The digest is a SHA-256 of the caller's dedup key, so any key up to the contract's
  limit fits in a sort key and none of it is stored outside the alert row.

The repository stores and reads rows only. Dedup, routing and the escalation run are
decided in `app.common.alert_intake`.
"""

from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Literal

from boto3.dynamodb.conditions import Attr, Key
from pydantic import BaseModel, Field
from webbpulse.dynamodb import ConditionFailed, Repository, TransactionCanceled

from app.common.db.dynamo.base import as_item, build_repository, delete_partition, utc_now
from app.common.db.dynamo.tables import ALERTS

AlertStatus = Literal["triggered", "acknowledged", "resolved"]
AlertAction = Literal["trigger", "acknowledge", "resolve"]
AlertSeverity = Literal["critical", "error", "warning", "info"]
DetailValue = str | int | float | bool

MAX_EVENTS = 50
"""The most recent events an alert keeps; older ones are dropped, the count is not."""

MAX_ESCALATION_HISTORY = 50
"""The most recent escalation steps a run keeps in its history."""


def alert_prefix(team_id: str) -> str:
    """The sort key prefix every alert of one team shares."""
    return f"team#{team_id}#alert#"


def alert_key(team_id: str, alert_id: str) -> str:
    """The sort key of one alert."""
    return f"{alert_prefix(team_id)}{alert_id}"


def dedup_digest(dedup_key: str) -> str:
    """The hex SHA-256 a dedup key is stored under."""
    return hashlib.sha256(dedup_key.encode()).hexdigest()


def dedup_row_key(team_id: str, integration_id: str, dedup_key: str) -> str:
    """The sort key of the row naming the alert one integration's dedup key points at."""
    return f"team#{team_id}#dedup#{integration_id}#{dedup_digest(dedup_key)}"


class AlertLink(BaseModel):
    """A link the sender attached, in the PagerDuty Events v2 shape."""

    href: str
    text: str = ""


class AlertEvent(BaseModel):
    """One event the integration sent for an alert."""

    action: AlertAction
    severity: AlertSeverity
    summary: str
    occurred_at: datetime
    received_at: datetime


class EscalationStepReached(BaseModel):
    """One step an escalation run moved to after its trigger, and who that step notified."""

    step_index: int
    cycle: int
    reached_at: datetime
    responders: list[str] = Field(default_factory=list)


class AlertEscalation(BaseModel):
    """Where an alert's escalation run stands: the policy, the step and who it notified."""

    policy_id: str
    started_at: datetime
    step_index: int = 0
    cycle: int = 0
    next_escalation_at: datetime | None = None
    responders: list[str] = Field(default_factory=list)
    history: list[EscalationStepReached] = Field(default_factory=list)


class Alert(BaseModel):
    """One alert: the latest event's content, its history, and its escalation run."""

    workspace_id: str
    alert_key: str
    alert_id: str
    team_id: str
    integration_id: str
    dedup_key: str
    status: AlertStatus = "triggered"
    severity: AlertSeverity
    summary: str
    source: str
    links: list[AlertLink] = Field(default_factory=list)
    custom_details: dict[str, DetailValue] = Field(default_factory=dict)
    events: list[AlertEvent] = Field(default_factory=list)
    event_count: int = 0
    escalation: AlertEscalation | None = None
    triggered_at: datetime
    acknowledged_at: datetime | None = None
    resolved_at: datetime | None = None
    version: int = 1
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class AlertRepository:
    """Reads and writes `alerts` rows, every method workspace first."""

    def __init__(self, repository: Repository | None = None) -> None:
        """Take an injected package repository, or build this table's own."""
        self._repository = build_repository(ALERTS, repository)

    def get_alert(self, workspace_id: str, team_id: str, alert_id: str) -> Alert | None:
        """One alert of a team, or `None`."""
        if not workspace_id or not team_id or not alert_id:
            return None
        item = self._repository.get(
            {"workspace_id": workspace_id, "alert_key": alert_key(team_id, alert_id)}, consistent=True
        )
        return Alert.model_validate(dict(item)) if item is not None else None

    def list_alerts(self, workspace_id: str, team_id: str, *, limit: int = 100) -> list[Alert]:
        """A team's alerts, newest first, at most `limit` of them."""
        if not workspace_id or not team_id:
            return []
        page = self._repository.query(
            Key("workspace_id").eq(workspace_id) & Key("alert_key").begins_with(alert_prefix(team_id)),
            limit=limit,
            ascending=False,
        )
        return [Alert.model_validate(dict(item)) for item in page.items]

    def pointed_alert(self, workspace_id: str, team_id: str, integration_id: str, dedup_key: str) -> Alert | None:
        """The alert an integration's dedup key currently names, resolved or not, or `None`."""
        item = self._repository.get(
            {"workspace_id": workspace_id, "alert_key": dedup_row_key(team_id, integration_id, dedup_key)},
            consistent=True,
        )
        if item is None:
            return None
        return self.get_alert(workspace_id, team_id, str(item["alert_id"]))

    def open_alert(self, row: Alert, *, replacing: str | None) -> bool:
        """Store a new alert and point its dedup key at it, in one transaction.

        Args:
            row: The new alert.
            replacing: The resolved alert the dedup key named until now, or `None` when it
                named none. The pointer is only moved off that exact alert, so two first
                triggers racing cannot both open one.

        Returns:
            Whether the alert was stored; `False` when another request moved the pointer first.
        """
        pointer_key = dedup_row_key(row.team_id, row.integration_id, row.dedup_key)
        condition = Attr("alert_key").not_exists() if replacing is None else Attr("alert_id").eq(replacing)
        pointer = {
            "workspace_id": row.workspace_id,
            "alert_key": pointer_key,
            "alert_id": row.alert_id,
            "team_id": row.team_id,
        }
        try:
            self._repository.transact_write(
                [
                    self._repository.put_action(as_item(row), condition=Attr("alert_key").not_exists()),
                    self._repository.put_action(pointer, condition=condition),
                ]
            )
        except TransactionCanceled as error:
            if error.conditional_check_failed:
                return False
            raise
        return True

    def replace_alert(self, row: Alert) -> Alert | None:
        """Store an edited alert whole, or `None` when another request changed it first.

        The stored `version` must still be the one `row` was read at; the stored row
        carries the next version.
        """
        stored = row.model_copy(update={"version": row.version + 1, "updated_at": utc_now()})
        try:
            self._repository.put(as_item(stored), condition=Attr("version").eq(row.version))
        except ConditionFailed:
            return None
        return stored

    def delete_team_alerts(self, workspace_id: str, team_id: str) -> int:
        """Remove every alert and dedup row of one team, for the team purge."""
        keys = [
            {"workspace_id": workspace_id, "alert_key": str(item["alert_key"])}
            for item in self._repository.iter_query(
                Key("workspace_id").eq(workspace_id) & Key("alert_key").begins_with(f"team#{team_id}#"),
            )
        ]
        return self._repository.delete_many(keys) if keys else 0

    def delete_workspace_rows(self, workspace_id: str) -> int:
        """Delete every row this table holds for one workspace, for the workspace purge."""
        return delete_partition(self._repository, ALERTS, workspace_id)

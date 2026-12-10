"""Escalation policy rows of the `team_config` table.

A team's policies are rows at `team#<tid>#escalation_policy#<id>`, each holding
its steps whole, since a policy is read and written as one document.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from boto3.dynamodb.conditions import Attr, Key
from pydantic import BaseModel, Field
from webbpulse.dynamodb import ConditionFailed, Repository

from app.common.db.dynamo.base import as_item, utc_now

ESCALATION_POLICY = "escalation_policy"
"""The `kind` an escalation policy row carries."""

TargetKind = Literal["schedule", "user"]


def policy_prefix(team_id: str) -> str:
    """The sort key prefix every escalation policy of one team shares."""
    return f"team#{team_id}#escalation_policy#"


def policy_key(team_id: str, policy_id: str) -> str:
    """The sort key of one escalation policy."""
    return f"{policy_prefix(team_id)}{policy_id}"


class EscalationTarget(BaseModel):
    """Who one step notifies: whoever a team schedule has on call, or one person."""

    kind: TargetKind
    id: str


class EscalationStep(BaseModel):
    """One step: notify its targets, then wait `delay_minutes` for an acknowledgement before the next."""

    targets: list[EscalationTarget]
    delay_minutes: int = 30


class EscalationPolicy(BaseModel):
    """A team's escalation policy: steps in order, run through `repeat` more times after the first."""

    workspace_id: str
    config_key: str
    policy_id: str
    team_id: str
    kind: str = ESCALATION_POLICY
    name: str
    description: str = ""
    steps: list[EscalationStep] = Field(default_factory=list)
    repeat: int = 0
    created_by: str
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class EscalationRows:
    """The escalation policy reads and writes of `TeamConfigRepository`, kept in one place."""

    _repository: Repository

    def get_escalation_policy(self, workspace_id: str, team_id: str, policy_id: str) -> EscalationPolicy | None:
        """One escalation policy of a team, or `None`."""
        if not workspace_id or not team_id or not policy_id:
            return None
        item = self._repository.get({"workspace_id": workspace_id, "config_key": policy_key(team_id, policy_id)})
        return EscalationPolicy.model_validate(dict(item)) if item is not None else None

    def list_escalation_policies(self, workspace_id: str, team_id: str, *, limit: int = 200) -> list[EscalationPolicy]:
        """Every escalation policy of one team, oldest first."""
        if not workspace_id or not team_id:
            return []
        items = self._repository.iter_query(
            Key("workspace_id").eq(workspace_id) & Key("config_key").begins_with(policy_prefix(team_id)),
            max_items=limit,
        )
        rows = [EscalationPolicy.model_validate(dict(item)) for item in items]
        return sorted(rows, key=lambda row: (row.created_at, row.policy_id))

    def create_escalation_policy(self, row: EscalationPolicy) -> EscalationPolicy:
        """Store one new policy, raising `ConditionFailed` on a key collision."""
        self._repository.put(as_item(row), condition=Attr("config_key").not_exists())
        return row

    def replace_escalation_policy(self, row: EscalationPolicy) -> EscalationPolicy | None:
        """Store an edited policy whole, or `None` when it was deleted meanwhile."""
        stored = row.model_copy(update={"updated_at": utc_now()})
        try:
            self._repository.put(as_item(stored), condition=Attr("config_key").exists())
        except ConditionFailed:
            return None
        return stored

    def delete_escalation_policy(self, workspace_id: str, team_id: str, policy_id: str) -> bool:
        """Remove one policy, reporting whether one was there."""
        key = {"workspace_id": workspace_id, "config_key": policy_key(team_id, policy_id)}
        if self._repository.get(key) is None:
            return False
        self._repository.delete(key)
        return True

    def delete_team_escalation_policies(self, workspace_id: str, team_id: str) -> int:
        """Remove every escalation policy of one team, for the team purge."""
        keys = [
            {"workspace_id": workspace_id, "config_key": str(item["config_key"])}
            for item in self._repository.iter_query(
                Key("workspace_id").eq(workspace_id) & Key("config_key").begins_with(policy_prefix(team_id)),
            )
        ]
        return self._repository.delete_many(keys) if keys else 0

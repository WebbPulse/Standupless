"""Alert integration rows of the `team_config` table.

A team's integrations are rows at `team#<tid>#alert_integration#<id>`. Each names the
API key that authenticates it, never the key itself, and the escalation policy each
severity routes to.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from boto3.dynamodb.conditions import Attr, Key
from pydantic import BaseModel, Field
from webbpulse.dynamodb import ConditionFailed, Repository

from app.common.db.dynamo.base import as_item, utc_now

ALERT_INTEGRATION = "alert_integration"
"""The `kind` an alert integration row carries."""

RouteSeverity = Literal["critical", "error", "warning", "info"]


def integration_prefix(team_id: str) -> str:
    """The sort key prefix every alert integration of one team shares."""
    return f"team#{team_id}#alert_integration#"


def integration_key(team_id: str, integration_id: str) -> str:
    """The sort key of one alert integration."""
    return f"{integration_prefix(team_id)}{integration_id}"


class SeverityRoute(BaseModel):
    """Alerts of these severities go to this escalation policy."""

    severities: list[RouteSeverity]
    policy_id: str


class AlertIntegration(BaseModel):
    """One source of alerts for a team: its key, and where each severity escalates."""

    workspace_id: str
    config_key: str
    integration_id: str
    team_id: str
    kind: str = ALERT_INTEGRATION
    name: str
    default_policy_id: str
    routes: list[SeverityRoute] = Field(default_factory=list)
    key_id: str = ""
    key_prefix: str = ""
    created_by: str
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)

    def policy_for(self, severity: RouteSeverity) -> str:
        """The escalation policy an alert of `severity` starts: the first matching route, else the default."""
        for route in self.routes:
            if severity in route.severities:
                return route.policy_id
        return self.default_policy_id


class AlertIntegrationRows:
    """The alert integration reads and writes of `TeamConfigRepository`, kept in one place."""

    _repository: Repository

    def get_alert_integration(self, workspace_id: str, team_id: str, integration_id: str) -> AlertIntegration | None:
        """One alert integration of a team, or `None`."""
        if not workspace_id or not team_id or not integration_id:
            return None
        item = self._repository.get(
            {"workspace_id": workspace_id, "config_key": integration_key(team_id, integration_id)}
        )
        return AlertIntegration.model_validate(dict(item)) if item is not None else None

    def list_alert_integrations(self, workspace_id: str, team_id: str, *, limit: int = 200) -> list[AlertIntegration]:
        """Every alert integration of one team, oldest first."""
        if not workspace_id or not team_id:
            return []
        items = self._repository.iter_query(
            Key("workspace_id").eq(workspace_id) & Key("config_key").begins_with(integration_prefix(team_id)),
            max_items=limit,
        )
        rows = [AlertIntegration.model_validate(dict(item)) for item in items]
        return sorted(rows, key=lambda row: (row.created_at, row.integration_id))

    def create_alert_integration_action(self, row: AlertIntegration) -> dict[str, Any]:
        """The transaction action storing one new integration, refused on a key collision."""
        return self._repository.put_action(as_item(row), condition=Attr("config_key").not_exists())

    def replace_alert_integration(self, row: AlertIntegration) -> AlertIntegration | None:
        """Store an edited integration whole, or `None` when it was deleted meanwhile."""
        stored = row.model_copy(update={"updated_at": utc_now()})
        try:
            self._repository.put(as_item(stored), condition=Attr("config_key").exists())
        except ConditionFailed:
            return None
        return stored

    def delete_alert_integration(self, workspace_id: str, team_id: str, integration_id: str) -> bool:
        """Remove one integration, reporting whether one was there."""
        key = {"workspace_id": workspace_id, "config_key": integration_key(team_id, integration_id)}
        if self._repository.get(key) is None:
            return False
        self._repository.delete(key)
        return True

    def delete_team_alert_integrations(self, workspace_id: str, team_id: str) -> int:
        """Remove every alert integration of one team, for the team purge."""
        keys = [
            {"workspace_id": workspace_id, "config_key": str(item["config_key"])}
            for item in self._repository.iter_query(
                Key("workspace_id").eq(workspace_id) & Key("config_key").begins_with(integration_prefix(team_id)),
            )
        ]
        return self._repository.delete_many(keys) if keys else 0

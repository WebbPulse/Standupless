"""Request and response schemas for alert integrations and the alert intake.

`AlertEventBody` is the public `POST /v1/alerts` contract, the PagerDuty Events v2
shape the first caller (Watchlamp, UPTM) sends. The integration schemas are the
team settings that mint the key a sender authenticates with and route each
severity to an escalation policy.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Literal, Optional

from pydantic import AwareDatetime, BaseModel, Field, field_validator

from app.common.db.dynamo.alerts import Alert, AlertAction, AlertEscalation, AlertSeverity, AlertStatus, DetailValue
from app.common.db.dynamo.team_alert_integrations import AlertIntegration, RouteSeverity

MAX_ROUTES = 4
"""The most severity routes one integration may hold, one per severity."""

MAX_LINKS = 20
"""The most links one alert event may carry."""

MAX_DETAILS_BYTES = 16_384
"""The largest `custom_details` an event may carry, measured as compact JSON."""

MAX_DETAIL_KEYS = 100
"""The most `custom_details` entries an event may carry."""


class RouteBody(BaseModel):
    """One route: alerts of these severities start this escalation policy."""

    severities: list[RouteSeverity] = Field(min_length=1, max_length=4)
    policy_id: str = Field(min_length=1, max_length=64)


class IntegrationCreate(BaseModel):
    """The body an integration create takes."""

    name: str = Field(min_length=1, max_length=120)
    default_policy_id: str = Field(min_length=1, max_length=64)
    routes: list[RouteBody] = Field(default_factory=list, max_length=MAX_ROUTES)


class IntegrationUpdate(BaseModel):
    """The body an integration patch takes: only the fields sent change, and `routes` replaces them whole."""

    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    default_policy_id: Optional[str] = Field(default=None, min_length=1, max_length=64)
    routes: Optional[list[RouteBody]] = Field(default=None, max_length=MAX_ROUTES)


class RouteRead(BaseModel):
    """One route as the API returns it."""

    severities: list[RouteSeverity]
    policy_id: str


class IntegrationRead(BaseModel):
    """One integration as the API returns it. The key shows only its display prefix."""

    integration_id: str
    team_id: str
    name: str
    default_policy_id: str
    routes: list[RouteRead]
    key_id: str
    key_prefix: str
    created_by: str
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_row(cls, row: AlertIntegration) -> "IntegrationRead":
        """Build the response from a stored integration."""
        return cls(
            integration_id=row.integration_id,
            team_id=row.team_id,
            name=row.name,
            default_policy_id=row.default_policy_id,
            routes=[RouteRead(severities=list(route.severities), policy_id=route.policy_id) for route in row.routes],
            key_id=row.key_id,
            key_prefix=row.key_prefix,
            created_by=row.created_by,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )


class IntegrationWithSecret(IntegrationRead):
    """An integration with its key's plaintext, shown once when it is minted or rotated."""

    secret: str


class IntegrationListRead(BaseModel):
    """A team's alert integrations."""

    integrations: list[IntegrationRead]


class LinkBody(BaseModel):
    """A link the sender attaches to an alert."""

    href: str = Field(min_length=1, max_length=2048)
    text: str = Field(default="", max_length=256)


class AlertEventBody(BaseModel):
    """One `POST /v1/alerts` event, in the PagerDuty Events v2 shape.

    `trigger` opens an alert or appends to the open one with the same `dedup_key`;
    `acknowledge` stops its escalation; `resolve` closes it. Repeating an event is
    safe: the same action on the same dedup key changes nothing further.
    """

    event_action: AlertAction
    dedup_key: str = Field(min_length=1, max_length=255)
    severity: AlertSeverity
    summary: str = Field(min_length=1, max_length=1024)
    source: str = Field(min_length=1, max_length=255)
    timestamp: Optional[AwareDatetime] = None
    links: list[LinkBody] = Field(default_factory=list, max_length=MAX_LINKS)
    custom_details: dict[str, DetailValue] = Field(default_factory=dict)

    @field_validator("custom_details")
    @classmethod
    def _bounded_details(cls, value: dict[str, DetailValue]) -> dict[str, DetailValue]:
        """Refuse details with too many entries or too large a JSON form.

        Args:
            value: The details as sent.

        Returns:
            The details unchanged.

        Raises:
            ValueError: When there are more than `MAX_DETAIL_KEYS` entries or the compact
                JSON is over `MAX_DETAILS_BYTES`.
        """
        if len(value) > MAX_DETAIL_KEYS:
            raise ValueError(f"custom_details may hold at most {MAX_DETAIL_KEYS} entries")
        if len(json.dumps(value, separators=(",", ":")).encode()) > MAX_DETAILS_BYTES:
            raise ValueError(f"custom_details may be at most {MAX_DETAILS_BYTES} bytes as JSON")
        return value


class AlertAccepted(BaseModel):
    """The 202 answer to an alert event.

    `status` is the alert's status after the event, or `ignored` when an acknowledge
    or resolve named a dedup key with no alert, in which case `alert_id` is empty.
    """

    alert_id: str
    dedup_key: str
    status: Literal["triggered", "acknowledged", "resolved", "ignored"]


class AlertError(BaseModel):
    """The body of a refused alert event."""

    error: Literal["invalid_key", "key_revoked"]


class EscalationRead(BaseModel):
    """Where an alert's escalation stands."""

    policy_id: str
    started_at: datetime
    step_index: int
    cycle: int
    next_escalation_at: Optional[datetime]
    responders: list[str]

    @classmethod
    def from_row(cls, row: AlertEscalation) -> "EscalationRead":
        """Build the response from a stored escalation run."""
        return cls(
            policy_id=row.policy_id,
            started_at=row.started_at,
            step_index=row.step_index,
            cycle=row.cycle,
            next_escalation_at=row.next_escalation_at,
            responders=list(row.responders),
        )


class AlertRead(BaseModel):
    """One alert as the API returns it."""

    alert_id: str
    team_id: str
    integration_id: str
    dedup_key: str
    status: AlertStatus
    severity: AlertSeverity
    summary: str
    source: str
    links: list[LinkBody]
    custom_details: dict[str, DetailValue]
    event_count: int
    escalation: Optional[EscalationRead]
    triggered_at: datetime
    acknowledged_at: Optional[datetime]
    resolved_at: Optional[datetime]
    updated_at: datetime

    @classmethod
    def from_row(cls, row: Alert) -> "AlertRead":
        """Build the response from a stored alert."""
        return cls(
            alert_id=row.alert_id,
            team_id=row.team_id,
            integration_id=row.integration_id,
            dedup_key=row.dedup_key,
            status=row.status,
            severity=row.severity,
            summary=row.summary,
            source=row.source,
            links=[LinkBody(href=link.href, text=link.text) for link in row.links],
            custom_details=dict(row.custom_details),
            event_count=row.event_count,
            escalation=EscalationRead.from_row(row.escalation) if row.escalation is not None else None,
            triggered_at=row.triggered_at,
            acknowledged_at=row.acknowledged_at,
            resolved_at=row.resolved_at,
            updated_at=row.updated_at,
        )


class AlertListRead(BaseModel):
    """A team's alerts, newest first."""

    alerts: list[AlertRead]

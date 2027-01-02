"""Alert intake: authenticate an integration key, then apply one alert event.

A `trigger` opens an alert, or appends to the open one when its integration already
has an alert open under the same dedup key. A new alert starts an escalation run of
the policy its severity routes to. An `acknowledge` freezes the run where it stands,
and a `resolve` closes the alert, so the next trigger with that dedup key opens a
new one. Repeating an acknowledge or a resolve changes nothing, which makes every
event safe for a sender to retry.

The escalation run is recorded on the alert: its policy, its step, who that step
notifies and when the next step is due. A new run gets a one-shot schedule for its
next step, and an acknowledge or resolve deletes the pending one; advancing the run
when that schedule fires is the teams escalation consumer's job, not this module's.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from webbpulse.dynamodb import new_ulid
from webbpulse.identity.api_keys import ApiKeyRecord, hash_key, is_api_key
from webbpulse.identity.storage import constant_time_equals

from app.common import escalation_schedules
from app.common.alert_integrations import INTEGRATION_ID_METADATA, TEAM_ID_METADATA
from app.common.api.dependencies.authz import ALERT_INTEGRATION_KEY_KIND
from app.common.api.dependencies.repositories import Repositories
from app.common.api.schemas.alerts import AlertAccepted, AlertEventBody
from app.common.db.dynamo.alerts import (
    MAX_EVENTS,
    Alert,
    AlertEscalation,
    AlertEvent,
    AlertLink,
    alert_key,
)
from app.common.db.dynamo.team_alert_integrations import AlertIntegration
from app.common.escalation import escalation_position
from app.common.escalation_policies import step_responders
from app.common.issue_templates import conflict

ATTEMPTS = 3
"""How many times an event is re-applied after losing a race on the same alert."""

IntakeError = Literal["invalid_key", "key_revoked"]


class IntakeRefused(Exception):
    """The presented credential does not authenticate an alert integration."""

    def __init__(self, error: IntakeError) -> None:
        """Carry why the credential was refused.

        Args:
            error: `invalid_key` for a credential that is not an integration key at all,
                `key_revoked` for one that was, but has been revoked, rotated or expired.
        """
        super().__init__(error)
        self.error: IntakeError = error


@dataclass(frozen=True)
class Sender:
    """The authenticated integration an event came from."""

    workspace_id: str
    integration: AlertIntegration


def authenticate(repositories: Repositories, presented: str | None) -> Sender:
    """Resolve a bearer credential to the integration it belongs to.

    A revoked key is told apart from an unknown one, unlike on product routes: the
    caller already holds the key's full plaintext, so the answer reveals nothing a
    guess could reach, and it lets a sender stop retrying with a key that will never
    work again.

    Args:
        repositories: A bundle carrying `api_keys`, `team_config` and `teams`.
        presented: The bearer credential, or `None` when the request carried none.

    Returns:
        The workspace and integration the key sends alerts for.

    Raises:
        IntakeRefused: `invalid_key` or `key_revoked`.
    """
    if not presented or not is_api_key(presented):
        raise IntakeRefused("invalid_key")
    key_hash = hash_key(presented)
    record = repositories.api_keys.get(key_hash)
    if record is None or not constant_time_equals(record.key_hash, key_hash):
        raise IntakeRefused("invalid_key")
    if record.kind != ALERT_INTEGRATION_KEY_KIND:
        raise IntakeRefused("invalid_key")
    if not record.is_usable():
        raise IntakeRefused("key_revoked")
    integration = _integration_of(repositories, record)
    if integration is None or integration.key_id != record.key_id:
        raise IntakeRefused("key_revoked")
    repositories.api_keys.touch(key_hash)
    return Sender(workspace_id=record.tenant_id, integration=integration)


def apply_event(repositories: Repositories, sender: Sender, body: AlertEventBody, now: datetime) -> AlertAccepted:
    """Apply one event to the alert its dedup key names.

    Args:
        repositories: A bundle carrying `alerts` and `team_config`.
        sender: The authenticated integration.
        body: The event.
        now: The instant the event was received.

    Returns:
        The alert's id, its dedup key and its status after the event.

    Raises:
        HTTPException: 409 when the alert kept changing under every attempt.
    """
    integration = sender.integration
    for _ in range(ATTEMPTS):
        current = repositories.alerts.pointed_alert(
            sender.workspace_id, integration.team_id, integration.integration_id, body.dedup_key
        )
        open_alert = current if current is not None and current.status != "resolved" else None
        if body.event_action == "trigger" and open_alert is None:
            created = _new_alert(repositories, sender, body, now)
            replacing = current.alert_id if current is not None else None
            if repositories.alerts.open_alert(created, replacing=replacing):
                escalation_schedules.schedule(created, now)
                return _accepted(created)
            continue
        if open_alert is None:
            return _accepted(current) if current is not None else _ignored(body)
        changed = _changed(repositories, open_alert, body, now)
        if changed is None:
            return _accepted(open_alert)
        stored = repositories.alerts.replace_alert(changed)
        if stored is not None:
            if body.event_action != "trigger":
                escalation_schedules.cancel(open_alert)
            return _accepted(stored)
    raise conflict("The alert changed while this event was applied; retry it")


def _integration_of(repositories: Repositories, record: ApiKeyRecord) -> AlertIntegration | None:
    """The integration a key's metadata names, or `None` when it or its team is gone.

    A deleted team keeps its integration rows until the purge has revoked their
    keys, so the team's own row decides whether the integration still counts.
    """
    team_id = str(record.metadata.get(TEAM_ID_METADATA, ""))
    if repositories.teams.get(record.tenant_id, team_id) is None:
        return None
    integration_id = str(record.metadata.get(INTEGRATION_ID_METADATA, ""))
    return repositories.team_config.get_alert_integration(record.tenant_id, team_id, integration_id)


def _new_alert(repositories: Repositories, sender: Sender, body: AlertEventBody, now: datetime) -> Alert:
    """A new triggered alert, with its escalation run started at `now`."""
    integration = sender.integration
    alert_id = new_ulid()
    return Alert(
        workspace_id=sender.workspace_id,
        alert_key=alert_key(integration.team_id, alert_id),
        alert_id=alert_id,
        team_id=integration.team_id,
        integration_id=integration.integration_id,
        dedup_key=body.dedup_key,
        severity=body.severity,
        summary=body.summary,
        source=body.source,
        links=[AlertLink(href=link.href, text=link.text) for link in body.links],
        custom_details=dict(body.custom_details),
        events=[_event(body, now)],
        event_count=1,
        escalation=_start_escalation(repositories, sender, body, now),
        triggered_at=now,
    )


def _start_escalation(
    repositories: Repositories, sender: Sender, body: AlertEventBody, now: datetime
) -> AlertEscalation | None:
    """Start a run of the policy the event's severity routes to, or `None` when that policy is gone."""
    integration = sender.integration
    policy_id = integration.policy_for(body.severity)
    policy = repositories.team_config.get_escalation_policy(sender.workspace_id, integration.team_id, policy_id)
    if policy is None or not policy.steps:
        return None
    position = escalation_position(policy, now, now)
    return AlertEscalation(
        policy_id=policy_id,
        started_at=now,
        step_index=position.step_index,
        cycle=position.cycle,
        next_escalation_at=position.next_escalation_at,
        responders=step_responders(repositories, policy, position.step_index, now),
    )


def _changed(repositories: Repositories, alert: Alert, body: AlertEventBody, now: datetime) -> Alert | None:
    """The open alert after the event, or `None` when the event changes nothing."""
    if body.event_action == "acknowledge" and alert.status == "acknowledged":
        return None
    update: dict[str, object] = {
        "events": [*alert.events, _event(body, now)][-MAX_EVENTS:],
        "event_count": alert.event_count + 1,
    }
    if body.event_action == "trigger":
        update.update(
            severity=body.severity,
            summary=body.summary,
            source=body.source,
            links=[AlertLink(href=link.href, text=link.text) for link in body.links],
            custom_details=dict(body.custom_details),
        )
    elif body.event_action == "acknowledge":
        update.update(
            status="acknowledged",
            acknowledged_at=now,
            escalation=_frozen(repositories, alert, now),
        )
    else:
        update.update(
            status="resolved",
            resolved_at=now,
            escalation=_frozen(repositories, alert, now),
        )
    return alert.model_copy(update=update)


def _frozen(repositories: Repositories, alert: Alert, now: datetime) -> AlertEscalation | None:
    """The alert's escalation run stopped at `now`: the step it reached, with nothing more due."""
    run = alert.escalation
    if run is None or run.next_escalation_at is None:
        return run
    policy = repositories.team_config.get_escalation_policy(alert.workspace_id, alert.team_id, run.policy_id)
    if policy is None or not policy.steps:
        return run.model_copy(update={"next_escalation_at": None})
    position = escalation_position(policy, run.started_at, now, acknowledged_at=now)
    return run.model_copy(
        update={"step_index": position.step_index, "cycle": position.cycle, "next_escalation_at": None}
    )


def _event(body: AlertEventBody, now: datetime) -> AlertEvent:
    """The history entry one event leaves on its alert."""
    return AlertEvent(
        action=body.event_action,
        severity=body.severity,
        summary=body.summary,
        occurred_at=body.timestamp or now,
        received_at=now,
    )


def _accepted(alert: Alert) -> AlertAccepted:
    """The 202 body for an event that reached an alert."""
    return AlertAccepted(alert_id=alert.alert_id, dedup_key=alert.dedup_key, status=alert.status)


def _ignored(body: AlertEventBody) -> AlertAccepted:
    """The 202 body for an acknowledge or resolve that named no alert."""
    return AlertAccepted(alert_id="", dedup_key=body.dedup_key, status="ignored")

"""The escalation consumer: moves a triggered alert's run to its next step when the delay is up.

Each pending step has a one-shot EventBridge Scheduler schedule
(`app.common.escalation_schedules`) that invokes this consumer once with the alert
and the step it was made for. The schedule is only a wake-up call. The consumer
re-reads the alert and advances it only while it is still triggered and still on
that step, so a duplicate delivery, a retry, or a schedule that outlived the
acknowledge or resolve that tried to delete it changes nothing. An advance
records the step reached and who it notifies, then schedules the step after it.

Notifying the responders is the delivery layer's job (STUP-826), not this one's.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, Literal, Mapping

from fastapi import APIRouter
from webbpulse.events import register_stream_consumer

from app.common.api.dependencies.repositories import Repositories
from app.common.composition.consumers import CONSUMERS
from app.common.db.dynamo.alerts import (
    MAX_ESCALATION_HISTORY,
    Alert,
    AlertEscalation,
    EscalationStepReached,
)
from app.common.db.dynamo.base import utc_now
from app.common.escalation import escalation_position
from app.common.escalation_policies import step_responders
from app.common.escalation_schedules import PendingStep, is_escalation, parse, pending_step, schedule

_log = logging.getLogger(__name__)

_GRANT = CONSUMERS["teams-escalation-consumer"]
"""The tables this consumer's function is granted."""

ATTEMPTS = 3
"""How many times an advance is re-applied after losing a race on the same alert."""

EARLY_TOLERANCE = timedelta(seconds=60)
"""How early a schedule may fire and still count as due, for clock skew between services."""

Outcome = Literal["advanced", "stale", "early", "contended", "malformed"]
"""What one delivery did: moved the run, found nothing to do, or could not apply."""


def advance(repositories: Repositories, step: PendingStep, now: datetime) -> Outcome:
    """Move the alert's run past `step` when it still stands there and the step is due.

    Args:
        repositories: A bundle carrying `alerts` and `team_config`.
        step: The alert and step the schedule was made for.
        now: The instant the schedule fired.

    Returns:
        `advanced` when the run moved on; `stale` when the alert is gone, no longer
        triggered, or already past the step; `early` when the step is not due yet;
        `contended` when the alert kept changing under every attempt.
    """
    for _ in range(ATTEMPTS):
        alert = repositories.alerts.get_alert(step.workspace_id, step.team_id, step.alert_id)
        current = pending_step(alert) if alert is not None else None
        if alert is None or current is None:
            return "stale"
        if current != step:
            schedule(alert, now)
            return "stale"
        run = alert.escalation
        if run is None or run.next_escalation_at is None:
            return "stale"
        if now + EARLY_TOLERANCE < run.next_escalation_at:
            return "early"
        advanced = _advanced(repositories, alert, run, max(now, run.next_escalation_at))
        moved = alert.model_copy(update={"escalation": advanced})
        stored = repositories.alerts.replace_alert(moved)
        if stored is not None:
            schedule(stored, now)
            return "advanced"
    return "contended"


def handle_record(repositories: Repositories, record: Mapping[str, Any], now: datetime | None = None) -> Outcome:
    """Handle one record a schedule delivered.

    Args:
        repositories: A bundle carrying `alerts` and `team_config`.
        record: One record of the invocation's `Records`.
        now: The instant to judge the step at, the current one by default.

    Returns:
        What the delivery did, `malformed` for a record that names no alert and step.
    """
    step = parse(record) if is_escalation(record) else None
    if step is None:
        _log.warning("An escalation record named no alert step.", extra={"event": "escalation.malformed"})
        return "malformed"
    outcome = advance(repositories, step, now or utc_now())
    _log.info(
        "Handled an escalation schedule.",
        extra={
            "event": "escalation.advance",
            "outcome": outcome,
            "workspace_id": step.workspace_id,
            "team_id": step.team_id,
            "alert_id": step.alert_id,
        },
    )
    return outcome


def build_router(repositories: Repositories | None = None) -> APIRouter:
    """The consumer's router, at the pass-through path with no API prefix.

    Args:
        repositories: The bundle to serve from; the function's own grant by default.
            Passing one in is what lets a test drive the consumer against moto's tables.

    Returns:
        The router.
    """
    bundle = repositories if repositories is not None else _GRANT.bundle()
    router = APIRouter()

    def consume(record: Mapping[str, Any]) -> None:
        """Handle one record against this function's bundle."""
        handle_record(_GRANT.narrow(bundle), record)

    register_stream_consumer(router, consume, log_event="teams.escalation.batch")
    return router


def _advanced(repositories: Repositories, alert: Alert, run: AlertEscalation, at: datetime) -> AlertEscalation:
    """The run read at `at` under its policy, with the step it reached recorded.

    A policy deleted since the run started stops the run where it stands, and so
    does a run that has used up every pass.
    """
    policy = repositories.team_config.get_escalation_policy(alert.workspace_id, alert.team_id, run.policy_id)
    if policy is None or not policy.steps:
        return run.model_copy(update={"next_escalation_at": None})
    position = escalation_position(policy, run.started_at, at)
    if (position.cycle, position.step_index) == (run.cycle, run.step_index):
        return run.model_copy(update={"next_escalation_at": position.next_escalation_at})
    responders = step_responders(repositories, policy, position.step_index, at)
    reached = EscalationStepReached(
        step_index=position.step_index,
        cycle=position.cycle,
        reached_at=position.step_started_at,
        responders=responders,
    )
    return run.model_copy(
        update={
            "step_index": position.step_index,
            "cycle": position.cycle,
            "next_escalation_at": position.next_escalation_at,
            "responders": responders,
            "history": [*run.history, reached][-MAX_ESCALATION_HISTORY:],
        }
    )

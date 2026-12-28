"""One-shot EventBridge Scheduler schedules that advance escalation runs on time.

Each pending step of a triggered alert's run has one `at()` schedule, named after
the alert and the step it waits on. It fires when the step's delay runs out,
invokes the events worker's teams escalation alias with which alert and step it
was made for, and deletes itself afterwards (`ActionAfterCompletion: DELETE`), so nothing is
left running between alerts.

The schedule is a wake-up call, not the state: the consumer re-reads the alert and
acts only when it still stands on that step. That is what makes creating a
schedule idempotent by name, and deleting one on acknowledge or resolve best
effort: a schedule that survives its delete finds the alert moved on and does
nothing.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Mapping

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from app.common.core.config import settings
from app.common.db.dynamo.alerts import Alert

if TYPE_CHECKING:  # pragma: no cover
    from mypy_boto3_scheduler import EventBridgeSchedulerClient

_log = logging.getLogger(__name__)

ESCALATION_SOURCE = "standupless.escalation"
"""The `eventSource` of the record each escalation schedule delivers."""

ESCALATION_EVENT = "ADVANCE"
"""The `eventName` of the record each escalation schedule delivers."""

MIN_LEAD = timedelta(seconds=15)
"""How far ahead a schedule is set at the least, so a step already due still fires."""

ROLE_SUFFIX = "-escalation-scheduler"
"""The scheduler role's name after the shared resource prefix."""

GROUP_SUFFIX = "-escalation"
"""The schedule group's name after the shared resource prefix."""

TARGET_SUFFIX = "-events"
"""The events worker function's name after the shared resource prefix."""

TARGET_ALIAS = "teams-escalation"
"""The events worker alias that routes an invocation to the teams escalation consumer."""

RETRY_ATTEMPTS = 3
"""How many times Scheduler retries an invocation that failed to reach the consumer."""

RETRY_MAX_AGE_SECONDS = 3600
"""How long Scheduler keeps retrying one invocation before dropping it."""


@dataclass(frozen=True)
class PendingStep:
    """The step of one alert's run that waits for its delay to elapse."""

    workspace_id: str
    team_id: str
    alert_id: str
    cycle: int
    step_index: int

    @property
    def name(self) -> str:
        """The schedule name, unique to the alert and the step it waits on."""
        return f"alert-{self.alert_id}-c{self.cycle}-s{self.step_index}"

    def record(self) -> dict[str, Any]:
        """The synthetic record the schedule delivers to the consumer."""
        return {
            "eventSource": ESCALATION_SOURCE,
            "eventName": ESCALATION_EVENT,
            "eventID": self.name,
            "workspace_id": self.workspace_id,
            "team_id": self.team_id,
            "alert_id": self.alert_id,
            "cycle": self.cycle,
            "step_index": self.step_index,
        }


def pending_step(alert: Alert) -> PendingStep | None:
    """The step an alert's run is waiting on, or `None` when nothing is due.

    Args:
        alert: The alert as stored.

    Returns:
        Its current step while it is triggered and its run has a next step, else `None`.
    """
    run = alert.escalation
    if alert.status != "triggered" or run is None or run.next_escalation_at is None:
        return None
    return PendingStep(
        workspace_id=alert.workspace_id,
        team_id=alert.team_id,
        alert_id=alert.alert_id,
        cycle=run.cycle,
        step_index=run.step_index,
    )


def is_escalation(record: Mapping[str, Any]) -> bool:
    """Whether one record was delivered by an escalation schedule.

    Args:
        record: One record of the invocation's `Records`.

    Returns:
        True for a schedule's record.
    """
    return str(record.get("eventSource", "")) == ESCALATION_SOURCE


def parse(record: Mapping[str, Any]) -> PendingStep | None:
    """The step one schedule record was made for, or `None` when it is malformed.

    Args:
        record: One record of the invocation's `Records`.

    Returns:
        The step, or `None` when an identifier is missing or a position is not a number.
    """
    workspace_id = str(record.get("workspace_id", ""))
    team_id = str(record.get("team_id", ""))
    alert_id = str(record.get("alert_id", ""))
    cycle = record.get("cycle")
    step_index = record.get("step_index")
    if not workspace_id or not team_id or not alert_id:
        return None
    if not isinstance(cycle, int) or not isinstance(step_index, int):
        return None
    return PendingStep(workspace_id, team_id, alert_id, cycle, step_index)


@dataclass(frozen=True)
class Wiring:
    """Where this function makes escalation schedules, and what they invoke."""

    group: str
    """The schedule group holding one schedule per pending step."""

    target_arn: str
    """The events worker alias each schedule invokes, which runs the teams escalation consumer."""

    role_arn: str
    """The role EventBridge Scheduler assumes to invoke the consumer."""


def wiring() -> Wiring | None:
    """This function's escalation wiring, derived from the scheduler role it may pass.

    The role, the group and the events worker share one resource prefix, so the role's
    ARN carries everything else: `arn:<partition>:iam::<account>:role/<prefix>` followed
    by `ROLE_SUFFIX` names the group `<prefix>` + `GROUP_SUFFIX` and the events worker
    `<prefix>` + `TARGET_SUFFIX`, qualified by `TARGET_ALIAS`, in the function's own region. One variable rather than
    three keeps the merged backend environments under Lambda's 4 KB limit.

    Returns:
        The wiring, or None when the role is unset or not shaped that way, or the region is unknown.
    """
    role_arn = settings.ESCALATION_SCHEDULE_ROLE_ARN
    region = _region()
    parts = role_arn.split(":", 5)
    if len(parts) != 6 or region is None or parts[2] != "iam" or not parts[4]:
        return None
    partition, account, resource = parts[1], parts[4], parts[5]
    name = resource.removeprefix("role/")
    if name == resource or not name.endswith(ROLE_SUFFIX) or name == ROLE_SUFFIX:
        return None
    prefix = name.removesuffix(ROLE_SUFFIX)
    return Wiring(
        group=f"{prefix}{GROUP_SUFFIX}",
        target_arn=f"arn:{partition}:lambda:{region}:{account}:function:{prefix}{TARGET_SUFFIX}:{TARGET_ALIAS}",
        role_arn=role_arn,
    )


def schedule(alert: Alert, now: datetime) -> bool:
    """Make sure the step an alert waits on has its one-shot schedule.

    A schedule that already exists under the step's name is left as it is, which
    makes a repeated call harmless. A failure is logged rather than raised: the
    alert is already stored, and failing its writer would not bring the schedule back.

    Args:
        alert: The alert as stored.
        now: The current instant, the earliest a schedule may fire.

    Returns:
        Whether the step now has a schedule.
    """
    step = pending_step(alert)
    run = alert.escalation
    wired = wiring()
    if step is None or run is None or run.next_escalation_at is None or wired is None:
        return False
    fire_at = max(run.next_escalation_at, now + MIN_LEAD)
    try:
        _client().create_schedule(
            Name=step.name,
            GroupName=wired.group,
            Description=f"Escalate alert {step.alert_id} past cycle {step.cycle} step {step.step_index}",
            ScheduleExpression=f"at({fire_at.strftime('%Y-%m-%dT%H:%M:%S')})",
            ScheduleExpressionTimezone="UTC",
            FlexibleTimeWindow={"Mode": "OFF"},
            ActionAfterCompletion="DELETE",
            Target={
                "Arn": wired.target_arn,
                "RoleArn": wired.role_arn,
                "Input": json.dumps({"Records": [step.record()]}),
                "RetryPolicy": {
                    "MaximumEventAgeInSeconds": RETRY_MAX_AGE_SECONDS,
                    "MaximumRetryAttempts": RETRY_ATTEMPTS,
                },
            },
        )
    except ClientError as error:
        if error.response.get("Error", {}).get("Code") == "ConflictException":
            return True
        _log_failure("escalation.schedule_failed", step)
        return False
    except BotoCoreError:
        _log_failure("escalation.schedule_failed", step)
        return False
    return True


def cancel(alert: Alert) -> None:
    """Delete the schedule of the step an alert was waiting on, best effort.

    Call it with the alert as it stood before the acknowledge or resolve. A schedule
    that is already gone, or that cannot be deleted, is left to fire into a re-read
    that finds the alert no longer triggered.

    Args:
        alert: The alert before the event that stopped its run.
    """
    step = pending_step(alert)
    wired = wiring()
    if step is None or wired is None:
        return
    try:
        _client().delete_schedule(Name=step.name, GroupName=wired.group)
    except ClientError as error:
        if error.response.get("Error", {}).get("Code") != "ResourceNotFoundException":
            _log_failure("escalation.cancel_failed", step)
    except BotoCoreError:
        _log_failure("escalation.cancel_failed", step)


def _client() -> EventBridgeSchedulerClient:
    """An EventBridge Scheduler client in the function's region."""
    return boto3.client("scheduler", region_name=_region())


def _region() -> str | None:
    """The function's region, or None when the settings leave it to be discovered."""
    region = settings.AWS_REGION
    return region if region and region != "auto" else None


def _log_failure(event: str, step: PendingStep) -> None:
    """Log a schedule call that failed, with the step it was for."""
    _log.exception(
        "An escalation schedule call failed.",
        extra={
            "event": event,
            "workspace_id": step.workspace_id,
            "team_id": step.team_id,
            "alert_id": step.alert_id,
            "schedule": step.name,
        },
    )

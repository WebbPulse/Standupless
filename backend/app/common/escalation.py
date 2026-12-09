"""Escalation progression: where a run of a policy stands at one instant.

A run starts at the first step when an alert triggers. Each step waits its
`delay_minutes` before the next, and after the last step the policy starts
over, `repeat` more times. Once the final pass's last step has waited out its
delay, the run is exhausted and stays on that step. An acknowledgement freezes
the run where it stood, and nothing escalates after it.

The position is a pure function of the policy, the start and the clock, so it
is the same whether a sweep, a one-shot schedule or a read computes it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

from app.common.db.dynamo.team_escalation import EscalationPolicy


@dataclass(frozen=True)
class EscalationPosition:
    """Where a run stands.

    Attributes:
        step_index: The step whose targets are notified, counted within one pass.
        cycle: The pass, 0 for the first and `repeat` for the last.
        step_started_at: When that step was reached.
        next_escalation_at: When the run moves on, or `None` once it is exhausted or acknowledged.
        exhausted: Whether every pass has run out without an acknowledgement.
    """

    step_index: int
    cycle: int
    step_started_at: datetime
    next_escalation_at: Optional[datetime]
    exhausted: bool


def escalation_position(
    policy: EscalationPolicy,
    started_at: datetime,
    at: datetime,
    acknowledged_at: Optional[datetime] = None,
) -> EscalationPosition:
    """The position of a run of `policy` begun at `started_at`, read at `at`.

    Args:
        policy: The policy the run follows; it must have at least one step.
        started_at: When the run began at the first step.
        at: The instant to read.
        acknowledged_at: When the alert was acknowledged, if it was.

    Returns:
        The step reached, and when the run next moves on.

    Raises:
        ValueError: When the policy has no steps.
    """
    if not policy.steps:
        raise ValueError("An escalation policy needs at least one step")
    frozen = acknowledged_at is not None and acknowledged_at <= at
    clock = acknowledged_at if frozen and acknowledged_at is not None else at
    count = len(policy.steps)
    total = count * (policy.repeat + 1)
    step_started = started_at
    position = 0
    while True:
        ends = step_started + timedelta(minutes=policy.steps[position % count].delay_minutes)
        last = position == total - 1
        if clock < ends or last:
            exhausted = last and clock >= ends
            return EscalationPosition(
                step_index=position % count,
                cycle=position // count,
                step_started_at=step_started,
                next_escalation_at=None if frozen or exhausted else ends,
                exhausted=exhausted,
            )
        step_started = ends
        position += 1

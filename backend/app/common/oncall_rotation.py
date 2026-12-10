"""Who is on call: the pure resolution of a schedule, its layers and overrides at one instant.

Rotations turn on the schedule's local wall clock, not on elapsed hours, so a
daily handoff at 09:00 stays at 09:00 across a daylight saving change, and a
shift that spans the change is an hour shorter or longer instead of drifting.

Layers rise in priority in the order they are listed: the last layer that
covers the instant decides. An override beats every layer, and of two
overlapping overrides the one made later wins.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Literal, Optional, Sequence

from app.common.db.dynamo.team_oncall import Layer, OncallOverride, OncallSchedule, Restriction
from app.common.recurrence import parse_time, resolve_zone

ResolutionSource = Literal["override", "layer"]


@dataclass(frozen=True)
class OnCall:
    """Who covers a schedule at one instant, and what put them there.

    Attributes:
        user_id: The person on call.
        source: Whether an override or a layer decided.
        layer_id: The deciding layer, when a layer decided.
        override_id: The deciding override, when an override decided.
    """

    user_id: str
    source: ResolutionSource
    layer_id: Optional[str] = None
    override_id: Optional[str] = None


def resolve_on_call(schedule: OncallSchedule, overrides: Sequence[OncallOverride], at: datetime) -> Optional[OnCall]:
    """Resolve who is on call for `schedule` at `at`.

    Args:
        schedule: The schedule whose layers rotate.
        overrides: The schedule's overrides, in any order.
        at: The instant to resolve, timezone aware.

    Returns:
        Who covers the instant, or `None` when no override or layer does.
    """
    instant = _aware(at)
    covering = [row for row in overrides if _aware(row.starts_at) <= instant < _aware(row.ends_at)]
    if covering:
        winner = max(covering, key=lambda row: (row.created_at, row.override_id))
        return OnCall(user_id=winner.user_id, source="override", override_id=winner.override_id)
    zone = resolve_zone(schedule.timezone)
    local = instant.astimezone(zone).replace(tzinfo=None)
    for layer in reversed(schedule.layers):
        user_id = layer_on_call(layer, local)
        if user_id is not None:
            return OnCall(user_id=user_id, source="layer", layer_id=layer.layer_id)
    return None


def layer_on_call(layer: Layer, local: datetime) -> Optional[str]:
    """The participant one layer puts on call at a naive local wall-clock time.

    Args:
        layer: The rotation to read.
        local: The schedule-local wall-clock time, without a timezone.

    Returns:
        The participant's id, or `None` before the layer starts, outside its
        restriction, or when it has nobody in it.
    """
    if not layer.participants:
        return None
    handoff = parse_time(layer.handoff_time)
    if local < datetime.combine(layer.starts_on, handoff):
        return None
    if layer.restriction is not None and not within_restriction(layer.restriction, local):
        return None
    shift_day = local.date() if local.time() >= handoff else local.date() - timedelta(days=1)
    turn = (shift_day - layer.starts_on).days // max(layer.rotation_days, 1)
    return layer.participants[turn % len(layer.participants)].id


def within_restriction(restriction: Restriction, local: datetime) -> bool:
    """Whether a naive local time falls in a restriction's window.

    Args:
        restriction: The weekdays and hours a layer covers.
        local: The schedule-local wall-clock time, without a timezone.

    Returns:
        True when the window that opened on an allowed weekday covers `local`.
    """
    start = parse_time(restriction.start)
    end = parse_time(restriction.end)
    clock = local.time()
    if start < end:
        return local.weekday() in restriction.weekdays and start <= clock < end
    if clock >= start:
        return local.weekday() in restriction.weekdays
    opened: date = local.date() - timedelta(days=1)
    return clock < end and opened.weekday() in restriction.weekdays


def _aware(value: datetime) -> datetime:
    """Read a naive datetime as UTC, leaving an aware one as is."""
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)

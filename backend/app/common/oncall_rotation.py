"""Who is on call: the pure resolution of a schedule, its layers and overrides at one instant.

Rotations turn on the schedule's local wall clock, not on elapsed hours, so a
daily handoff at 09:00 stays at 09:00 across a daylight saving change, and a
shift that spans the change is an hour shorter or longer instead of drifting.

Layers rise in priority in the order they are listed: the last layer that
covers the instant decides. An override beats every layer, and of two
overlapping overrides the one made later wins.

A timeline is the same resolution over a window, cut into spans at every
instant the answer can change: a handoff or restriction edge on the local
clock, an override's start or end, and a change of the zone's UTC offset.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Callable, Literal, Optional, Sequence
from zoneinfo import ZoneInfo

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


@dataclass(frozen=True)
class Span:
    """One stretch of a timeline over which the same person covers for the same reason.

    Attributes:
        starts_at: When the stretch begins, inclusive.
        ends_at: When the stretch ends, exclusive.
        user_id: The person on call.
        source: Whether an override or a layer decided.
        layer_id: The deciding layer, when a layer decided.
        override_id: The deciding override, when an override decided.
    """

    starts_at: datetime
    ends_at: datetime
    user_id: str
    source: ResolutionSource
    layer_id: Optional[str] = None
    override_id: Optional[str] = None


@dataclass(frozen=True)
class LayerTimeline:
    """What one layer alone would put on call over a window, ignoring overrides and higher layers.

    Attributes:
        layer_id: The layer.
        name: The layer's name.
        spans: Its covered stretches, earliest first.
    """

    layer_id: str
    name: str
    spans: tuple[Span, ...]


@dataclass(frozen=True)
class Timeline:
    """A schedule resolved over a window.

    Attributes:
        spans: Who is actually on call, earliest first; a gap means nobody is.
        layers: Each layer's own rotation, in the schedule's layer order.
        overrides: Each override that meets the window, clipped to it, earliest first.
    """

    spans: tuple[Span, ...]
    layers: tuple[LayerTimeline, ...]
    overrides: tuple[Span, ...]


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


def resolve_timeline(
    schedule: OncallSchedule, overrides: Sequence[OncallOverride], start: datetime, end: datetime
) -> Timeline:
    """Resolve `schedule` over the window from `start` to `end` as spans.

    Every span of `spans` agrees with `resolve_on_call` at each instant inside
    it, and adjacent stretches with the same person and reason are merged.

    Args:
        schedule: The schedule whose layers rotate.
        overrides: The schedule's overrides, in any order.
        start: The window's start, inclusive and timezone aware.
        end: The window's end, exclusive and timezone aware.

    Returns:
        The resolved spans, each layer's own rotation, and the overrides in the window.
    """
    window_start = _aware(start)
    window_end = _aware(end)
    if window_end <= window_start:
        return Timeline(spans=(), layers=(), overrides=())
    zone = resolve_zone(schedule.timezone)
    points = _change_points(schedule, overrides, zone, window_start, window_end)
    spans = _spans(points, window_end, lambda instant: resolve_on_call(schedule, overrides, instant))
    layers = tuple(
        LayerTimeline(
            layer_id=layer.layer_id,
            name=layer.name,
            spans=_spans(points, window_end, _layer_resolver(layer, zone)),
        )
        for layer in schedule.layers
    )
    clipped = sorted(
        (
            Span(
                starts_at=max(_aware(row.starts_at), window_start),
                ends_at=min(_aware(row.ends_at), window_end),
                user_id=row.user_id,
                source="override",
                override_id=row.override_id,
            )
            for row in overrides
            if _aware(row.starts_at) < window_end and _aware(row.ends_at) > window_start
        ),
        key=lambda span: (span.starts_at, span.ends_at, span.override_id or ""),
    )
    return Timeline(spans=spans, layers=layers, overrides=tuple(clipped))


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


def _layer_resolver(layer: Layer, zone: ZoneInfo) -> Callable[[datetime], Optional[OnCall]]:
    """A resolver that reads one layer alone at an aware instant."""

    def resolve(instant: datetime) -> Optional[OnCall]:
        """Who the layer puts on call at `instant`, as a layer resolution."""
        user_id = layer_on_call(layer, instant.astimezone(zone).replace(tzinfo=None))
        if user_id is None:
            return None
        return OnCall(user_id=user_id, source="layer", layer_id=layer.layer_id)

    return resolve


def _spans(
    points: Sequence[datetime], end: datetime, resolve: Callable[[datetime], Optional[OnCall]]
) -> tuple[Span, ...]:
    """Spans from resolving at each change point, merging neighbours that agree.

    Args:
        points: The window's start followed by every later change point, sorted and before `end`.
        end: The window's end.
        resolve: Who covers an instant.

    Returns:
        The covered stretches, earliest first.
    """
    spans: list[Span] = []
    for index, starts_at in enumerate(points):
        ends_at = points[index + 1] if index + 1 < len(points) else end
        resolved = resolve(starts_at)
        if resolved is None:
            continue
        previous = spans[-1] if spans else None
        if (
            previous is not None
            and previous.ends_at == starts_at
            and (previous.user_id, previous.source, previous.layer_id, previous.override_id)
            == (resolved.user_id, resolved.source, resolved.layer_id, resolved.override_id)
        ):
            spans[-1] = Span(
                starts_at=previous.starts_at,
                ends_at=ends_at,
                user_id=previous.user_id,
                source=previous.source,
                layer_id=previous.layer_id,
                override_id=previous.override_id,
            )
            continue
        spans.append(
            Span(
                starts_at=starts_at,
                ends_at=ends_at,
                user_id=resolved.user_id,
                source=resolved.source,
                layer_id=resolved.layer_id,
                override_id=resolved.override_id,
            )
        )
    return tuple(spans)


def _change_points(
    schedule: OncallSchedule, overrides: Sequence[OncallOverride], zone: ZoneInfo, start: datetime, end: datetime
) -> list[datetime]:
    """Every instant in the window at which who is on call can change, led by `start`.

    Args:
        schedule: The schedule whose layers rotate.
        overrides: The schedule's overrides.
        zone: The schedule's timezone.
        start: The window's start, aware.
        end: The window's end, aware.

    Returns:
        `start`, then every later candidate before `end`, sorted and distinct.
    """
    candidates: set[datetime] = set()
    for row in overrides:
        candidates.add(_aware(row.starts_at))
        candidates.add(_aware(row.ends_at))
    clocks: set[time] = {time(0, 0)}
    for layer in schedule.layers:
        clocks.add(parse_time(layer.handoff_time))
        if layer.restriction is not None:
            clocks.add(parse_time(layer.restriction.start))
            clocks.add(parse_time(layer.restriction.end))
    first_day = start.astimezone(zone).date() - timedelta(days=1)
    last_day = end.astimezone(zone).date() + timedelta(days=1)
    day = first_day
    while day <= last_day:
        for clock in clocks:
            for fold in (0, 1):
                local = datetime.combine(day, clock, tzinfo=zone).replace(fold=fold)
                candidates.add(local.astimezone(timezone.utc))
        day += timedelta(days=1)
    candidates.update(_offset_changes(zone, start, end))
    inside = sorted(instant for instant in candidates if start < instant < end)
    return [start, *inside]


def _offset_changes(zone: ZoneInfo, start: datetime, end: datetime) -> list[datetime]:
    """The instants in the window at which `zone` changes its UTC offset, to the second.

    Args:
        zone: The timezone.
        start: The window's start, aware.
        end: The window's end, aware.

    Returns:
        Each first instant carrying a new offset, earliest first.
    """
    changes: list[datetime] = []
    step = timedelta(hours=1)
    low = start
    while low < end:
        high = min(low + step, end)
        if low.astimezone(zone).utcoffset() != high.astimezone(zone).utcoffset():
            changes.append(_first_with_offset_of(zone, low, high))
        low = high
    return changes


def _first_with_offset_of(zone: ZoneInfo, low: datetime, high: datetime) -> datetime:
    """Bisect to the first second after `low` whose offset is `high`'s."""
    target = high.astimezone(zone).utcoffset()
    while high - low > timedelta(seconds=1):
        middle = low + (high - low) / 2
        middle = middle.replace(microsecond=0)
        if middle <= low:
            break
        if middle.astimezone(zone).utcoffset() == target:
            high = middle
        else:
            low = middle
    return high


def _aware(value: datetime) -> datetime:
    """Read a naive datetime as UTC, leaving an aware one as is."""
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)

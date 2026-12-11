"""On-call schedules: their reads and writes, their overrides, and who is on call now.

Held in `common` because the routes live in the teams domain and alert intake
resolves a schedule to the person it pages. Any team member may keep the team's
schedules and overrides, as with its templates and recurring issues, and every
participant must be a member of the workspace.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

from webbpulse.dynamodb import ConditionFailed

from app.common.api.dependencies.authz import AuthzContext
from app.common.api.dependencies.repositories import Repositories
from app.common.api.schemas.oncall import LayerBody, OverrideCreate, ScheduleCreate, ScheduleUpdate
from app.common.db.dynamo.base import utc_now
from app.common.db.dynamo.team_config import new_config_id
from app.common.db.dynamo.team_oncall import (
    Layer,
    OncallOverride,
    OncallSchedule,
    Participant,
    Restriction,
    override_key,
    schedule_key,
)
from app.common.issue_rules import not_found, require_team_member, require_team_reader, unprocessable
from app.common.issue_templates import conflict
from app.common.oncall_rotation import OnCall, Timeline, resolve_on_call, resolve_timeline
from app.common.recurrence import RecurrenceError, resolve_zone

MAX_PER_TEAM = 50
"""The most on-call schedules one team may keep."""

MAX_OVERRIDES = 200
"""The most overrides one schedule may hold."""

DEFAULT_TIMELINE_DAYS = 14
"""How far a timeline reaches when the caller names no end."""

MAX_TIMELINE_DAYS = 31
"""The longest window one timeline read may resolve."""


def list_schedules(repositories: Repositories, context: AuthzContext, team_id: str) -> list[OncallSchedule]:
    """Every on-call schedule of a team the caller may read.

    Args:
        repositories: The request's repository bundle.
        context: The caller.
        team_id: The team.

    Returns:
        The team's schedules, oldest first.
    """
    require_team_reader(repositories, context, team_id)
    return repositories.team_config.list_oncall_schedules(context.workspace_id, team_id)


def get_schedule(repositories: Repositories, context: AuthzContext, team_id: str, schedule_id: str) -> OncallSchedule:
    """One on-call schedule of a team the caller may read.

    Args:
        repositories: The request's repository bundle.
        context: The caller.
        team_id: The team.
        schedule_id: The schedule.

    Returns:
        The schedule.

    Raises:
        HTTPException: 404 when the team or schedule is invisible or absent.
    """
    require_team_reader(repositories, context, team_id)
    return _schedule(repositories, context.workspace_id, team_id, schedule_id)


def create_schedule(
    repositories: Repositories, context: AuthzContext, team_id: str, payload: ScheduleCreate
) -> OncallSchedule:
    """Create an on-call schedule for a team the caller writes in.

    Args:
        repositories: The request's repository bundle.
        context: The caller.
        team_id: The team.
        payload: The schedule's fields.

    Returns:
        The stored schedule.

    Raises:
        HTTPException: 422 for an unknown timezone or participant, 409 at the team's limit.
    """
    require_team_member(repositories, context, team_id)
    if len(repositories.team_config.list_oncall_schedules(context.workspace_id, team_id)) >= MAX_PER_TEAM:
        raise conflict(f"A team may keep at most {MAX_PER_TEAM} on-call schedules")
    schedule_id = new_config_id()
    row = OncallSchedule(
        workspace_id=context.workspace_id,
        config_key=schedule_key(team_id, schedule_id),
        schedule_id=schedule_id,
        team_id=team_id,
        name=payload.name.strip(),
        description=payload.description,
        timezone=_checked_zone(payload.timezone),
        layers=_layers(repositories, context.workspace_id, payload.layers),
        created_by=context.user_id,
    )
    try:
        return repositories.team_config.create_oncall_schedule(row)
    except ConditionFailed as exc:
        raise conflict("Schedule already exists") from exc


def update_schedule(
    repositories: Repositories, context: AuthzContext, team_id: str, schedule_id: str, payload: ScheduleUpdate
) -> OncallSchedule:
    """Change a schedule's fields; `layers` replaces them whole.

    Args:
        repositories: The request's repository bundle.
        context: The caller.
        team_id: The team.
        schedule_id: The schedule.
        payload: The fields to change.

    Returns:
        The stored schedule.

    Raises:
        HTTPException: 404 when absent, 422 for an unknown timezone or participant.
    """
    require_team_member(repositories, context, team_id)
    row = _schedule(repositories, context.workspace_id, team_id, schedule_id)
    changes: dict[str, object] = {}
    if payload.name is not None:
        changes["name"] = payload.name.strip()
    if payload.description is not None:
        changes["description"] = payload.description
    if payload.timezone is not None:
        changes["timezone"] = _checked_zone(payload.timezone)
    if payload.layers is not None:
        changes["layers"] = _layers(repositories, context.workspace_id, payload.layers)
    stored = repositories.team_config.replace_oncall_schedule(row.model_copy(update=changes))
    if stored is None:
        raise not_found()
    return stored


def delete_schedule(repositories: Repositories, context: AuthzContext, team_id: str, schedule_id: str) -> None:
    """Delete a schedule and its overrides.

    Args:
        repositories: The request's repository bundle.
        context: The caller.
        team_id: The team.
        schedule_id: The schedule.

    Raises:
        HTTPException: 404 when absent.
    """
    require_team_member(repositories, context, team_id)
    if not repositories.team_config.delete_oncall_schedule(context.workspace_id, team_id, schedule_id):
        raise not_found()


def list_overrides(
    repositories: Repositories, context: AuthzContext, team_id: str, schedule_id: str
) -> list[OncallOverride]:
    """Every override of one schedule.

    Args:
        repositories: The request's repository bundle.
        context: The caller.
        team_id: The team.
        schedule_id: The schedule.

    Returns:
        The overrides, earliest start first.
    """
    require_team_reader(repositories, context, team_id)
    _schedule(repositories, context.workspace_id, team_id, schedule_id)
    return repositories.team_config.list_oncall_overrides(context.workspace_id, team_id, schedule_id)


def create_override(
    repositories: Repositories, context: AuthzContext, team_id: str, schedule_id: str, payload: OverrideCreate
) -> OncallOverride:
    """Put one person on call for a schedule over a window, ahead of every layer.

    Args:
        repositories: The request's repository bundle.
        context: The caller.
        team_id: The team.
        schedule_id: The schedule.
        payload: Who covers and when.

    Returns:
        The stored override.

    Raises:
        HTTPException: 404 when the schedule is absent, 422 for a person outside
            the workspace, 409 at the schedule's limit.
    """
    require_team_member(repositories, context, team_id)
    _schedule(repositories, context.workspace_id, team_id, schedule_id)
    _require_workspace_member(repositories, context.workspace_id, payload.user_id)
    existing = repositories.team_config.list_oncall_overrides(context.workspace_id, team_id, schedule_id)
    if len(existing) >= MAX_OVERRIDES:
        raise conflict(f"A schedule may hold at most {MAX_OVERRIDES} overrides")
    override_id = new_config_id()
    row = OncallOverride(
        workspace_id=context.workspace_id,
        config_key=override_key(team_id, schedule_id, override_id),
        override_id=override_id,
        schedule_id=schedule_id,
        team_id=team_id,
        user_id=payload.user_id,
        starts_at=payload.starts_at,
        ends_at=payload.ends_at,
        created_by=context.user_id,
    )
    try:
        return repositories.team_config.create_oncall_override(row)
    except ConditionFailed as exc:
        raise conflict("Override already exists") from exc


def delete_override(
    repositories: Repositories, context: AuthzContext, team_id: str, schedule_id: str, override_id: str
) -> None:
    """Remove one override.

    Args:
        repositories: The request's repository bundle.
        context: The caller.
        team_id: The team.
        schedule_id: The schedule.
        override_id: The override.

    Raises:
        HTTPException: 404 when absent.
    """
    require_team_member(repositories, context, team_id)
    if not repositories.team_config.delete_oncall_override(context.workspace_id, team_id, schedule_id, override_id):
        raise not_found()


def on_call(
    repositories: Repositories, context: AuthzContext, team_id: str, schedule_id: str, at: Optional[datetime]
) -> tuple[datetime, Optional[OnCall]]:
    """Who is on call for one schedule at `at`, or now.

    Args:
        repositories: The request's repository bundle.
        context: The caller.
        team_id: The team.
        schedule_id: The schedule.
        at: The instant, or `None` for now.

    Returns:
        The instant resolved and who covers it, `None` when nobody does.
    """
    schedule = get_schedule(repositories, context, team_id, schedule_id)
    instant = at or utc_now()
    return instant, on_call_for(repositories, schedule, instant)


def timeline(
    repositories: Repositories,
    context: AuthzContext,
    team_id: str,
    schedule_id: str,
    start: Optional[datetime],
    end: Optional[datetime],
) -> tuple[OncallSchedule, datetime, datetime, Timeline]:
    """Resolve one schedule over a window into who is on call, layer by layer and overall.

    Args:
        repositories: The request's repository bundle.
        context: The caller.
        team_id: The team.
        schedule_id: The schedule.
        start: The window's start, or `None` for now.
        end: The window's end, or `None` for `DEFAULT_TIMELINE_DAYS` after the start.

    Returns:
        The schedule, the window's start and end, and the resolved timeline.

    Raises:
        HTTPException: 404 when the schedule is invisible or absent, 422 for a
            window that ends before it starts or reaches past `MAX_TIMELINE_DAYS`.
    """
    schedule = get_schedule(repositories, context, team_id, schedule_id)
    window_start = start or utc_now()
    window_end = end or window_start + timedelta(days=DEFAULT_TIMELINE_DAYS)
    if window_end <= window_start:
        raise unprocessable("to must be after from")
    if window_end - window_start > timedelta(days=MAX_TIMELINE_DAYS):
        raise unprocessable(f"A timeline may span at most {MAX_TIMELINE_DAYS} days")
    overrides = repositories.team_config.list_oncall_overrides(context.workspace_id, team_id, schedule_id)
    return schedule, window_start, window_end, resolve_timeline(schedule, overrides, window_start, window_end)


def on_call_for(repositories: Repositories, schedule: OncallSchedule, at: datetime) -> Optional[OnCall]:
    """Resolve a stored schedule with its overrides at one instant, without an authorization check.

    Args:
        repositories: A bundle carrying `team_config`.
        schedule: The schedule.
        at: The instant.

    Returns:
        Who covers it, or `None`.
    """
    overrides = repositories.team_config.list_oncall_overrides(
        schedule.workspace_id, schedule.team_id, schedule.schedule_id
    )
    return resolve_on_call(schedule, overrides, at)


def _schedule(repositories: Repositories, workspace_id: str, team_id: str, schedule_id: str) -> OncallSchedule:
    """One stored schedule, or a 404."""
    row = repositories.team_config.get_oncall_schedule(workspace_id, team_id, schedule_id)
    if row is None:
        raise not_found()
    return row


def _checked_zone(name: str) -> str:
    """The timezone name when it exists, or a 422."""
    try:
        resolve_zone(name.strip())
    except RecurrenceError as exc:
        raise unprocessable(str(exc)) from exc
    return name.strip()


def _layers(repositories: Repositories, workspace_id: str, bodies: list[LayerBody]) -> list[Layer]:
    """Stored layers from their bodies, every participant held to the workspace and every id made unique."""
    seen: set[str] = set()
    layers: list[Layer] = []
    for body in bodies:
        layer_id = body.layer_id or new_config_id()
        if layer_id in seen:
            raise unprocessable(f"Layer id {layer_id!r} appears twice")
        seen.add(layer_id)
        for participant in body.participants:
            _require_workspace_member(repositories, workspace_id, participant.id)
        layers.append(
            Layer(
                layer_id=layer_id,
                name=body.name,
                participants=[Participant(kind=item.kind, id=item.id) for item in body.participants],
                rotation_days=body.rotation_days,
                handoff_time=body.handoff_time,
                starts_on=body.starts_on,
                restriction=Restriction.model_validate(body.restriction.model_dump()) if body.restriction else None,
            )
        )
    return layers


def _require_workspace_member(repositories: Repositories, workspace_id: str, user_id: str) -> None:
    """Hold that a participant belongs to the workspace, or 422."""
    if repositories.memberships.get(workspace_id, user_id) is None:
        raise unprocessable(f"User {user_id!r} is not a member of this workspace")

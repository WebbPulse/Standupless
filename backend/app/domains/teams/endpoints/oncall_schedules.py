"""On-call schedule routes: a team's rotations, their overrides, and who is on call.

Any team member may keep the team's schedules and overrides. A patch replaces
`layers` whole when it sends them, so a client edits the list it read.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, Path, Query, Response, status
from pydantic import AwareDatetime

from app.common import oncall_schedules
from app.common.api.dependencies.authz import AuthzContext, Capability, require
from app.common.api.dependencies.repositories import Repositories, get_repositories
from app.common.api.schemas.oncall import (
    OnCallRead,
    OverrideCreate,
    OverrideListRead,
    OverrideRead,
    ScheduleCreate,
    ScheduleListRead,
    ScheduleRead,
    ScheduleUpdate,
    TimelineRead,
)

router = APIRouter()

SCHEDULES = "/{workspace_id}/teams/{team_id}/oncall-schedules"
ONE_SCHEDULE = f"{SCHEDULES}/{{schedule_id}}"


@router.get(SCHEDULES, response_model=ScheduleListRead)
def list_oncall_schedules(
    context: Annotated[AuthzContext, Depends(require(Capability.TEAM_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> ScheduleListRead:
    """Every on-call schedule of the team, oldest first."""
    rows = oncall_schedules.list_schedules(repositories, context, str(context.team_id))
    return ScheduleListRead(schedules=[ScheduleRead.from_row(row) for row in rows])


@router.post(SCHEDULES, response_model=ScheduleRead, status_code=status.HTTP_201_CREATED)
def create_oncall_schedule(
    payload: ScheduleCreate,
    context: Annotated[AuthzContext, Depends(require(Capability.TEAM_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> ScheduleRead:
    """Create an on-call schedule with its layers."""
    row = oncall_schedules.create_schedule(repositories, context, str(context.team_id), payload)
    return ScheduleRead.from_row(row)


@router.get(ONE_SCHEDULE, response_model=ScheduleRead)
def read_oncall_schedule(
    schedule_id: Annotated[str, Path(min_length=1)],
    context: Annotated[AuthzContext, Depends(require(Capability.TEAM_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> ScheduleRead:
    """One on-call schedule of the team."""
    row = oncall_schedules.get_schedule(repositories, context, str(context.team_id), schedule_id)
    return ScheduleRead.from_row(row)


@router.patch(ONE_SCHEDULE, response_model=ScheduleRead)
def update_oncall_schedule(
    payload: ScheduleUpdate,
    schedule_id: Annotated[str, Path(min_length=1)],
    context: Annotated[AuthzContext, Depends(require(Capability.TEAM_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> ScheduleRead:
    """Change a schedule's name, timezone or layers."""
    row = oncall_schedules.update_schedule(repositories, context, str(context.team_id), schedule_id, payload)
    return ScheduleRead.from_row(row)


@router.delete(ONE_SCHEDULE, status_code=status.HTTP_204_NO_CONTENT)
def delete_oncall_schedule(
    schedule_id: Annotated[str, Path(min_length=1)],
    context: Annotated[AuthzContext, Depends(require(Capability.TEAM_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> Response:
    """Delete a schedule and its overrides."""
    oncall_schedules.delete_schedule(repositories, context, str(context.team_id), schedule_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(f"{ONE_SCHEDULE}/on-call", response_model=OnCallRead)
def read_on_call(
    schedule_id: Annotated[str, Path(min_length=1)],
    context: Annotated[AuthzContext, Depends(require(Capability.TEAM_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
    at: Annotated[Optional[AwareDatetime], Query()] = None,
) -> OnCallRead:
    """Who is on call for the schedule at `at`, or now."""
    instant: datetime
    instant, resolved = oncall_schedules.on_call(repositories, context, str(context.team_id), schedule_id, at)
    return OnCallRead.from_resolution(schedule_id, instant, resolved)


@router.get(f"{ONE_SCHEDULE}/timeline", response_model=TimelineRead)
def read_oncall_timeline(
    schedule_id: Annotated[str, Path(min_length=1)],
    context: Annotated[AuthzContext, Depends(require(Capability.TEAM_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
    start: Annotated[Optional[AwareDatetime], Query(alias="from")] = None,
    end: Annotated[Optional[AwareDatetime], Query(alias="to")] = None,
) -> TimelineRead:
    """Who is on call for the schedule from `from` (now) to `to` (14 days on), at most 31 days."""
    schedule, starts_at, ends_at, resolved = oncall_schedules.timeline(
        repositories, context, str(context.team_id), schedule_id, start, end
    )
    return TimelineRead.from_timeline(schedule, starts_at, ends_at, resolved)


@router.get(f"{ONE_SCHEDULE}/overrides", response_model=OverrideListRead)
def list_oncall_overrides(
    schedule_id: Annotated[str, Path(min_length=1)],
    context: Annotated[AuthzContext, Depends(require(Capability.TEAM_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> OverrideListRead:
    """Every override of the schedule, earliest start first."""
    rows = oncall_schedules.list_overrides(repositories, context, str(context.team_id), schedule_id)
    return OverrideListRead(overrides=[OverrideRead.from_row(row) for row in rows])


@router.post(f"{ONE_SCHEDULE}/overrides", response_model=OverrideRead, status_code=status.HTTP_201_CREATED)
def create_oncall_override(
    payload: OverrideCreate,
    schedule_id: Annotated[str, Path(min_length=1)],
    context: Annotated[AuthzContext, Depends(require(Capability.TEAM_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> OverrideRead:
    """Put one person on call for the schedule over a window."""
    row = oncall_schedules.create_override(repositories, context, str(context.team_id), schedule_id, payload)
    return OverrideRead.from_row(row)


@router.delete(f"{ONE_SCHEDULE}/overrides/{{override_id}}", status_code=status.HTTP_204_NO_CONTENT)
def delete_oncall_override(
    schedule_id: Annotated[str, Path(min_length=1)],
    override_id: Annotated[str, Path(min_length=1)],
    context: Annotated[AuthzContext, Depends(require(Capability.TEAM_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> Response:
    """Remove one override."""
    oncall_schedules.delete_override(repositories, context, str(context.team_id), schedule_id, override_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)

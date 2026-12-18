"""Cycle routes: list, create, read, patch and delete, plus history, velocity, start today and end today.

Cycles are workspace scoped like issues, so the team is a query parameter or a
body field rather than a path segment, and every route decides visibility against
the cycle's own team through the service helpers. A cycle's status is never
stored: it is derived from its dates on the way out, so nothing has to write at
midnight for a cycle to become active.

A cycle's history and a team's velocity are folds over the daily snapshots the
rollup consumer writes, so neither route reads the `issues` table.
"""

from __future__ import annotations

from typing import Annotated, Optional

from fastapi import APIRouter, Depends, Path, Query, Response, status
from webbpulse.http import CursorPage

from app.common.api.dependencies.authz import AuthzContext, Capability, require
from app.common.api.dependencies.repositories import Repositories, get_repositories
from app.common.api.schemas.planning import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    CycleCapacityRead,
    CycleCreate,
    CycleEndToday,
    CycleHistoryPoint,
    CycleHistoryRead,
    CycleListRead,
    CycleRead,
    CycleStartToday,
    CycleStartTodayRead,
    CycleStatusField,
    CycleUpdate,
    VelocityCycleRead,
    VelocityRead,
)
from app.common.cycle_rollover import end_cycle_today as end_cycle_today_row
from app.common.cycle_rollover import start_cycle_today_read
from app.common.cycle_writes import CycleOrder
from app.common.cycle_writes import create_cycle as create_cycle_row
from app.common.cycle_writes import delete_cycle as delete_cycle_row
from app.common.cycle_writes import list_cycles as list_cycle_page
from app.common.cycle_writes import update_cycle as update_cycle_row
from app.common.db.dynamo.teams import DEFAULT_ESTIMATE_SCALE
from app.common.planning_rules import counts_unestimated, load_readable_cycle, not_found, require_team_reader
from app.common.team_time import local_date, team_today, timezone_of
from app.domains.planning.history import (
    average,
    burn_up,
    closed_cycles,
    planning_cycle,
    velocity_entry,
)

router = APIRouter()

ISO_DAY = r"^\d{4}-\d{2}-\d{2}$"
"""The shape a day filter on the cycle list takes, YYYY-MM-DD."""

VELOCITY_DEFAULT_CYCLES = 6
"""How many completed cycles a velocity reads when the caller names no count."""

VELOCITY_MAX_CYCLES = 12
"""The most completed cycles one velocity read folds over."""


@router.get("/{workspace_id}/cycles", response_model=CycleListRead)
def list_cycles(
    context: Annotated[AuthzContext, Depends(require(Capability.WORKSPACE_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
    workspace_id: Annotated[str, Path()],
    team_id: Annotated[str, Query()],
    status_filter: Annotated[Optional[CycleStatusField], Query(alias="status")] = None,
    cursor: Annotated[Optional[str], Query()] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
    include_sub_teams: Annotated[bool, Query()] = False,
    order: Annotated[CycleOrder, Query()] = "asc",
    start_date: Annotated[Optional[str], Query(pattern=ISO_DAY)] = None,
    end_date: Annotated[Optional[str], Query(pattern=ISO_DAY)] = None,
) -> CursorPage[CycleRead]:
    """One page of a team's cycles, by start date ascending.

    The team is required rather than optional: a workspace-wide cycle list is
    what the roadmap answers, and it answers it in date order across both entities
    rather than as an undated pile of one of them.

    The status filter is applied after the read because status is derived, so no
    index can carry it. `include_sub_teams` rolls in the cycles of the team's
    sub-teams the caller may read, so a private sub-team stays out for outsiders.
    `order=desc` lists newest first, and `start_date` and `end_date` keep only the
    cycles covering exactly those days, so a cycle page reads what it shows in
    one request rather than following the cursor through the team's history.
    """
    bodies, next_cursor = list_cycle_page(
        repositories,
        context,
        team_id,
        status_filter=status_filter,
        cursor=cursor,
        limit=limit,
        include_sub_teams=include_sub_teams,
        order=order,
        start_date=start_date,
        end_date=end_date,
    )
    return CycleListRead(items=bodies, next_cursor=next_cursor)


@router.post("/{workspace_id}/cycles", response_model=CycleRead, status_code=status.HTTP_201_CREATED)
def create_cycle(
    payload: CycleCreate,
    context: Annotated[AuthzContext, Depends(require(Capability.WORKSPACE_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
    workspace_id: Annotated[str, Path()],
) -> CycleRead:
    """Create a cycle in one team.

    Overlapping cycles are allowed: a team moving a cycle's dates would otherwise
    have to delete and recreate it, and nothing downstream assumes an issue belongs
    to at most one cycle in flight.
    """
    return create_cycle_row(repositories, context, payload)


@router.get("/{workspace_id}/cycles/velocity", response_model=VelocityRead)
def read_velocity(
    context: Annotated[AuthzContext, Depends(require(Capability.WORKSPACE_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
    workspace_id: Annotated[str, Path()],
    team_id: Annotated[str, Query()],
    limit: Annotated[int, Query(ge=1, le=VELOCITY_MAX_CYCLES)] = VELOCITY_DEFAULT_CYCLES,
) -> VelocityRead:
    """A team's completed work over its last completed cycles, and the cycle to plan next.

    Each cycle's figures are its value on its end date, so issues a cycle close
    carried out the day after still count toward the scope it ended with and not
    toward its completed work. Registered before the cycle id route so `velocity`
    is never read as a cycle id.
    """
    require_team_reader(repositories, context, team_id)
    team = repositories.teams.get(context.workspace_id, team_id)
    if team is None:
        raise not_found()

    today = local_date(timezone_of(team)).isoformat()
    counted = team.estimate_count_unestimated and team.estimate_scale != "off"
    cycles = repositories.planning.list_for_roadmap(context.workspace_id, team_id)
    entries = [
        velocity_entry(
            cycle,
            repositories.planning.list_cycle_history(context.workspace_id, team_id, cycle.cycle_id),
            counted,
        )
        for cycle in closed_cycles(cycles, today, limit)
    ]
    bodies = [
        VelocityCycleRead(
            cycle_id=entry.cycle.cycle_id,
            name=entry.cycle.name,
            start_date=entry.cycle.start_date,
            end_date=entry.cycle.end_date,
            completed_issues=entry.at_close.completed,
            completed_points=entry.at_close.completed_points,
            scope_issues=entry.at_close.scope,
            scope_points=entry.at_close.scope_points,
            carried_out=entry.cycle.carry.carried_out,
            carried_out_points=entry.cycle.carry.counting_unestimated(counted).carried_out_points,
        )
        for entry in entries
    ]

    upcoming: Optional[CycleCapacityRead] = None
    target = planning_cycle(cycles, today)
    if target is not None:
        upcoming = CycleCapacityRead(
            cycle_id=target.cycle_id,
            name=target.name,
            status=target.status(today),  # pyright: ignore[reportArgumentType]
            start_date=target.start_date,
            end_date=target.end_date,
            scope_issues=target.counts.scope,
            scope_points=target.counted_points(counted).scope,
            carried_in=target.carry.carried_in,
            carried_in_points=target.carry.counting_unestimated(counted).carried_in_points,
        )

    return VelocityRead(
        team_id=team_id,
        estimate_scale=team.estimate_scale or DEFAULT_ESTIMATE_SCALE,
        cycles=bodies,
        average_points=average([body.completed_points for body in bodies]),
        average_issues=average([body.completed_issues for body in bodies]),
        upcoming=upcoming,
    )


@router.get("/{workspace_id}/cycles/{cycle_id}/history", response_model=CycleHistoryRead)
def read_cycle_history(
    context: Annotated[AuthzContext, Depends(require(Capability.WORKSPACE_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
    workspace_id: Annotated[str, Path()],
    cycle_id: Annotated[str, Path()],
    team_id: Annotated[str, Query()],
) -> CycleHistoryRead:
    """A cycle's daily scope, started and completed figures, from its first day on.

    One value per day up to today or the cycle's end, whichever is sooner. A day
    with no move of its own carries the previous day's value forward, and today
    always reads the live counters.
    """
    cycle = load_readable_cycle(repositories, context, team_id, cycle_id)
    today = team_today(repositories, context.workspace_id, team_id).isoformat()
    snapshots = repositories.planning.list_cycle_history(context.workspace_id, team_id, cycle_id)
    counted = counts_unestimated(repositories, context.workspace_id, team_id)
    return CycleHistoryRead(
        cycle_id=cycle.cycle_id,
        team_id=cycle.team_id,
        start_date=cycle.start_date,
        end_date=cycle.end_date,
        status=cycle.status(today),  # pyright: ignore[reportArgumentType]
        today=today,
        days=[CycleHistoryPoint(**vars(day)) for day in burn_up(cycle, snapshots, today, counted)],
    )


@router.get("/{workspace_id}/cycles/{cycle_id}", response_model=CycleRead)
def read_cycle(
    context: Annotated[AuthzContext, Depends(require(Capability.WORKSPACE_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
    workspace_id: Annotated[str, Path()],
    cycle_id: Annotated[str, Path()],
    team_id: Annotated[str, Query()],
) -> CycleRead:
    """One cycle, or a 404 when the caller cannot see its team."""
    cycle = load_readable_cycle(repositories, context, team_id, cycle_id)
    return CycleRead.from_row(
        cycle,
        team_today(repositories, context.workspace_id, team_id).isoformat(),
        count_unestimated=counts_unestimated(repositories, context.workspace_id, team_id),
    )


@router.patch("/{workspace_id}/cycles/{cycle_id}", response_model=CycleRead)
def update_cycle(
    payload: CycleUpdate,
    context: Annotated[AuthzContext, Depends(require(Capability.WORKSPACE_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
    workspace_id: Annotated[str, Path()],
    cycle_id: Annotated[str, Path()],
) -> CycleRead:
    """Patch a cycle's name, dates, goal or cancellation, under Linear's cycle rules.

    The row is read first and written whole, so the counters the consumer maintains
    ride along untouched: a patch here must never become a second write path into
    the numbers the stream owns. A 422 answers a start date already in the past or
    any date moved behind today. Extending a cycle into the next one moves that
    next cycle's start to the day after, and a 409 answers an extension that would
    leave it no days. A name ending in a number renumbers the automatically named
    cycles after it.
    """
    return update_cycle_row(repositories, context, cycle_id, payload)


@router.post("/{workspace_id}/cycles/{cycle_id}/start-today", response_model=CycleStartTodayRead)
def start_cycle_today(
    payload: CycleStartToday,
    context: Annotated[AuthzContext, Depends(require(Capability.WORKSPACE_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
    workspace_id: Annotated[str, Path()],
    cycle_id: Annotated[str, Path()],
) -> CycleStartTodayRead:
    """Start the team's next upcoming cycle today, as Linear's "Start cycle today" does.

    The current cycle ends yesterday and its unfinished issues roll into the
    started one under the cycle close's own rule, while the started cycle keeps
    its end date. A 409 answers a cycle that is not the next upcoming one, and a
    current cycle that itself started today.
    """
    return start_cycle_today_read(repositories, context, payload.team_id, cycle_id)


@router.post("/{workspace_id}/cycles/{cycle_id}/end-today", response_model=CycleRead)
def end_cycle_today(
    payload: CycleEndToday,
    context: Annotated[AuthzContext, Depends(require(Capability.WORKSPACE_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
    workspace_id: Annotated[str, Path()],
    cycle_id: Annotated[str, Path()],
) -> CycleRead:
    """End the team's current cycle at the close of today, as Linear's "End cycle today" does.

    Today is the team's own day in its timezone. The cycle after keeps its dates,
    and the hourly cycle close rolls the unfinished issues on once today is over.
    A 409 answers a cycle that is not current.
    """
    return end_cycle_today_row(repositories, context, payload.team_id, cycle_id)


@router.delete("/{workspace_id}/cycles/{cycle_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_cycle(
    context: Annotated[AuthzContext, Depends(require(Capability.WORKSPACE_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
    workspace_id: Annotated[str, Path()],
    cycle_id: Annotated[str, Path()],
    team_id: Annotated[str, Query()],
) -> Response:
    """Delete a cycle, leaving every issue that pointed at it in place.

    The issues are not rewritten: an issue carrying a dead cycle id reads as
    unassigned, and rewriting a team's whole issue set from a planning route
    would be exactly the second write path the design forbids. The cycle's daily
    snapshots go with it.
    """
    delete_cycle_row(repositories, context, team_id, cycle_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)

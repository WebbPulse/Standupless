"""The workspace bootstrap a local store loads from: reference data, then each team's issues by phase.

Every read is narrowed to what the caller may see before anything is fetched: the
teams are the ones `can_see_team` allows, each issue page names one team the
caller must be able to read, and every row is passed through the same reader the
issue routes use, so a private ask outside the caller's reach never leaves the
server. The workspace comes from the authorization context, never the request.

An issue page reads the board partitions of one team in a fixed order, live
columns only, so archived and deleted rows are never read. Its cursor records
which partition it stopped in, where, and when the first page was read; the last
page hands out the change feed cursor from that first moment, so a write that
lands while the pages are being read is caught by the first delta.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Mapping, Optional

from webbpulse.dynamodb import encode_start_key
from webbpulse.http import weak_etag

from app.common import labels as team_labels
from app.common import team_workflow, workspace_members
from app.common.api.dependencies.authz import AuthzContext
from app.common.api.dependencies.repositories import Repositories
from app.common.api.pagination import resume_key
from app.common.api.schemas.planning import CycleRead, MilestoneRead, ProjectRead
from app.common.api.schemas.sync import SyncIssuePageRead, SyncIssueRead, SyncPhase, SyncReferenceRead
from app.common.api.schemas.teams import LabelRead, StatusRead, TeamRead
from app.common.db.dynamo.base import utc_now
from app.common.db.dynamo.issues import Issue, as_issue, triage_ws_team_status, ws_team_status
from app.common.issue_changes import normalize, sync_cursor
from app.common.issue_keys import current_all
from app.common.issue_parents import parents_of
from app.common.issue_privacy import issue_reader
from app.common.issue_rules import require_team_reader
from app.common.planning_rules import counts_unestimated, visible_project_teams
from app.common.project_cadence import workspace_interval
from app.common.team_time import team_today

SYNC_PAGE_SIZE = 500
"""The most rows one bootstrap page reads, which keeps a page of bodiless rows well under a megabyte."""

ACTIVE_CATEGORIES = frozenset({"backlog", "unstarted", "started"})
"""The status categories the active phase reads, beside the team's triage partition."""

CLOSED_CATEGORIES = frozenset({"completed", "cancelled"})
"""The status categories the closed phase reads."""

TRIAGE_PARTITION = "triage"
"""The partition name a cursor records for the team's triage partition, which no status id can take."""

_CYCLE_PAGE = 100
"""How many cycles one read of a team's cycles asks for while walking them all."""


@dataclass(frozen=True)
class _Partition:
    """One board partition a phase reads: its name in a cursor and its index hash key."""

    name: str
    key: str


@dataclass(frozen=True)
class _Resume:
    """Where a page starts: the partition, the start key inside it, and when the first page was read."""

    index: int
    start_key: Optional[dict[str, str]]
    started: datetime


def _page_scope(workspace_id: str, team_id: str, phase: SyncPhase) -> str:
    """The scope a page cursor is bound to, so it cannot be replayed on another workspace, team or phase."""
    return f"sync:{workspace_id}:{team_id}:{phase}"


def _partitions(repositories: Repositories, workspace_id: str, team_id: str, phase: SyncPhase) -> list[_Partition]:
    """The board partitions one phase of a team reads, in a stable order.

    Args:
        repositories: The request's repository bundle.
        workspace_id: The caller's workspace.
        team_id: A team the caller may read.
        phase: `active` for open work and triage, `closed` for finished work.

    Returns:
        The triage partition first for the active phase, then each matching status column in board order.
    """
    wanted = ACTIVE_CATEGORIES if phase == "active" else CLOSED_CATEGORIES
    statuses = team_workflow.ordered_statuses(repositories, workspace_id, team_id, include_hidden=True)
    columns = [
        _Partition(name=row.status_id, key=ws_team_status(workspace_id, team_id, row.status_id))
        for row in statuses
        if row.category in wanted
    ]
    if phase == "active":
        return [_Partition(name=TRIAGE_PARTITION, key=triage_ws_team_status(workspace_id, team_id)), *columns]
    return columns


def _resume(cursor: Optional[str], scope: str, workspace_id: str, partitions: list[_Partition]) -> _Resume:
    """Where a page starts, a cursor that will not serve starting the phase over.

    Args:
        cursor: The previous page's `next_cursor`, or `None` for the first page.
        scope: The scope the cursor must have been minted under.
        workspace_id: The caller's workspace, which the start key's table key needs.
        partitions: The partitions the phase reads now.

    Returns:
        The partition index, the start key inside it, and the first page's read time.
    """
    fresh = _Resume(index=0, start_key=None, started=utc_now())
    payload = resume_key(cursor, scope)
    if not payload:
        return fresh
    names = [partition.name for partition in partitions]
    name = payload.get("p")
    updated_at = payload.get("u")
    issue_id = payload.get("i")
    started = payload.get("t")
    if not isinstance(name, str) or name not in names or not isinstance(started, str):
        return fresh
    try:
        moment = normalize(datetime.fromisoformat(started))
    except ValueError:
        return fresh
    index = names.index(name)
    if not isinstance(updated_at, str) or not isinstance(issue_id, str):
        return _Resume(index=index, start_key=None, started=moment)
    start_key = {
        "workspace_id": workspace_id,
        "issue_id": issue_id,
        "ws_team_status": partitions[index].key,
        "updated_at": updated_at,
    }
    return _Resume(index=index, start_key=start_key, started=moment)


def _next_cursor(partition: _Partition, last_key: Mapping[str, Any], started: datetime, scope: str) -> Optional[str]:
    """The cursor that resumes one partition after the last key a read stopped at."""
    return encode_start_key(
        {
            "p": partition.name,
            "u": str(last_key.get("updated_at", "")),
            "i": str(last_key.get("issue_id", "")),
            "t": started.isoformat(),
        },
        scope=scope,
    )


def _partition_start_cursor(partition: _Partition, started: datetime, scope: str) -> Optional[str]:
    """The cursor that starts a partition from its beginning."""
    return encode_start_key({"p": partition.name, "t": started.isoformat()}, scope=scope)


def sync_issue_page(
    repositories: Repositories,
    context: AuthzContext,
    team_id: str,
    phase: SyncPhase,
    cursor: Optional[str] = None,
) -> SyncIssuePageRead:
    """One page of one team's issues for a local store's bootstrap.

    Args:
        repositories: The request's repository bundle.
        context: The caller, whose workspace and team access bound the read.
        team_id: The team to read, which the caller must be able to read.
        phase: `active` for triage and open columns, `closed` for completed and cancelled columns.
        cursor: The previous page's `next_cursor`, or `None` for the first page.

    Returns:
        The readable rows of the page, the cursor for the next one, and on the last page the team's
        change feed cursor.

    Raises:
        HTTPException: 404 when the caller cannot read the team, exactly as for a team that does not exist.
    """
    workspace_id = context.workspace_id
    require_team_reader(repositories, context, team_id)
    scope = _page_scope(workspace_id, team_id, phase)
    partitions = _partitions(repositories, workspace_id, team_id, phase)
    position = _resume(cursor, scope, workspace_id, partitions)

    rows: list[Issue] = []
    next_cursor: Optional[str] = None
    index = position.index
    start_key = position.start_key
    while index < len(partitions):
        remaining = SYNC_PAGE_SIZE - len(rows)
        if remaining <= 0:
            next_cursor = _partition_start_cursor(partitions[index], position.started, scope)
            break
        partition = partitions[index]
        page = repositories.issues.list_status_partition(partition.key, limit=remaining, start_key=start_key)
        rows.extend(as_issue(item) for item in page.items)
        if page.last_evaluated_key is not None:
            next_cursor = _next_cursor(partition, page.last_evaluated_key, position.started, scope)
            break
        index += 1
        start_key = None

    readable = issue_reader(repositories, context)
    kept = [
        row
        for row in current_all(repositories.teams, rows)
        if row.workspace_id == workspace_id and row.team_id == team_id and readable(row)
    ]
    parents = parents_of(repositories.issues, repositories.teams, workspace_id, kept, readable)
    return SyncIssuePageRead(
        issues=[SyncIssueRead.from_issue(row, parents.get(row.parent_id) if row.parent_id else None) for row in kept],
        next_cursor=next_cursor,
        team_cursor=None if next_cursor is not None else sync_cursor(position.started),
    )


def _cycles(repositories: Repositories, workspace_id: str, team_id: str) -> list[CycleRead]:
    """Every cycle of one team, oldest start first."""
    counted = counts_unestimated(repositories, workspace_id, team_id)
    today = team_today(repositories, workspace_id, team_id).isoformat()
    bodies: list[CycleRead] = []
    start_key: Mapping[str, Any] | None = None
    while True:
        rows, start_key = repositories.planning.list_cycles(
            workspace_id, team_id, limit=_CYCLE_PAGE, start_key=start_key
        )
        bodies.extend(CycleRead.from_row(row, today, count_unestimated=counted) for row in rows)
        if not start_key:
            return bodies


def sync_reference(repositories: Repositories, context: AuthzContext) -> SyncReferenceRead:
    """The reference data a local store keeps beside its issues, narrowed to what the caller may read.

    Teams are those the caller may read the content of. Statuses, labels and cycles
    are read only for those teams; a project is kept when it is on at least one of
    them and lists only those, archived projects included; milestones are those of
    the kept projects. Members are the workspace's active and suspended members as
    the members route answers them.

    Args:
        repositories: The request's repository bundle.
        context: The caller, whose workspace and team access bound the read.

    Returns:
        The reference body, stamped with the weak tag of its contents.
    """
    workspace_id = context.workspace_id
    teams = [team for team in repositories.teams.list_for_workspace(workspace_id) if context.can_see_team(team.team_id)]
    visible = [team.team_id for team in teams]
    visible_set = set(visible)
    memberships = repositories.memberships.list_all_team_memberships(workspace_id)
    counts: dict[str, int] = {}
    joined: set[str] = set()
    roles: dict[str, str] = {}
    implied = context.implied_team_role
    if implied is not None:
        roles = dict.fromkeys(visible, implied)
    for membership in memberships:
        if membership.team_id is None or membership.team_id not in visible_set:
            continue
        counts[membership.team_id] = counts.get(membership.team_id, 0) + 1
        if membership.user_id == context.user_id:
            joined.add(membership.team_id)
            roles[membership.team_id] = membership.role

    default_days = workspace_interval(repositories.workspaces, workspace_id)
    projects: list[ProjectRead] = []
    for row in repositories.planning.list_projects(workspace_id):
        on = visible_project_teams(row, visible_set)
        if on:
            projects.append(ProjectRead.from_row(row, on, default_interval_days=default_days))
    by_project = (
        repositories.planning.list_milestones_of_projects(workspace_id, [project.project_id for project in projects])
        if projects
        else {}
    )

    body = SyncReferenceRead(
        teams=[
            TeamRead.from_row(
                team,
                roles.get(team.team_id),
                member_count=counts.get(team.team_id, 0),
                is_member=team.team_id in joined,
                private=context.is_private_team(team.team_id),
            )
            for team in teams
        ],
        team_statuses={
            team_id: [
                StatusRead.from_row(row)
                for row in team_workflow.ordered_statuses(repositories, workspace_id, team_id, include_hidden=True)
            ]
            for team_id in visible
        },
        workspace_labels=[
            LabelRead.from_row(row) for row in team_workflow.ordered_workspace_labels(repositories, workspace_id)
        ],
        team_labels={
            team_id: [
                LabelRead.from_row(row)
                for row in team_labels.ordered_labels(repositories, workspace_id, team_id, include_hidden=True)
            ]
            for team_id in visible
        },
        projects=projects,
        milestones=[
            MilestoneRead.from_row(milestone)
            for project in projects
            for milestone in by_project.get(project.project_id, [])
        ],
        cycles=[cycle for team_id in visible for cycle in _cycles(repositories, workspace_id, team_id)],
        members=workspace_members.list_members(repositories, context).members,
    )
    return body.model_copy(update={"etag": reference_etag(body)})


def reference_etag(body: SyncReferenceRead) -> str:
    """The weak tag of a reference body's contents, its own `etag` field left out.

    Args:
        body: The reference body.

    Returns:
        A weak entity tag that changes exactly when anything the caller may read in the body changes.
    """
    return weak_etag(body.model_dump(mode="json", exclude={"etag"}))

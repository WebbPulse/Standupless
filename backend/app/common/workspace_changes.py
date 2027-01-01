"""The workspace change feed a local store pulls: what changed in each team since its cursor.

The client holds one change feed cursor per team, the `team_cursor` a bootstrap
handed out or the `cursor` of its last pull. A pull answers each team it may
still read with the rows written since, the ids to drop and the next cursor, and
says which teams appeared or disappeared from the caller's view. Visibility is
evaluated for the caller on every pull, so a team taken away is purged and a row
that became unreadable is dropped, exactly as the HTTP API would refuse them.

Each team is one key-bounded query on the change feed index, and deletions and
team moves come from the workspace's tombstone partition in one query, so a pull
that finds nothing costs an empty query per team. A cursor older than the
tombstone retention, a team with more changes than a pull carries, or more
tombstones than one read takes answers `resync_required` for the teams affected,
since a partial answer there would be silently wrong.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from app.common.api.dependencies.authz import AuthzContext
from app.common.api.dependencies.repositories import Repositories
from app.common.api.schemas.sync import SyncChangesRead, SyncChangesRequest, SyncIssueRead, SyncTeamChangesRead
from app.common.db.dynamo.activity import TOMBSTONE_RETENTION, Activity
from app.common.db.dynamo.base import utc_now
from app.common.db.dynamo.issues import Issue
from app.common.issue_changes import DELTA_TEAM_CAP, SYNC_OVERLAP, normalize
from app.common.issue_keys import current_all
from app.common.issue_parents import parents_of
from app.common.issue_privacy import issue_reader
from app.common.workspace_sync import sync_reference

TOMBSTONE_READ_CAP = 2000
"""The most tombstones one pull reads before telling every team it pulls to resync."""


@dataclass
class _TeamRead:
    """One team's raw read: its cursor, its changed rows with their stamps, and whether it must resync."""

    team_id: str
    since: datetime
    rows: list[tuple[Issue, datetime]]
    resync: bool = False


def _expired(since: datetime, now: datetime) -> bool:
    """Whether a cursor is older than the tombstones that would answer its deletions."""
    return since < now - TOMBSTONE_RETENTION + SYNC_OVERLAP


def _read_team(
    repositories: Repositories, workspace_id: str, team_id: str, since: datetime, now: datetime
) -> _TeamRead:
    """One team's changed rows since its cursor, or a resync when the cursor or the change is too large."""
    if _expired(since, now):
        return _TeamRead(team_id, since, [], resync=True)
    rows = repositories.issues.iter_changed_since(workspace_id, team_id, since, max_items=DELTA_TEAM_CAP + 1)
    if len(rows) > DELTA_TEAM_CAP:
        return _TeamRead(team_id, since, [], resync=True)
    return _TeamRead(team_id, since, rows)


def _tombstones(repositories: Repositories, workspace_id: str, reads: list[_TeamRead]) -> Optional[list[Activity]]:
    """The tombstones every pulled team needs, or `None` when there are more than one read takes."""
    pending = [read for read in reads if not read.resync]
    if not pending:
        return []
    oldest = min(read.since for read in pending)
    rows = repositories.activity.tombstones_since(workspace_id, oldest, max_items=TOMBSTONE_READ_CAP + 1)
    if len(rows) > TOMBSTONE_READ_CAP:
        return None
    return rows


def _cursor(since: datetime, stamps: list[datetime]) -> datetime:
    """The next cursor: unchanged when nothing moved, otherwise the newest change less the overlap."""
    newest = max([since, *stamps])
    return since if newest == since else max(since, newest - SYNC_OVERLAP)


def _team_changes(
    repositories: Repositories,
    context: AuthzContext,
    read: _TeamRead,
    tombstones: list[Activity],
) -> SyncTeamChangesRead:
    """One team's answer: the readable live rows, the ids to drop, and the next cursor."""
    if read.resync:
        return SyncTeamChangesRead(team_id=read.team_id, cursor=read.since, resync_required=True)
    workspace_id = context.workspace_id
    dropped = [row for row in tombstones if row.team_id == read.team_id and normalize(row.created_at) >= read.since]
    stamps = [normalize(stamp) for _, stamp in read.rows] + [normalize(row.created_at) for row in dropped]

    latest: dict[str, Issue] = {}
    for issue in current_all(repositories.teams, [issue for issue, _ in read.rows]):
        latest[issue.issue_id] = issue

    readable = issue_reader(repositories, context)
    kept: list[Issue] = []
    removed: set[str] = set()
    for issue in latest.values():
        if (
            issue.workspace_id == workspace_id
            and issue.team_id == read.team_id
            and issue.archived_at is None
            and issue.deleted_at is None
            and readable(issue)
        ):
            kept.append(issue)
        else:
            removed.add(issue.issue_id)
    removed.update(row.issue_id for row in dropped if row.issue_id not in latest)

    parents = parents_of(repositories.issues, repositories.teams, workspace_id, kept, readable)
    return SyncTeamChangesRead(
        team_id=read.team_id,
        issues=[SyncIssueRead.from_issue(row, parents.get(row.parent_id) if row.parent_id else None) for row in kept],
        removed_ids=sorted(removed),
        cursor=_cursor(read.since, stamps),
    )


def sync_changes(repositories: Repositories, context: AuthzContext, request: SyncChangesRequest) -> SyncChangesRead:
    """What changed in each of the caller's teams since the cursors they sent.

    Args:
        repositories: The request's repository bundle.
        context: The caller, whose workspace and team access bound the read.
        request: The cursor per team the client holds and the reference tag it holds.

    Returns:
        The changes of every sent team the caller may still read, the readable teams it sent no
        cursor for, the sent teams it may no longer read, and the reference body when its tag moved.
    """
    workspace_id = context.workspace_id
    visible = [
        team.team_id
        for team in repositories.teams.list_for_workspace(workspace_id)
        if context.can_see_team(team.team_id)
    ]
    visible_set = set(visible)
    sent = {team_id: normalize(cursor) for team_id, cursor in request.cursors.items()}

    now = utc_now()
    reads = [
        _read_team(repositories, workspace_id, team_id, sent[team_id], now) for team_id in visible if team_id in sent
    ]
    tombstones = _tombstones(repositories, workspace_id, reads)
    if tombstones is None:
        reads = [_TeamRead(read.team_id, read.since, [], resync=True) for read in reads]
        tombstones = []

    reference = None
    if request.reference_etag is not None:
        current = sync_reference(repositories, context)
        reference = None if current.etag == request.reference_etag else current

    return SyncChangesRead(
        teams=[_team_changes(repositories, context, read, tombstones) for read in reads],
        teams_added=[team_id for team_id in visible if team_id not in sent],
        teams_removed=sorted(team_id for team_id in sent if team_id not in visible_set),
        reference=reference,
    )

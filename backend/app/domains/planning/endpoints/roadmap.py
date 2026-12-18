"""The roadmap route: every cycle and project across readable teams.

One timeline over both entities: a cycle is drawn at its end date and a project at
its target. Undated projects sort after every dated entry, so nothing an engineer
has not committed to a date jumps the queue, and entries on one date are ordered by
id.

A page is a k-way merge with a keyed cursor. The cursor is the last answered
entry's `(date, id)` position, and every source resumes past it with a key
condition: one bounded query per readable team on `ws_team-target_date-index` for
cycles, and one bounded read of `workspace_id-project_order-index` for projects,
which already orders projects by target date then id. Each source stops after one
more entry than the page holds, so the rows read grow with the page and the team
count, never with the cycles or projects a workspace has accumulated.
"""

from __future__ import annotations

from typing import Annotated, Optional

from fastapi import APIRouter, Depends, Path, Query
from webbpulse.dynamodb import encode_start_key
from webbpulse.http import CursorPage

from app.common.api.dependencies.authz import AuthzContext, Capability, require
from app.common.api.dependencies.repositories import Repositories, get_repositories
from app.common.api.pagination import digest_scope, resume_key
from app.common.api.schemas.planning import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    RoadmapEntryRead,
    RoadmapKindField,
    RoadmapListRead,
)
from app.common.db.dynamo.planning import Project
from app.common.planning_rules import require_team_reader, visible_project_teams, visible_team_ids
from app.common.team_time import teams_today

router = APIRouter()

UNDATED_SORT_KEY = "￿"
"""What an undated entry sorts under, which is after every real date.

A date is `YYYY-MM-DD`, so any string above `9` sorts after all of them; spelled as
a constant rather than inline so the ordering rule has one home.
"""

Position = tuple[str, str]
"""Where one entry sits in the roadmap's order: its date, or `UNDATED_SORT_KEY`, then its id."""


def _entry_sort_key(entry: RoadmapEntryRead) -> Position:
    """The order the roadmap draws entries in: by date, undated last, then by id.

    Args:
        entry: One roadmap entry.

    Returns:
        The entry's position in the roadmap.
    """
    return (entry.target_date or UNDATED_SORT_KEY, entry.id)


def _project_order_after(position: Position) -> str:
    """The `project_order` value a position sits at, for resuming the project index past it.

    Args:
        position: The last answered entry's position.

    Returns:
        A `project_order` value that every project after the position sorts above.
    """
    date, entry_id = position
    if date == UNDATED_SORT_KEY:
        return f"1#{entry_id}"
    return f"0#{date}#{entry_id}"


def _decode_position(cursor: Optional[str], scope: str) -> Position | None:
    """A roadmap cursor back as a position, or `None` for the first page when it will not serve.

    Args:
        cursor: The cursor the caller sent, if any.
        scope: The scope the cursor must have been minted under.

    Returns:
        The position to resume past, or `None` to start from the beginning.
    """
    payload = resume_key(cursor, scope)
    if not payload:
        return None
    date = payload.get("date")
    entry_id = payload.get("id")
    if not isinstance(date, str) or not isinstance(entry_id, str) or not date or not entry_id:
        return None
    return (date, entry_id)


def _encode_position(position: Position, scope: str) -> str | None:
    """A position as an opaque cursor bound to its query.

    Args:
        position: The last answered entry's position.
        scope: The scope the cursor is minted under.

    Returns:
        The cursor, or `None` when the codec has nothing to encode.
    """
    return encode_start_key({"date": position[0], "id": position[1]}, scope=scope)


@router.get("/{workspace_id}/roadmap", response_model=RoadmapListRead)
def read_roadmap(
    context: Annotated[AuthzContext, Depends(require(Capability.WORKSPACE_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
    workspace_id: Annotated[str, Path()],
    team_id: Annotated[Optional[str], Query()] = None,
    kind: Annotated[Optional[RoadmapKindField], Query()] = None,
    cursor: Annotated[Optional[str], Query()] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
) -> CursorPage[RoadmapEntryRead]:
    """One page of the workspace's roadmap, by date ascending, undated last.

    Every source reads past the cursor's position and stops after `limit + 1`
    entries, so the merge holds enough to fill the page and to know whether another
    follows. A team the caller is outside is never queried, and a project on no team
    the caller can see is dropped as it is read, so neither can influence a page
    boundary.

    Args:
        context: The caller's authorization.
        repositories: The bound repositories.
        workspace_id: The workspace, already checked by `context`.
        team_id: One team to narrow the roadmap to.
        kind: Only cycles or only projects.
        cursor: The cursor the previous page answered.
        limit: The most entries to answer.

    Returns:
        One page of entries and the cursor of the next, if any.
    """
    if team_id is not None:
        require_team_reader(repositories, context, team_id)
        teams = [team_id]
    else:
        teams = visible_team_ids(repositories, context)

    if not teams:
        return RoadmapListRead(items=[], next_cursor=None)

    scope = digest_scope(f"roadmap-keyed:{context.workspace_id}:{','.join(teams)}:{kind or 'all'}")
    after = _decode_position(cursor, scope)
    wanted = limit + 1

    entries: list[RoadmapEntryRead] = []
    if kind != "project" and (after is None or after[0] != UNDATED_SORT_KEY):
        days = teams_today(repositories, context.workspace_id, teams)
        for candidate in teams:
            day = days[candidate].isoformat()
            for cycle in repositories.planning.page_roadmap_cycles(
                context.workspace_id, candidate, after=after, limit=wanted
            ):
                entries.append(RoadmapEntryRead.from_cycle(cycle, day))
    if kind != "cycle":
        visible = set(visible_team_ids(repositories, context)) if team_id is not None else set(teams)

        def keep(project: Project) -> bool:
            """Whether the caller sees the project on this roadmap."""
            shown = visible_project_teams(project, visible)
            return bool(shown) and (team_id is None or team_id in shown)

        for project in repositories.planning.page_roadmap_projects(
            context.workspace_id,
            after=_project_order_after(after) if after is not None else None,
            limit=wanted,
            keep=keep,
        ):
            entries.append(RoadmapEntryRead.from_project(project, visible_project_teams(project, visible)))

    ordered = sorted(entries, key=_entry_sort_key)
    if after is not None:
        ordered = [entry for entry in ordered if _entry_sort_key(entry) > after]
    window = ordered[:limit]
    next_cursor = _encode_position(_entry_sort_key(window[-1]), scope) if len(ordered) > limit else None
    return RoadmapListRead(items=window, next_cursor=next_cursor)

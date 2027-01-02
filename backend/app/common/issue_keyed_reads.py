"""Issue reads that start from one person's own index rather than every team.

"Subscribed by me", "created by" one person and "assigned to" one person each have
an index keyed on that person and the workspace, which is what the My issues tabs
ask for. A list naming its issues by id, as the Activity tab and key lists do, is
read by those ids directly. Reading it touches only that person's issues, where the general list has
to fan out across every visible team, and the workspace being the index range key
keeps another tenant's rows out of the read itself.

A list scoped to named projects, as the project page asks for, reads each project's
issues whole with one key read a project, and keeps those of the teams the caller
may list, so its cost does not grow with the number of teams in the workspace.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import partial
from typing import Optional

from webbpulse.dynamodb import gather_reads

from app.common.api.dependencies.authz import AuthzContext
from app.common.api.dependencies.repositories import Repositories
from app.common.db.dynamo.issues import Issue
from app.common.issue_filters import IssueFilter
from app.common.issue_keys import current_all

KEYED_READ_CAP = 1000
"""How many issues one keyed read of a person's own index gathers at most.

A person's assigned, created or subscribed set is read whole and then filtered and
sorted, so the cap bounds the one read that has no natural page boundary.
"""

KEYED_COUNT_CAP = 10_000
"""How many issues a breakdown gathers from one person's own index at most.

A list shows its rows a page at a time, while a breakdown counts all of them, so
it reads further than `KEYED_READ_CAP`. The rows are fetched `KEYED_FETCH_SIZE` at
a time and concurrently, which is what keeps a full read inside one request.
"""

KEYED_FETCH_SIZE = 100
"""How many issues one concurrent fetch of a keyed read names, the most one `BatchGetItem` takes."""

PROJECT_READ_CAP = 10_000
"""How many issues one project scoped read gathers at most across its teams.

It matches the most the fill walk reads for one page, `LIST_FILL_BUDGET.rows`, so
a project the walk could list whole is still listed whole.
"""

PROJECT_READ_MAX_PROJECTS = 10
"""The most projects a list may name and still be read through the project index.

Each named project is read whole, so a wider filter walks the teams instead.
"""


def single(values: "frozenset[Optional[str]]") -> Optional[str]:
    """The one concrete value of a filter, or `None` when it holds none or several."""
    if len(values) != 1:
        return None
    (value,) = tuple(values)
    return value


@dataclass(frozen=True)
class KeyedRead:
    """What one keyed read answered.

    Attributes:
        rows: The candidate issues in teams the caller may read, with their current keys.
        capped: Whether the index held more entries than the read's cap, so `rows` may be partial.
    """

    rows: list[Issue]
    capped: bool


def keyed_rows(
    repositories: Repositories, context: AuthzContext, wanted: IssueFilter, subscribed: bool, teams: list[str]
) -> Optional[list[Issue]]:
    """The candidate rows of a list when a person index can answer it, else `None`.

    Reads at most `KEYED_READ_CAP` index entries, under the rules of `keyed_read`.
    """
    read = keyed_read(repositories, context, wanted, subscribed, teams, max_items=KEYED_READ_CAP)
    return None if read is None else read.rows


def keyed_read(
    repositories: Repositories,
    context: AuthzContext,
    wanted: IssueFilter,
    subscribed: bool,
    teams: list[str],
    *,
    max_items: int,
) -> Optional[KeyedRead]:
    """The candidate rows when a person index can answer the read, else `None`.

    The narrowest index wins; the remaining filters still run afterwards, so a
    request carrying two of them gets the intersection. A filter matching `any`
    of its conditions cannot narrow by one person, so it fans out instead. Named
    issue ids are read by id, so an old issue is found without a fan out. Rows in teams the caller
    may not read are dropped here, before anything is sorted or counted.

    One entry past `max_items` is asked for, so a read that stopped short is told
    apart from one that ended exactly on the cap.

    Args:
        repositories: The request's repository bundle.
        context: The caller's workspace and identity.
        wanted: The filter to narrow by.
        subscribed: Whether only the caller's own subscriptions are wanted.
        teams: The teams the caller may read.
        max_items: The most index entries whose issues are read.

    Returns:
        The rows and whether the cap cut them, or `None` when no person index
        can answer this filter.
    """
    workspace_id = context.workspace_id
    window = max_items + 1
    ids: list[str]
    if subscribed:
        ids = repositories.subscriptions.issue_ids_for_user(workspace_id, context.user_id, max_items=window)
    elif wanted.match != "all":
        return None
    elif wanted.issue_ids:
        ids = sorted(str(value) for value in wanted.issue_ids if value)
    elif (creator := single(wanted.creator_ids)) is not None:
        ids = repositories.issues.issue_ids_created_by(workspace_id, creator, max_items=window)
    elif (assignee := single(wanted.assignee_ids)) is not None:
        assigned = repositories.issues.iter_for_assignee(workspace_id, assignee, max_items=window)
        return _readable_read(repositories, assigned[:max_items], teams, capped=len(assigned) > max_items)
    else:
        return None
    rows = _fetch(repositories, workspace_id, ids[:max_items])
    return _readable_read(repositories, rows, teams, capped=len(ids) > max_items)


def _fetch(repositories: Repositories, workspace_id: str, ids: list[str]) -> list[Issue]:
    """The live issues the ids name, in id order, fetched `KEYED_FETCH_SIZE` at a time and concurrently."""
    reads = [
        partial(repositories.issues.get_many, workspace_id, ids[start : start + KEYED_FETCH_SIZE])
        for start in range(0, len(ids), KEYED_FETCH_SIZE)
    ]
    return [issue for found in gather_reads(reads) for issue in found.values()]


def _readable_read(repositories: Repositories, rows: list[Issue], teams: list[str], *, capped: bool) -> KeyedRead:
    """A keyed read holding only the rows of the named teams, with their current keys."""
    allowed = set(teams)
    kept = current_all(repositories.teams, (issue for issue in rows if issue.team_id in allowed))
    return KeyedRead(rows=kept, capped=capped)


def project_rows(
    repositories: Repositories, workspace_id: str, wanted: IssueFilter, teams: list[str]
) -> Optional[list[Issue]]:
    """Every issue of the named teams in the filter's projects, or `None` when the filter names none.

    Only a filter whose every condition must hold and whose project values are all
    concrete projects qualifies: `none` lists issues outside every project, which
    the sparse index does not hold, and a filter matching `any` condition reaches
    past the projects. Each project is one key read, run concurrently, so the cost
    follows the projects' issues alone. An issue whose team has since left the
    project is still listed, and one in a team the caller may not list is dropped
    before anything is capped. The remaining filters still run on the rows afterwards.

    Args:
        repositories: The request's repository bundle.
        workspace_id: The workspace read.
        wanted: The resolved filter.
        teams: The teams the caller may list, in list order.

    Returns:
        The candidate rows with their current keys, or `None` when the project
        index cannot answer this filter.
    """
    projects = sorted(value for value in wanted.project_ids if value is not None)
    if (
        wanted.match != "all"
        or not projects
        or len(projects) != len(wanted.project_ids)
        or len(projects) > PROJECT_READ_MAX_PROJECTS
    ):
        return None
    reads = [
        partial(
            repositories.issues.iter_for_project_in_teams, workspace_id, project_id, teams, max_items=PROJECT_READ_CAP
        )
        for project_id in projects
    ]
    rows = [issue for found in gather_reads(reads) for issue in found][:PROJECT_READ_CAP]
    return current_all(repositories.teams, rows)

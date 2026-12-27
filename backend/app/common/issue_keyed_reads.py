"""Issue reads that start from one person's own index rather than every team.

"Subscribed by me", "created by" one person and "assigned to" one person each have
an index keyed on that person and the workspace, which is what the My issues tabs
ask for. A list naming its issues by id, as the Activity tab and key lists do, is
read by those ids directly. Reading it touches only that person's issues, where the general list has
to fan out across every visible team, and the workspace being the index range key
keeps another tenant's rows out of the read itself.

A list scoped to named projects, as the project page asks for, reads each team's
partition of the sparse project index for those projects, so it touches only the
projects' own issues rather than merging every team's whole updated order.
"""

from __future__ import annotations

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

PROJECT_READ_CAP = 10_000
"""How many issues one project scoped read gathers at most across its teams.

It matches the most the fill walk reads for one page, `LIST_FILL_BUDGET.rows`, so
a project the walk could list whole is still listed whole.
"""

PROJECT_READ_MAX_PROJECTS = 10
"""The most projects a list may name and still be read through the project index.

Each named project costs one query a team, so a wider filter fans out as before.
"""


def single(values: "frozenset[Optional[str]]") -> Optional[str]:
    """The one concrete value of a filter, or `None` when it holds none or several."""
    if len(values) != 1:
        return None
    (value,) = tuple(values)
    return value


def keyed_rows(
    repositories: Repositories, context: AuthzContext, wanted: IssueFilter, subscribed: bool, teams: list[str]
) -> Optional[list[Issue]]:
    """The candidate rows when a person index can answer the read, else `None`.

    The narrowest index wins; the remaining filters still run afterwards, so a
    request carrying two of them gets the intersection. A filter matching `any`
    of its conditions cannot narrow by one person, so it fans out instead. Named
    issue ids are read by id, so an old issue is found without a fan out. Rows in teams the caller
    may not read are dropped here, before anything is sorted or counted.
    """
    workspace_id = context.workspace_id
    allowed = set(teams)
    if subscribed:
        ids = repositories.subscriptions.issue_ids_for_user(workspace_id, context.user_id, max_items=KEYED_READ_CAP)
        rows = list(repositories.issues.get_many(workspace_id, ids).values())
    elif wanted.match != "all":
        return None
    elif wanted.issue_ids:
        ids = sorted(str(value) for value in wanted.issue_ids if value)[:KEYED_READ_CAP]
        rows = list(repositories.issues.get_many(workspace_id, ids).values())
    elif (creator := single(wanted.creator_ids)) is not None:
        ids = repositories.issues.issue_ids_created_by(workspace_id, creator, max_items=KEYED_READ_CAP)
        rows = list(repositories.issues.get_many(workspace_id, ids).values())
    elif (assignee := single(wanted.assignee_ids)) is not None:
        rows = repositories.issues.iter_for_assignee(workspace_id, assignee, max_items=KEYED_READ_CAP)
    else:
        return None
    return current_all(repositories.teams, (issue for issue in rows if issue.team_id in allowed))


def project_rows(
    repositories: Repositories, workspace_id: str, wanted: IssueFilter, teams: list[str]
) -> Optional[list[Issue]]:
    """Every issue of the named teams in the filter's projects, or `None` when the filter names none.

    Only a filter whose every condition must hold and whose project values are all
    concrete projects qualifies: `none` lists issues outside every project, which
    the sparse index does not hold, and a filter matching `any` condition reaches
    past the projects. Each team and project is one key read of the project index,
    run concurrently, so the cost follows the projects' issues and the team count
    rather than every team's whole history. The remaining filters still run on
    the rows afterwards.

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
        partial(repositories.issues.iter_for_project, workspace_id, team_id, project_id, max_items=PROJECT_READ_CAP)
        for team_id in teams
        for project_id in projects
    ]
    rows = [issue for found in gather_reads(reads) for issue in found][:PROJECT_READ_CAP]
    return current_all(repositories.teams, rows)

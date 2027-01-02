"""Paging one person's issues by status group across teams, for My issues grouped by status.

The client merges like named statuses of one category into one group, whichever
team each belongs to, and draws the groups triage first, then by category, then by
the lowest position any merged status holds, then by name. The order here is that
order, `groupShells` in `frontend/src/lib/issueView.ts`, so paging the list in it
only ever adds rows in or below the group being read.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Optional

from app.common.api.dependencies.authz import AuthzContext
from app.common.api.dependencies.repositories import Repositories
from app.common.db.dynamo.issues import Issue
from app.common.db.dynamo.team_config import STATUS_CATEGORIES, Status
from app.common.issue_person_pages import PersonListQuery, cut_page, read_person_rows
from app.common.issue_rules import TeamCategories
from app.common.issue_writes import TRIAGE_RANK
from app.common.sub_teams import listed_teams

GroupRank = tuple[int, int, str]
"""Where a status group is drawn: its category's place, its lowest position, then its name."""

TRIAGE_GROUP_RANK: GroupRank = (*TRIAGE_RANK, "")
"""Where the triage group is drawn: ahead of every status."""

UNKNOWN_GROUP_RANK: GroupRank = (len(STATUS_CATEGORIES), 0, "")
"""Where an issue whose team holds no such status is drawn: last."""


@dataclass(frozen=True)
class StatusGroupPage:
    """One page of a person's list in status group order.

    Attributes:
        rows: The page's issues, in group order and in the list's sort within each group.
        next_cursor: Where the next page starts, or `None` on the last page.
        total: How many issues the whole list holds.
        total_is_lower_bound: Whether the person index held more issues than one read gathers.
        status_totals: The exact count per status id, or `None` when the total is a floor.
    """

    rows: list[Issue]
    next_cursor: Optional[str]
    total: int
    total_is_lower_bound: bool
    status_totals: Optional[dict[str, int]]


def status_group_ranks(workflows: Mapping[str, Iterable[Status]]) -> dict[tuple[str, str], GroupRank]:
    """Where the group each team's status falls in is drawn.

    Args:
        workflows: Every listed team's statuses, by team id.

    Returns:
        The rank of each `(team_id, status_id)`, the same for every status of one
        category whose names differ only in case or surrounding space.
    """
    places: dict[tuple[str, str], tuple[int, str]] = {}
    lowest: dict[tuple[int, str], int] = {}
    for team_id, statuses in workflows.items():
        for row in statuses:
            known = row.category in STATUS_CATEGORIES
            group = (
                STATUS_CATEGORIES.index(row.category) if known else len(STATUS_CATEGORIES),
                row.name.strip().lower(),
            )
            places[(team_id, row.status_id)] = group
            lowest[group] = min(row.position, lowest.get(group, row.position))
    return {key: (group[0], lowest[group], group[1]) for key, group in places.items()}


def status_group_page(
    repositories: Repositories,
    context: AuthzContext,
    query: PersonListQuery,
    *,
    cursor: Optional[str],
    limit: int,
) -> StatusGroupPage:
    """One page of a person-keyed list in status group order, across every team it spans.

    The statuses of every team the caller lists are read together, from a fixed
    number of queries however many teams there are, because a group's place
    depends on the lowest position any team gives it.

    Args:
        repositories: The request's repositories.
        context: The caller.
        query: The list.
        cursor: The cursor of the page before, or `None` for the first page.
        limit: The most rows the page holds.

    Returns:
        The page.

    Raises:
        NeedsPersonScope: The list names no single person index.
    """
    workspace_id = context.workspace_id
    held = read_person_rows(repositories, context, query, TeamCategories(repositories, workspace_id))
    teams = listed_teams(repositories, context, None)
    spanned = list(dict.fromkeys([*teams, *(issue.team_id for issue in held.rows)]))
    workflows = repositories.team_config.list_workspace_workflows(workspace_id, spanned).teams
    ranks = status_group_ranks({team_id: workflow.statuses for team_id, workflow in workflows.items()})

    def rank_of(issue: Issue) -> GroupRank:
        """Where the group an issue falls in is drawn."""
        if issue.in_triage:
            return TRIAGE_GROUP_RANK
        return ranks.get((issue.team_id, issue.status_id), UNKNOWN_GROUP_RANK)

    rows, next_cursor = cut_page(
        held,
        rank_of,
        grouping="status",
        workspace_id=workspace_id,
        query=query,
        cursor=cursor,
        limit=limit,
    )
    return StatusGroupPage(
        rows=rows,
        next_cursor=next_cursor,
        total=len(held.rows),
        total_is_lower_bound=held.is_floor,
        status_totals=held.status_totals,
    )

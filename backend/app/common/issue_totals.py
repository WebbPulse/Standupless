"""The total an issue list's first page carries, read without walking the list.

A list whose filter is a pure scope, a team or every visible team, optionally
narrowed to some statuses and to one assignee, creator or project, is answered
from the maintained counts: one batched read of a row per team, exact, with a
count per status for the group headers. A list over a team whose counts are not
seeded yet, narrowed only by status, is counted by DynamoDB on each status
partition with `Select=COUNT`, bounded, and flagged as a floor past the bound.
Every other filter combination has no count to read, so its total is the first
page's own size, flagged as a floor while more pages follow. A list that fits on
its first page is its own exact total, and when its filter is such a scope its
per-status counts are tallied from that page, so no count is read at all. None of these reads
scans a table or walks a partition's rows.

Asked for a grouping by assignee or project, a counted list with no slice of its
own also answers each group's exact count, from one key-bounded read of each
team's count slices of that kind; the issues with no assignee or project are
the team's count beyond its slices.

Private asks are counted apart. A reader who is not an explicit member of a
team sees only the private asks they are named on, so their total drops that
team's private asks and becomes a floor.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Literal, Optional

from webbpulse.listing import ListTotal

from app.common.api.dependencies.authz import AuthzContext
from app.common.api.dependencies.repositories import Repositories
from app.common.db.dynamo.counters import IssueCounts, IssueCountScope, scope_count_key, team_count_key
from app.common.db.dynamo.issues import Issue
from app.common.issue_filters import IssueFilter, build_issue_filter
from app.common.issue_rules import TRIAGE_STATUS_ID
from app.common.sub_teams import listed_teams

COUNT_BUDGET = 1000
"""How many issues a `Select=COUNT` fallback counts across every partition before it reports a floor."""

COUNT_PARTITIONS_MAX = 50
"""The most status partitions one fallback counts; a wider read reports the page's own total instead."""

GROUP_TOTALS_TEAMS_MAX = 50
"""The most teams whose count slices one list's group totals read, one key-bounded query each."""

NO_SUBJECT = "none"
"""The group total key for issues with no assignee or no project, as the list's own `none` filter value."""

GroupTotalsBy = Literal["assignee", "project"]
"""The groupings a list's first page can count per group from the maintained count slices."""


@dataclass(frozen=True)
class IssueListTotal:
    """What an issue list's first page says about the whole list.

    Attributes:
        total: The list's total, exact or a floor.
        status_totals: The exact count per status id, when the total is exact
            and came from the maintained counts or from a first page holding the
            whole list; `None` otherwise.
        group_totals: The exact count per assignee or project id, `none` for the
            issues with neither, when a grouping was asked for and the total is
            exact; `None` otherwise.
    """

    total: ListTotal
    status_totals: Optional[dict[str, int]] = None
    group_totals: Optional[dict[str, int]] = None


@dataclass(frozen=True)
class _Scope:
    """A filter reduced to what the maintained counts can answer."""

    statuses: frozenset[str]
    triage: bool
    live: bool
    slice: Optional[tuple[IssueCountScope, str]]


def _scope_of(wanted: IssueFilter, user_id: str) -> Optional[_Scope]:
    """The count scope a filter asks for, or `None` when it filters on anything the counts do not hold.

    Args:
        wanted: The list's filter, as built from the query.
        user_id: The caller, whose default filter every other field is compared to.

    Returns:
        The statuses, triage and slice the filter keeps, or `None`.
    """
    stripped = replace(
        wanted,
        status_ids=frozenset(),
        assignee_ids=frozenset(),
        creator_ids=frozenset(),
        project_ids=frozenset(),
        include_triage=False,
        triage_only=False,
    )
    if stripped != build_issue_filter(user_id=user_id):
        return None
    slices: list[tuple[IssueCountScope, frozenset[Optional[str]]]] = [
        ("assignee", wanted.assignee_ids),
        ("creator", wanted.creator_ids),
        ("project", wanted.project_ids),
    ]
    named: list[tuple[IssueCountScope, frozenset[Optional[str]]]] = [pair for pair in slices if pair[1]]
    if len(named) > 1:
        return None
    chosen: Optional[tuple[IssueCountScope, str]] = None
    if named:
        chosen_kind, values = named[0]
        if len(values) != 1 or None in values:
            return None
        chosen = (chosen_kind, str(next(iter(values))))
    if None in wanted.status_ids:
        return None
    statuses = frozenset(str(status_id) for status_id in wanted.status_ids)
    if wanted.triage_only:
        if statuses:
            return None
        return _Scope(statuses=frozenset(), triage=True, live=False, slice=chosen)
    triage = TRIAGE_STATUS_ID in statuses if statuses else wanted.include_triage
    live_statuses = statuses - {TRIAGE_STATUS_ID}
    return _Scope(statuses=live_statuses, triage=triage, live=bool(live_statuses) or not statuses, slice=chosen)


class _Membership:
    """Whether the caller is an explicit member of a team, each team read at most once."""

    def __init__(self, repositories: Repositories, context: AuthzContext) -> None:
        """Bind the caller.

        Args:
            repositories: The request's repository bundle.
            context: The caller.
        """
        self._repositories = repositories
        self._context = context
        self._known: dict[str, bool] = {}

    def explicit(self, team_id: str) -> bool:
        """Whether the caller holds a membership of one team, which opens every private ask in it.

        Args:
            team_id: The team asked about.

        Returns:
            Whether the caller is an explicit member.
        """
        context = self._context
        if team_id not in self._known:
            if not context.user_id:
                self._known[team_id] = False
            elif context.is_guest or context.private_team_ids:
                self._known[team_id] = team_id in context.team_ids
            else:
                found = self._repositories.memberships.get_team_membership(
                    context.workspace_id, team_id, context.user_id
                )
                self._known[team_id] = found is not None
        return self._known[team_id]


def _sees_every_private_ask(scope: _Scope, context: AuthzContext) -> bool:
    """Whether every private ask in the slice names the caller, as their own assigned or created issues do."""
    if scope.slice is None or not context.user_id:
        return False
    kind, subject = scope.slice
    return kind in ("assignee", "creator") and subject == context.user_id


def _scoped_count(scope: _Scope, counts: IssueCounts) -> int:
    """How many of one count row's issues the scope keeps: its named statuses, or every live one, plus triage.

    Args:
        scope: What the filter keeps.
        counts: One count row.

    Returns:
        The row's count under the scope.
    """
    live = 0
    if scope.live:
        named = scope.statuses or frozenset(counts.statuses)
        live = sum(counts.statuses.get(status_id, 0) for status_id in named)
    return live + (counts.triage if scope.triage else 0)


def _tally_groups(loaded: Sequence[Issue], group_by: GroupTotalsBy) -> dict[str, int]:
    """Each group's count among issues a page holds in full.

    Args:
        loaded: Every issue the list holds.
        group_by: Which field the groups are.

    Returns:
        The count per assignee or project id, `none` for issues with neither.
    """
    subjects = (issue.assignee_id if group_by == "assignee" else issue.project_id for issue in loaded)
    return dict(Counter(subject or NO_SUBJECT for subject in subjects))


def _group_totals(
    repositories: Repositories,
    workspace_id: str,
    scope: _Scope,
    teams: Sequence[str],
    team_rows: Mapping[str, IssueCounts],
    group_by: GroupTotalsBy,
) -> Optional[dict[str, int]]:
    """The list's exact count per assignee or project, from each team's count slices.

    Only a list with no slice of its own is split this way, since the slices are
    kept per team and kind and never crossed. The issues with no assignee or no
    project have no slice, so they are what each team's own row holds beyond the
    slices.

    Args:
        repositories: The request's repository bundle.
        workspace_id: The caller's workspace.
        scope: What the filter keeps, with no slice.
        teams: Every team the list spans.
        team_rows: Each team's count row, by team id.
        group_by: Which field the groups are.

    Returns:
        The count per subject id with `none` for the rest, leaving out empty groups; `None` when
        the list spans too many teams or a team's slices do not fit one read.
    """
    if len(teams) > GROUP_TOTALS_TEAMS_MAX:
        return None
    totals: dict[str, int] = defaultdict(int)
    for team_id in teams:
        counts = team_rows.get(team_id)
        if counts is None:
            continue
        slices = repositories.counters.scope_issue_counts(workspace_id, team_id, group_by)
        if slices is None:
            return None
        sliced = 0
        for subject, subject_counts in slices.items():
            found = _scoped_count(scope, subject_counts)
            totals[subject] += found
            sliced += found
        totals[NO_SUBJECT] += max(0, _scoped_count(scope, counts) - sliced)
    return {subject: n for subject, n in totals.items() if n}


def _counted_total(
    scope: _Scope,
    rows: Mapping[str, IssueCounts],
    teams: Sequence[str],
    hides_private: Mapping[str, bool],
) -> Optional[IssueListTotal]:
    """The list's total from each team's count row, or `None` when a hidden private ask sits in triage.

    Args:
        scope: What the filter keeps.
        rows: Each team's count row for the scope, by team id; an absent one is zero.
        teams: Every team the list spans.
        hides_private: Whether some of each team's private asks are hidden from the caller.

    Returns:
        The total, exact unless private asks were dropped, with the per-status counts when exact.
    """
    total = 0
    lower_bound = False
    per_status: dict[str, int] = defaultdict(int)
    for team_id in teams:
        counts = rows.get(team_id)
        if counts is None:
            continue
        hidden = hides_private.get(team_id, False) and counts.private > 0
        if scope.live:
            named = scope.statuses or frozenset(counts.statuses)
            for status_id in named:
                per_status[status_id] += counts.statuses.get(status_id, 0)
            live = sum(counts.statuses.get(status_id, 0) for status_id in named)
            if hidden:
                live = max(0, live - counts.private)
                lower_bound = True
            total += live
        if scope.triage:
            if hides_private.get(team_id, False):
                return None
            per_status[TRIAGE_STATUS_ID] += counts.triage
            total += counts.triage
    status_totals = None if lower_bound else {status_id: n for status_id, n in per_status.items() if n}
    return IssueListTotal(total=ListTotal(count=total, is_lower_bound=lower_bound), status_totals=status_totals)


def _status_count_total(
    repositories: Repositories,
    workspace_id: str,
    scope: _Scope,
    teams: Sequence[str],
    membership: _Membership,
) -> Optional[ListTotal]:
    """The list's total counted by DynamoDB on each named status partition, or `None` when the read is too wide.

    Args:
        repositories: The request's repository bundle.
        workspace_id: The caller's workspace.
        scope: What the filter keeps; only a status-only team scope is counted.
        teams: Every team the list spans.
        membership: Whether the caller is an explicit member of each team.

    Returns:
        The count, flagged as a floor past `COUNT_BUDGET` or once private asks are dropped.
    """
    if scope.slice is not None or scope.triage or not scope.statuses:
        return None
    if len(teams) * len(scope.statuses) > COUNT_PARTITIONS_MAX:
        return None
    statuses = sorted(scope.statuses)
    total = 0
    lower_bound = False
    for team_id in teams:
        left = COUNT_BUDGET - total
        if left <= 0:
            return ListTotal.at_least(COUNT_BUDGET)
        found = repositories.issues.count_in_statuses(workspace_id, team_id, statuses, up_to=left)
        if found >= left:
            lower_bound = True
        if not membership.explicit(team_id):
            hidden = repositories.issues.count_in_statuses(
                workspace_id, team_id, statuses, up_to=left, private_only=True
            )
            if hidden:
                found -= hidden
                lower_bound = True
        total += max(0, found)
    return ListTotal(count=min(total, COUNT_BUDGET), is_lower_bound=lower_bound)


def issue_list_total(
    repositories: Repositories,
    context: AuthzContext,
    wanted: IssueFilter,
    *,
    team_id: Optional[str],
    include_sub_teams: bool,
    subscribed: bool,
    loaded: Sequence[Issue],
    has_more: bool,
    group_by: Optional[GroupTotalsBy] = None,
) -> IssueListTotal:
    """The total an issue list's first page carries, from the cheapest source that can answer it.

    Args:
        repositories: The request's repository bundle.
        context: The caller.
        wanted: The list's filter, as built from the query.
        team_id: The team the list is scoped to, or `None` for every visible team.
        include_sub_teams: Whether the named team's sub-teams are rolled in.
        subscribed: Whether the list keeps only the caller's subscriptions.
        loaded: The issues the first page holds.
        has_more: Whether a further page follows it.
        group_by: The grouping to count per group as well, or `None` for none.

    Returns:
        The total, and the per-status and per-group counts when they are exact.
    """
    fallback = IssueListTotal(total=ListTotal.from_loaded(len(loaded), has_more=has_more))
    scope = None if subscribed or include_sub_teams else _scope_of(wanted, context.user_id)
    if scope is None:
        return fallback
    if not has_more:
        return IssueListTotal(
            total=fallback.total,
            status_totals=dict(Counter(issue.status_id for issue in loaded)),
            group_totals=None if group_by is None else _tally_groups(loaded, group_by),
        )
    workspace_id = context.workspace_id
    teams = listed_teams(repositories, context, team_id, named=frozenset())
    if not teams:
        return fallback
    team_rows = repositories.counters.issue_counts(workspace_id, [team_count_key(team) for team in teams])
    membership = _Membership(repositories, context)
    if any(team_count_key(team) not in team_rows for team in teams):
        counted = _status_count_total(repositories, workspace_id, scope, teams, membership)
        return IssueListTotal(total=counted) if counted is not None else fallback
    if scope.slice is None:
        rows = {team: team_rows[team_count_key(team)] for team in teams}
    else:
        kind, subject = scope.slice
        keys = {scope_count_key(team, kind, subject): team for team in teams}
        found = repositories.counters.issue_counts(workspace_id, list(keys))
        rows = {team: found[key] for key, team in keys.items() if key in found}
    sees_all = _sees_every_private_ask(scope, context)
    hides_private = {
        team: not sees_all and not membership.explicit(team)
        for team, counts in rows.items()
        if counts.private > 0 or (scope.triage and counts.triage > 0)
    }
    counted_total = _counted_total(scope, rows, teams, hides_private)
    if counted_total is None:
        return fallback
    if group_by is None or counted_total.status_totals is None:
        return counted_total
    if scope.slice is None:
        team_totals = {team: team_rows[team_count_key(team)] for team in teams}
        grouped = _group_totals(repositories, workspace_id, scope, teams, team_totals, group_by)
    elif scope.slice[0] == group_by:
        grouped = {scope.slice[1]: counted_total.total.count} if counted_total.total.count else {}
    else:
        grouped = None
    return replace(counted_total, group_totals=grouped)

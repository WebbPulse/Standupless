"""Paging a list read from one person's index in an order other than its sort.

The assignee, creator and subscriber indexes gather every candidate row for each
page, because their rows are filtered and sorted in memory. Ordering those rows
by group therefore costs no extra fan out, and the first page can count every
group exactly, so a group's header never climbs and no row ever lands in a group
above the one being read. Focus sections and status groups both page this way;
see `app.common.issue_focus` and `app.common.issue_status_groups`.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Optional, Union

from webbpulse.dynamodb import encode_start_key

from app.common.api.dependencies.authz import AuthzContext
from app.common.api.dependencies.repositories import Repositories
from app.common.api.pagination import digest_scope, resume_key
from app.common.db.dynamo.issues import Issue
from app.common.issue_filters import IssueFilter
from app.common.issue_keyed_reads import KEYED_READ_CAP, single
from app.common.issue_rules import TRIAGE_STATUS_ID, TeamCategories
from app.common.issue_writes import Place, Placing, decode_place, encode_place, list_issues, list_placing, status_ranks

GroupRank = tuple[Union[int, str], ...]
"""Where an issue's group, and its place among the group's own ranks, is drawn; lower reads first."""


class NeedsPersonScope(ValueError):
    """A grouped read named no single person index to read from."""


@dataclass(frozen=True)
class PersonListQuery:
    """What a person-keyed list asks for, apart from where its page starts.

    Attributes:
        wanted: The list's filter.
        sort: The list's sort, which orders rows within a group.
        subscribed: Whether the list is the caller's own subscriptions.
        reverse: Whether the sort runs the other way round.
        completed_by_recency: Whether closed issues order newest closed first.
    """

    wanted: IssueFilter
    sort: str
    subscribed: bool
    reverse: bool = False
    completed_by_recency: bool = False


@dataclass(frozen=True)
class PersonRows:
    """Every row of a person-keyed list.

    Attributes:
        rows: The rows in the list's sort order.
        placing: Where each row sits in that order, as a place a cursor can record.
        is_floor: Whether the person index held more issues than one read gathers, so counts are floors.
    """

    rows: list[Issue]
    placing: Placing
    is_floor: bool

    @property
    def status_totals(self) -> Optional[dict[str, int]]:
        """The exact count per status id, `triage` issues under the triage status, or `None` when a floor."""
        if self.is_floor:
            return None
        return dict(Counter(TRIAGE_STATUS_ID if issue.in_triage else issue.status_id for issue in self.rows))


def person_scoped(wanted: IssueFilter, subscribed: bool) -> bool:
    """Whether a list is read from one person's index, the read grouped pages are cut from.

    Args:
        wanted: The list's filter.
        subscribed: Whether the list is the caller's own subscriptions.

    Returns:
        True for the caller's subscriptions, or a filter matching all of its
        conditions that names one assignee or one creator.
    """
    if subscribed:
        return True
    if wanted.match != "all":
        return False
    return single(wanted.creator_ids) is not None or single(wanted.assignee_ids) is not None


def read_person_rows(
    repositories: Repositories,
    context: AuthzContext,
    query: PersonListQuery,
    categories: TeamCategories,
) -> PersonRows:
    """Every row of a person-keyed list, in its sort order.

    The rows come from the general list read with the whole person index as one
    page, so visibility, every filter and the sort hold as on any other list.

    Args:
        repositories: The request's repositories.
        context: The caller.
        query: The list.
        categories: The request's lookup of each team's status categories.

    Returns:
        The rows, and whether the index held more than one read gathers.

    Raises:
        NeedsPersonScope: The list names no single person index.
    """
    if not person_scoped(query.wanted, query.subscribed):
        raise NeedsPersonScope("Grouped paging needs a list of one person's assigned, created or subscribed issues")
    rows, unread = list_issues(
        repositories,
        context,
        query.wanted,
        team_id=None,
        sort=query.sort,
        cursor=None,
        limit=KEYED_READ_CAP,
        subscribed=query.subscribed,
        reverse=query.reverse,
        completed_by_recency=query.completed_by_recency,
        team_categories=categories,
    )
    ranks = None
    if query.sort == "status_asc":
        ranks = status_ranks(repositories, context.workspace_id, sorted({issue.team_id for issue in rows}))
    placing = list_placing(
        query.sort,
        reverse=query.reverse,
        completed_by_recency=query.completed_by_recency,
        ranks=ranks,
        customers=query.wanted.customer_index,
    )
    return PersonRows(rows=rows, placing=placing, is_floor=unread is not None or len(rows) >= KEYED_READ_CAP)


def _mark_of(position: Mapping[str, object]) -> Optional[tuple[GroupRank, Place]]:
    """The place a cursor recorded, or `None` when it holds none it can use.

    Args:
        position: The decoded cursor, empty for the first page.

    Returns:
        The last answered issue's group rank and its place in the list's sort, as they were when it was answered.
    """
    raw = position.get("g")
    place = decode_place(position.get("p"))
    if not isinstance(raw, str) or place is None:
        return None
    try:
        rank = json.loads(raw)
    except ValueError:
        return None
    return (tuple(rank), place) if isinstance(rank, list) else None


def _start_of(
    ordered: Sequence[Issue],
    rank_of: Callable[[Issue], GroupRank],
    placing: Placing,
    mark: tuple[GroupRank, Place],
) -> int:
    """The index of the first issue strictly after a recorded place, or the length when none is.

    Args:
        ordered: The whole list in group order.
        rank_of: Each issue's group rank.
        placing: Where each issue sits in the list's sort.
        mark: The place a cursor recorded.

    Returns:
        Where the page starts, the beginning when the place cannot be compared with this list's.
    """
    rank, place = mark

    def follows(issue: Issue) -> bool:
        """Whether one issue is listed after the recorded place."""
        own = rank_of(issue)
        return own > rank if own != rank else placing.follows(placing.place(issue), place)

    try:
        return next((index for index, issue in enumerate(ordered) if follows(issue)), len(ordered))
    except TypeError:
        return 0


def cut_page(
    held: PersonRows,
    rank_of: Callable[[Issue], GroupRank],
    *,
    grouping: str,
    workspace_id: str,
    query: PersonListQuery,
    cursor: Optional[str],
    limit: int,
) -> tuple[list[Issue], Optional[str]]:
    """One page of a person's list in group order, and the cursor of the next.

    The cursor records where the last issue answered sat, its group rank and its
    place in the list's sort, and the next page starts strictly after that. An
    issue that changes group between pages, the last one answered included,
    therefore never makes the next page skip the issues between its old place and
    its new one. The cursor is bound to the grouping, filter, sort and mode, so
    carried to another list it starts over.

    Args:
        held: The whole list in its sort order.
        rank_of: Each issue's group rank, the list's sort breaking ties.
        grouping: The name of the grouping the list is ordered by.
        workspace_id: The workspace.
        query: The list.
        cursor: The cursor of the page before, or `None` for the first page.
        limit: The most rows the page holds.

    Returns:
        The page's rows and the next cursor, `None` on the last page.
    """
    scope = digest_scope(
        f"{grouping}:{workspace_id}:{query.sort}:{query.reverse}:{query.completed_by_recency}"
        f":{query.subscribed}:{query.wanted.fingerprint()}"
    )
    ordered = sorted(held.rows, key=rank_of)
    mark = _mark_of(resume_key(cursor, scope) or {})
    start = 0 if mark is None else _start_of(ordered, rank_of, held.placing, mark)
    page = ordered[start : start + limit]
    if not page or start + len(page) >= len(ordered):
        return page, None
    last = page[-1]
    resume = {
        "g": json.dumps(rank_of(last), separators=(",", ":")),
        "p": encode_place(held.placing.place(last)),
    }
    return page, encode_start_key(resume, scope=scope)

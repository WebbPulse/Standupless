"""The Focus grouping of My issues, worked out on the server so its sections can be counted and paged.

Focus answers "what should I work on next": each of the caller's issues lands in
the first section it qualifies for, from the most pressing to the least. The
rules are the client's own, `frontend/src/lib/focusGrouping.ts`, rule for rule:
a closed issue is Completed; an urgent issue outside triage is Urgent; an issue
whose SLA is at risk, breached or still running is SLA; an issue blocking another
is Blockers; an issue in its team's current cycle is Cycle work; an issue in
triage is Triage; one in a backlog status is Backlog; and the rest is Other active
work. Within a section, started issues come first, then priority from urgent to
none, with the list's own sort breaking every tie.

A Focus read is allowed only on a list keyed on one person, the assignee, creator
or subscriber index, because that read already gathers every candidate row for
each page. Sorting those rows into sections therefore costs no extra fan out, and
the first page can carry each section's exact count, so a section's header never
climbs and no row ever lands in a section above the one being read.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Optional

from webbpulse.dynamodb import encode_start_key

from app.common.api.dependencies.authz import AuthzContext
from app.common.api.dependencies.repositories import Repositories
from app.common.api.pagination import digest_scope, resume_key
from app.common.db.dynamo.base import utc_now
from app.common.db.dynamo.issues import Issue
from app.common.issue_filters import IssueFilter
from app.common.issue_keyed_reads import KEYED_READ_CAP, single
from app.common.issue_rules import TRIAGE_STATUS_ID, TeamCategories
from app.common.issue_writes import list_issues
from app.common.sla import sla_status
from app.common.team_time import local_date, team_timezone

FocusSection = Literal["urgent", "sla", "blockers", "cycle", "active", "triage", "backlog", "completed"]
"""One section of the Focus grouping."""

FOCUS_SECTIONS: tuple[FocusSection, ...] = (
    "urgent",
    "sla",
    "blockers",
    "cycle",
    "active",
    "triage",
    "backlog",
    "completed",
)
"""The sections in the order they show, the most pressing first."""

FOCUS_PRIORITY_RANK: dict[str, int] = {"urgent": 0, "high": 1, "medium": 2, "low": 3, "none": 4}
"""How a section orders priorities, urgent first and none last."""

CLOSED_CATEGORIES: frozenset[str] = frozenset({"completed", "cancelled"})
"""The status categories whose issues only ever land in Completed."""

CycleKey = tuple[str, str]
"""A cycle as a team id and a cycle id, since a cycle is read through its team."""


class FocusNeedsPersonScope(ValueError):
    """A Focus read named no single person index to read from."""


@dataclass(frozen=True)
class FocusPage:
    """One page of a list in Focus order.

    Attributes:
        rows: The page's issues, in section order and in order within each section.
        sections: The section of each issue on the page, by issue id.
        next_cursor: Where the next page starts, or `None` on the last page.
        total: How many issues the whole list holds.
        total_is_lower_bound: Whether the person index held more issues than one read gathers.
        section_totals: The exact count per section, empty sections left out, or `None` when the total is a floor.
        status_totals: The exact count per status id, `triage` issues under the triage status, or `None` likewise.
    """

    rows: list[Issue]
    sections: dict[str, FocusSection]
    next_cursor: Optional[str]
    total: int
    total_is_lower_bound: bool
    section_totals: Optional[dict[str, int]]
    status_totals: Optional[dict[str, int]]


def person_scoped(wanted: IssueFilter, subscribed: bool) -> bool:
    """Whether a list is read from one person's index, the read Focus pages from.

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


def sla_bound(issue: Issue, now: datetime) -> bool:
    """Whether an issue's SLA puts it in the SLA section: at risk, breached, or a timer still running.

    Args:
        issue: The issue.
        now: The moment the SLA is read at.

    Returns:
        True when the timer is at risk or breached, or on track and not paused.
    """
    status = sla_status(issue, now)
    if status in ("at_risk", "breached"):
        return True
    return status == "on_track" and issue.sla_paused_at is None


def focus_section_of(
    issue: Issue,
    category: Optional[str],
    current_cycles: frozenset[CycleKey],
    now: datetime,
) -> FocusSection:
    """The section an issue lands in: the first it qualifies for, in section order.

    Args:
        issue: The issue.
        category: The category of the status the issue sits in, or `None` when its
            team holds no such status, which reads as open, unstarted work.
        current_cycles: The cycles running now, each team's current one.
        now: The moment SLAs are read at.

    Returns:
        The issue's section. A closed issue only ever lands in Completed.
    """
    if category in CLOSED_CATEGORIES:
        return "completed"
    triage = issue.in_triage
    if issue.priority == "urgent" and not triage:
        return "urgent"
    if sla_bound(issue, now):
        return "sla"
    if issue.blocking_count > 0:
        return "blockers"
    if issue.cycle_id is not None and (issue.team_id, issue.cycle_id) in current_cycles:
        return "cycle"
    if triage:
        return "triage"
    if category == "backlog":
        return "backlog"
    return "active"


def order_by_focus(
    rows: Sequence[Issue],
    section_of: Callable[[Issue], FocusSection],
    category_of: Callable[[Issue], Optional[str]],
) -> list[Issue]:
    """Rows in section order, and within a section started first, then by priority, then as given.

    Args:
        rows: The rows in the list's own sort order.
        section_of: Each row's section.
        category_of: The category of each row's status, `None` when unknown.

    Returns:
        The rows reordered, the incoming order breaking every tie.
    """
    rank = {section: index for index, section in enumerate(FOCUS_SECTIONS)}
    return sorted(
        rows,
        key=lambda issue: (
            rank[section_of(issue)],
            0 if category_of(issue) == "started" else 1,
            FOCUS_PRIORITY_RANK.get(issue.priority, len(FOCUS_PRIORITY_RANK)),
        ),
    )


def current_cycles_of(repositories: Repositories, workspace_id: str, rows: Sequence[Issue]) -> frozenset[CycleKey]:
    """The cycles the rows sit in that are running now, as each team's own calendar dates them.

    Only the cycles the rows name are read, one point read each, so the cost
    follows the caller's own cycles rather than every cycle of every team.

    Args:
        repositories: The request's repositories.
        workspace_id: The workspace.
        rows: The rows whose cycles are weighed.

    Returns:
        The running, uncancelled cycles among those the rows name.
    """
    named = sorted({(issue.team_id, issue.cycle_id) for issue in rows if issue.cycle_id is not None})
    today: dict[str, str] = {}
    running: set[CycleKey] = set()
    for team_id, cycle_id in named:
        cycle = repositories.planning.get_cycle(workspace_id, team_id, cycle_id)
        if cycle is None or cycle.cancelled:
            continue
        if team_id not in today:
            today[team_id] = local_date(team_timezone(repositories, workspace_id, team_id)).isoformat()
        if cycle.status(today[team_id]) == "active":
            running.add((team_id, cycle_id))
    return frozenset(running)


def _status_key(issue: Issue) -> str:
    """The key an issue is counted under in the status totals: the triage status while in triage."""
    return TRIAGE_STATUS_ID if issue.in_triage else issue.status_id


def _start_of(ordered: Sequence[Issue], position: Mapping[str, object]) -> int:
    """Where a page resumes: just after the last issue answered, or at the saved offset once it has moved away.

    Args:
        ordered: The whole list in Focus order.
        position: The decoded cursor, empty for the first page.

    Returns:
        The index of the first row of the page.
    """
    last = position.get("i")
    if isinstance(last, str):
        for index, issue in enumerate(ordered):
            if issue.issue_id == last:
                return index + 1
    offset = position.get("o")
    return offset if isinstance(offset, int) and offset > 0 else 0


def focus_page(
    repositories: Repositories,
    context: AuthzContext,
    wanted: IssueFilter,
    *,
    sort: str,
    cursor: Optional[str],
    limit: int,
    subscribed: bool,
    reverse: bool = False,
    completed_by_recency: bool = False,
    now: Optional[datetime] = None,
) -> FocusPage:
    """One page of a person-keyed list in Focus order, with each section's count on the first page.

    The candidate rows come from the general list read with the whole person
    index as one page, so visibility, every filter and the list's sort hold
    exactly as on any other list. The cursor names the last issue answered, so
    a page resumes after it even when rows above have moved, and falls back to
    its offset when that issue has left the list. It is bound to the filter,
    sort and mode, so carried to another list it starts over.

    Args:
        repositories: The request's repositories.
        context: The caller.
        wanted: The list's filter.
        sort: The list's sort, which orders rows within a section.
        cursor: The cursor of the page before, or `None` for the first page.
        limit: The most rows the page holds.
        subscribed: Whether the list is the caller's own subscriptions.
        reverse: Whether the sort runs the other way round.
        completed_by_recency: Whether closed issues order newest closed first.
        now: The moment SLAs and cycles are read at, the current one by default.

    Returns:
        The page.

    Raises:
        FocusNeedsPersonScope: The list names no single person index.
    """
    if not person_scoped(wanted, subscribed):
        raise FocusNeedsPersonScope(
            "Focus grouping needs a list of one person's assigned, created or subscribed issues"
        )
    moment = now or utc_now()
    categories = TeamCategories(repositories, context.workspace_id)
    rows, unread = list_issues(
        repositories,
        context,
        wanted,
        team_id=None,
        sort=sort,
        cursor=None,
        limit=KEYED_READ_CAP,
        subscribed=subscribed,
        reverse=reverse,
        completed_by_recency=completed_by_recency,
        team_categories=categories,
    )
    cycles = current_cycles_of(repositories, context.workspace_id, rows)

    def category_of(issue: Issue) -> Optional[str]:
        """The category of the status an issue sits in, `None` when its team holds no such status."""
        return categories(issue.team_id).get(issue.status_id)

    sections: dict[str, FocusSection] = {
        issue.issue_id: focus_section_of(issue, category_of(issue), cycles, moment) for issue in rows
    }
    ordered = order_by_focus(rows, lambda issue: sections[issue.issue_id], category_of)

    scope = digest_scope(
        f"focus:{context.workspace_id}:{sort}:{reverse}:{completed_by_recency}:{subscribed}:{wanted.fingerprint()}"
    )
    position = resume_key(cursor, scope) or {}
    start = _start_of(ordered, position)
    page = ordered[start : start + limit]
    end = start + len(page)
    next_cursor = (
        encode_start_key({"i": page[-1].issue_id, "o": end}, scope=scope) if page and end < len(ordered) else None
    )
    floor = unread is not None or len(rows) >= KEYED_READ_CAP
    return FocusPage(
        rows=page,
        sections={issue.issue_id: sections[issue.issue_id] for issue in page},
        next_cursor=next_cursor,
        total=len(rows),
        total_is_lower_bound=floor,
        section_totals=None if floor else dict(Counter(sections.values())),
        status_totals=None if floor else dict(Counter(_status_key(issue) for issue in rows)),
    )

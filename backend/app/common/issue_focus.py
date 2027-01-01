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

A Focus read is allowed only on a list keyed on one person; see
`app.common.issue_person_pages`, which reads, counts and pages it.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Optional

from app.common.api.dependencies.authz import AuthzContext
from app.common.api.dependencies.repositories import Repositories
from app.common.db.dynamo.base import utc_now
from app.common.db.dynamo.issues import Issue
from app.common.issue_person_pages import PersonListQuery, cut_page, read_person_rows
from app.common.issue_rules import TeamCategories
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


def focus_page(
    repositories: Repositories,
    context: AuthzContext,
    query: PersonListQuery,
    *,
    cursor: Optional[str],
    limit: int,
    now: Optional[datetime] = None,
) -> FocusPage:
    """One page of a person-keyed list in Focus order, with each section's count on the first page.

    Args:
        repositories: The request's repositories.
        context: The caller.
        query: The list, its sort ordering rows within a section.
        cursor: The cursor of the page before, or `None` for the first page.
        limit: The most rows the page holds.
        now: The moment SLAs and cycles are read at, the current one by default.

    Returns:
        The page.

    Raises:
        NeedsPersonScope: The list names no single person index.
    """
    moment = now or utc_now()
    categories = TeamCategories(repositories, context.workspace_id)
    held = read_person_rows(repositories, context, query, categories)
    cycles = current_cycles_of(repositories, context.workspace_id, held.rows)

    def category_of(issue: Issue) -> Optional[str]:
        """The category of the status an issue sits in, `None` when its team holds no such status."""
        return categories(issue.team_id).get(issue.status_id)

    sections: dict[str, FocusSection] = {
        issue.issue_id: focus_section_of(issue, category_of(issue), cycles, moment) for issue in held.rows
    }
    page, next_cursor = cut_page(
        order_by_focus(held.rows, lambda issue: sections[issue.issue_id], category_of),
        grouping="focus",
        workspace_id=context.workspace_id,
        query=query,
        cursor=cursor,
        limit=limit,
    )
    return FocusPage(
        rows=page,
        sections={issue.issue_id: sections[issue.issue_id] for issue in page},
        next_cursor=next_cursor,
        total=len(held.rows),
        total_is_lower_bound=held.is_floor,
        section_totals=None if held.is_floor else dict(Counter(sections.values())),
        status_totals=held.status_totals,
    )

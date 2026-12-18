"""The workspace home: one read that answers what the landing page draws.

Home is about the caller: their open assigned work, the pull requests on it and
their unread inbox. Every section is read from a per-user index, the assignee
index and the unread inbox index, so the read costs the same on a quiet
workspace and a busy one, and whatever number of teams the caller is on.
Workspace and team wide sections, such as what shipped, cycles and projects,
live on their own pages.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import date, datetime, timedelta
from typing import Generic, Optional, TypeVar

from webbpulse.dynamodb import gather_reads

from app.common import issue_keys
from app.common.api.dependencies.authz import AuthzContext
from app.common.api.dependencies.repositories import Repositories
from app.common.api.schemas.home import (
    FocusReason,
    HomeAttentionItem,
    HomeFocusRead,
    HomeInboxRead,
    HomePullRequestItem,
    HomeRead,
)
from app.common.api.schemas.issues import IssueRead, PullRequestSummaryEntryRead, PullRequestSummaryRead
from app.common.api.schemas.views import NotificationRead
from app.common.db.dynamo.base import utc_now
from app.common.db.dynamo.issues import Issue
from app.common.inbox import list_notifications
from app.common.issue_filters import ME, build_issue_filter
from app.common.issue_rules import TeamCategories
from app.common.issue_writes import list_issues
from app.common.sla import sla_status
from app.common.standup import DUE_SOON_DAYS, StandupWindowError, resolve_zone

FOCUS_READ_LIMIT = 100
"""How many open assigned issues the focus section reads before it reports `truncated`."""

ATTENTION_LIMIT = 8
"""How many issues the needs attention group lists."""

IN_PROGRESS_LIMIT = 10
"""How many issues the in progress group lists."""

UP_NEXT_LIMIT = 6
"""How many issues the up next group lists."""

INBOX_LIMIT = 5
"""How many unread notifications the home lists."""

PULL_REQUEST_LIMIT = 8
"""How many open pull requests on the caller's issues the home lists."""

READ_WORKERS = 3
"""How many of the home's independent reads are in flight at once: the focus, the inbox and its count."""

OPEN_PULL_REQUEST_STATES = ("open", "draft")
"""The pull request states the home counts as still in flight."""

PRIORITY_RANK: dict[str, int] = {"urgent": 0, "high": 1, "medium": 2, "low": 3, "none": 4}
"""Priority order for the focus lists, urgent first and unset last."""

OPEN_FOCUS_CATEGORIES = ("completed", "cancelled")
"""The status categories the focus section leaves out."""


CategoryLookup = Callable[[str], Mapping[str, str]]
"""Status id to category for one team, read once per request."""

T = TypeVar("T")


class UnknownTimezone(ValueError):
    """The caller named a timezone that is not an IANA zone."""


class _Read(Generic[T]):
    """One read handed to `gather_reads`, keeping its result typed for the code that assembles the home."""

    def __init__(self, call: Callable[[], T]) -> None:
        """Hold the read to run.

        Args:
            call: The read, taking no arguments.
        """
        self._call = call
        self._result: list[T] = []

    def __call__(self) -> None:
        """Run the read and keep what it answered."""
        self._result.append(self._call())

    @property
    def value(self) -> T:
        """What the read answered.

        Raises:
            RuntimeError: When the read has not run yet.
        """
        if not self._result:
            msg = "The read has not run."
            raise RuntimeError(msg)
        return self._result[0]


def home_for(
    repositories: Repositories,
    context: AuthzContext,
    *,
    timezone: str = "UTC",
    now: Optional[datetime] = None,
) -> HomeRead:
    """The caller's workspace home, with `today` in their timezone.

    Three reads run at once: the focus, which reads the teams and their statuses
    in one workspace read before the caller's assignee index, the newest unread
    notifications and the unread count. None of them grows with the workspace or
    with how many teams the caller is on.

    Args:
        repositories: The request's repositories.
        context: The caller.
        timezone: The caller's IANA timezone, which decides what today is for due dates.
        now: The moment to answer for, the current time when left out.

    Returns:
        The caller's home.

    Raises:
        UnknownTimezone: For a zone name the zone database does not know.
    """
    try:
        zone = resolve_zone(timezone)
    except StandupWindowError as exc:
        raise UnknownTimezone(str(exc)) from exc
    moment = now or utc_now()
    today = moment.astimezone(zone).date()

    focus_read = _Read(lambda: _focus_for(repositories, context, today))
    inbox_read = _Read(lambda: _unread(repositories, context))
    count_read = _Read(lambda: repositories.inbox.unread_count(context.workspace_id, context.user_id))
    gather_reads([focus_read, inbox_read, count_read], max_concurrency=READ_WORKERS)

    focus, assigned = focus_read.value
    return HomeRead(
        generated_at=moment,
        today=today.isoformat(),
        focus=focus,
        inbox=HomeInboxRead(unread_count=count_read.value, items=inbox_read.value),
        pull_requests=_pull_requests(assigned),
    )


def _focus_for(repositories: Repositories, context: AuthzContext, today: date) -> tuple[HomeFocusRead, list[Issue]]:
    """The caller's focus, after loading the statuses of every team they can see in one workspace read.

    Args:
        repositories: The request's repositories.
        context: The caller.
        today: The caller's date.

    Returns:
        The focus section and the open assigned issues it was built from.
    """
    teams = repositories.teams.list_for_workspace(context.workspace_id)
    issue_keys.remember(teams)
    visible = [team.team_id for team in teams if context.can_see_team(team.team_id)]
    if not visible:
        return _empty_focus(), []
    team_categories = TeamCategories(repositories, context.workspace_id)
    team_categories.preload(visible)
    return _focus(repositories, context, today, team_categories)


def _unread(repositories: Repositories, context: AuthzContext) -> list[NotificationRead]:
    """The caller's newest unread notifications, snoozed ones left out.

    Args:
        repositories: The request's repositories.
        context: The caller.

    Returns:
        Up to `INBOX_LIMIT` notifications, newest first.
    """
    items, _ = list_notifications(repositories, context, unread=True, snoozed=False, cursor=None, limit=INBOX_LIMIT)
    return items


def _empty_focus() -> HomeFocusRead:
    """The focus section of a caller who can see no team."""
    return HomeFocusRead(open_count=0, attention_count=0, in_progress_count=0, up_next_count=0)


def _reasons(issue: Issue, today: date) -> list[FocusReason]:
    """Every reason one open issue needs attention today, most pressing first."""
    reasons: list[FocusReason] = []
    if issue.due_date and issue.due_date < today.isoformat():
        reasons.append("overdue")
    elif issue.due_date and issue.due_date <= (today + timedelta(days=DUE_SOON_DAYS)).isoformat():
        reasons.append("due_soon")
    sla = sla_status(issue)
    if sla == "breached":
        reasons.append("sla_breached")
    elif sla == "at_risk":
        reasons.append("sla_at_risk")
    if issue.blocked_by_open_count > 0:
        reasons.append("blocked")
    return reasons


REASON_RANK: dict[str, int] = {"overdue": 0, "sla_breached": 1, "due_soon": 2, "sla_at_risk": 3, "blocked": 4}
"""How pressing each reason is, lower first, for ordering the attention group."""


def _priority_key(issue: Issue) -> tuple[int, float]:
    """Priority first, then most recently touched."""
    return (PRIORITY_RANK.get(issue.priority, 4), -issue.updated_at.timestamp())


def _focus(
    repositories: Repositories,
    context: AuthzContext,
    today: date,
    team_categories: CategoryLookup,
) -> tuple[HomeFocusRead, list[Issue]]:
    """The caller's open assigned issues, grouped into attention, in progress and up next, and the rows read."""
    wanted = build_issue_filter(
        user_id=context.user_id, assignee_id=[ME], status_category_not=list(OPEN_FOCUS_CATEGORIES)
    )
    rows, next_cursor = list_issues(
        repositories,
        context,
        wanted,
        team_id=None,
        sort="priority_desc",
        cursor=None,
        limit=FOCUS_READ_LIMIT,
        team_categories=team_categories,
    )
    attention: list[tuple[Issue, list[FocusReason]]] = []
    in_progress: list[Issue] = []
    up_next: list[Issue] = []
    for issue in rows:
        reasons = _reasons(issue, today)
        category = team_categories(issue.team_id).get(issue.status_id)
        if reasons:
            attention.append((issue, reasons))
        elif category == "started":
            in_progress.append(issue)
        elif category == "unstarted":
            up_next.append(issue)
    attention.sort(
        key=lambda pair: (
            min(REASON_RANK[reason] for reason in pair[1]),
            pair[0].due_date or "9999-99-99",
            _priority_key(pair[0]),
        )
    )
    in_progress.sort(key=_priority_key)
    up_next.sort(key=_priority_key)
    focus = HomeFocusRead(
        open_count=len(rows),
        truncated=next_cursor is not None,
        attention_count=len(attention),
        in_progress_count=len(in_progress),
        up_next_count=len(up_next),
        attention=[
            HomeAttentionItem(issue=IssueRead.from_row(issue), reasons=reasons)
            for issue, reasons in attention[:ATTENTION_LIMIT]
        ],
        in_progress=[IssueRead.from_row(issue) for issue in in_progress[:IN_PROGRESS_LIMIT]],
        up_next=[IssueRead.from_row(issue) for issue in up_next[:UP_NEXT_LIMIT]],
    )
    return focus, rows


REVIEW_RANK: dict[str, int] = {"changes_requested": 0, "approved": 1, "pending": 2, "none": 3}
"""How soon an open pull request wants the caller, lower first: changes asked for, then ready to merge."""


def _pull_request_key(pair: tuple[Issue, PullRequestSummaryEntryRead]) -> tuple[int, int, int, float]:
    """Open before draft, failing checks and requested changes first, then most recently touched issue."""
    issue, entry = pair
    return (
        1 if entry.state == "draft" else 0,
        0 if entry.ci_state == "failure" else 1,
        REVIEW_RANK.get(entry.review_state, 3),
        -issue.updated_at.timestamp(),
    )


def _pull_requests(assigned: list[Issue]) -> list[HomePullRequestItem]:
    """Open and draft pull requests linked to the caller's open assigned issues, one row per pull request.

    Read off the summary each issue row already carries, so this costs no read of
    its own. A pull request linked to several of the caller's issues is listed
    once, under the issue touched most recently.
    """
    found: dict[tuple[str, int], tuple[Issue, PullRequestSummaryEntryRead]] = {}
    for issue in assigned:
        summary = PullRequestSummaryRead.from_summary(issue.pull_request_summary)
        if summary is None:
            continue
        for entry in summary.pull_requests:
            if entry.state not in OPEN_PULL_REQUEST_STATES:
                continue
            key = (entry.repository_full_name, entry.number)
            held = found.get(key)
            if held is None or issue.updated_at > held[0].updated_at:
                found[key] = (issue, entry)
    ordered = sorted(found.values(), key=_pull_request_key)
    return [
        HomePullRequestItem(issue=IssueRead.from_row(issue), pull_request=entry)
        for issue, entry in ordered[:PULL_REQUEST_LIMIT]
    ]

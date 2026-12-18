"""Response schemas for the workspace home, one aggregate read for the landing page.

Held in `common` beside the other read shapes so the route and any later tool
answer the same body.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.common.api.schemas.issues import IssueRead, PullRequestSummaryEntryRead
from app.common.api.schemas.views import NotificationRead

FocusReason = Literal["overdue", "due_soon", "sla_breached", "sla_at_risk", "blocked"]
"""Why an open issue assigned to the caller needs attention now."""


class HomeAttentionItem(BaseModel):
    """One assigned issue that needs attention, with every reason that applies."""

    issue: IssueRead
    reasons: list[FocusReason]


class HomeFocusRead(BaseModel):
    """The caller's open assigned work, split into what needs attention, what is started and what is next.

    Each issue appears in one group only, attention first. The counts are the
    whole group, and the lists are the first few of it.
    """

    open_count: int
    truncated: bool = False
    attention_count: int
    in_progress_count: int
    up_next_count: int
    attention: list[HomeAttentionItem] = Field(default_factory=list)
    in_progress: list[IssueRead] = Field(default_factory=list)
    up_next: list[IssueRead] = Field(default_factory=list)


class HomePullRequestItem(BaseModel):
    """One open or draft pull request linked to an issue assigned to the caller, and that issue."""

    issue: IssueRead
    pull_request: PullRequestSummaryEntryRead


class HomeInboxRead(BaseModel):
    """The caller's unread count, capped like the inbox badge, and the newest unread rows."""

    unread_count: int
    items: list[NotificationRead] = Field(default_factory=list)


class HomeRead(BaseModel):
    """Everything the workspace home draws, read in one request.

    Every section is the caller's own: `focus` is their open assigned work,
    `pull_requests` the open ones linked to it and `inbox` their unread
    notifications.
    """

    generated_at: datetime
    today: str
    focus: HomeFocusRead
    inbox: HomeInboxRead
    pull_requests: list[HomePullRequestItem] = Field(default_factory=list)

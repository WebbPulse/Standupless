"""Sending a member's report of an issue or a comment to support.

A report writes nothing to the workspace: no notification, no activity and no audit
event, because a workspace's admins read all three and may be who was reported. The
log line carries ids alone, so an operator can trace a report without its text. The
email carries a copy of the reported text, read here and never taken from the caller.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from urllib.parse import quote

from fastapi import HTTPException, status
from webbpulse.ratelimit import RateLimiter

from app.common.api.dependencies.authz import AuthzContext, refuse_api_key_actor
from app.common.api.dependencies.repositories import Repositories
from app.common.comment_writes import load_comment
from app.common.core.config import settings
from app.common.discussion_rules import load_visible_issue, not_found
from app.common.document_comments import load_document_comment
from app.common.email import deliver
from app.common.email.content_report import ReportedContent, Reporter, render_content_report
from app.domains.discussion.schemas.discussion import ContentReportCreate

_log = logging.getLogger(__name__)

RATE_LIMIT_NAMESPACE = "content-report"
"""The rate limiter namespace reports count under."""

REPORTS_PER_HOUR = 10
"""The most reports one person may send in an hour, across every workspace they are in."""


@dataclass(frozen=True)
class _Located:
    """Reported content the caller may read: its path under the workspace, its author and its stored text."""

    path: str
    author_id: str
    text: str


def _locate(repositories: Repositories, context: AuthzContext, payload: ContentReportCreate) -> _Located:
    """The reported content, or a 404.

    The text comes from the row the access check answered, so there is no second,
    unguarded read. It is the reported item's alone: an issue's title and
    description, or one comment.

    Every branch goes through the read the content itself is served by, so a target
    the caller cannot see is the same 404 as one that does not exist.
    """
    if payload.target_kind == "issue":
        issue = load_visible_issue(repositories, context, payload.target_id)
        return _Located(
            path=f"issues/{quote(issue.key, safe='')}",
            author_id=issue.created_by,
            text=f"{issue.title}\n\n{issue.body or ''}",
        )
    anchor = f"#comment-{quote(payload.target_id, safe='')}"
    if payload.document_id:
        comment = load_document_comment(repositories, context, payload.document_id, payload.target_id)
        return _Located(
            path=f"documents/{quote(payload.document_id, safe='')}{anchor}",
            author_id=comment.author_id,
            text=comment.body,
        )
    if not payload.issue_id:
        raise not_found()
    issue = load_visible_issue(repositories, context, payload.issue_id)
    comment = load_comment(repositories, context, payload.issue_id, payload.target_id)
    return _Located(path=f"issues/{quote(issue.key, safe='')}{anchor}", author_id=comment.author_id, text=comment.body)


def _not_sent() -> HTTPException:
    """The 503 for a report support did not receive."""
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail={
            "error_code": "REPORT_NOT_SENT",
            "message": "A content report could not be sent to support.",
        },
    )


def _hold_to_limit(user_id: str) -> None:
    """Count one report against its sender.

    Args:
        user_id: The person reporting.

    Raises:
        HTTPException: A 429 once they are at the hourly limit, and a 503
            `REPORT_NOT_SENT` when the count cannot be read.
    """
    decision = RateLimiter(namespace=RATE_LIMIT_NAMESPACE).check(user_id, limit=REPORTS_PER_HOUR, window_seconds=3600)
    if decision.allowed:
        return
    if decision.failed_closed:
        raise _not_sent()
    raise HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail={
            "error_code": "REPORT_LIMIT_REACHED",
            "message": f"You have sent several reports in the last hour. Email {settings.support_email} instead.",
        },
    )


def send_report(repositories: Repositories, context: AuthzContext, payload: ContentReportCreate) -> None:
    """Email one report to support, or refuse it.

    Args:
        repositories: The request's repository bundle.
        context: The caller, who must be a signed-in person.
        payload: What is reported and why.

    Raises:
        HTTPException: A 403 for an API key or token, a 404 for content the caller
            cannot see, a 429 at the hourly limit, and a 503 `REPORT_NOT_SENT` when
            the email did not go or the sender's count could not be read.
    """
    refuse_api_key_actor(context)
    located = _locate(repositories, context, payload)
    workspace = repositories.workspaces.get(context.workspace_id)
    reporter = repositories.users.get(context.user_id)
    if workspace is None or reporter is None:
        raise not_found()
    _hold_to_limit(context.user_id)

    message = render_content_report(
        to=settings.support_email,
        reporter=Reporter(user_id=context.user_id, name=reporter.display_name, email=reporter.email),
        target=ReportedContent(
            kind=payload.target_kind,
            url=f"{settings.frontend_base_url}/w/{quote(workspace.slug, safe='')}/{located.path}",
            author_id=located.author_id,
            workspace_id=context.workspace_id,
            workspace_name=workspace.name,
            target_id=payload.target_id,
            text=located.text,
        ),
        reason=payload.reason,
    )
    sent = deliver(message, event="content_report")
    _log.info(
        "A member reported content.",
        extra={
            "event": "content_report",
            "workspace_id": context.workspace_id,
            "target_kind": payload.target_kind,
            "target_id": payload.target_id,
            "sent": sent,
        },
    )
    if not sent:
        raise _not_sent()

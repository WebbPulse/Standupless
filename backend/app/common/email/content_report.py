"""Rendering the email that carries a member's content report to support.

It names the content by link and id and never quotes it, so reporting does not copy
a workspace's text into a mailbox. The reporter is named because support has to
answer them; nothing in the workspace is told who reported.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from webbpulse.email_layout import Button, EmailBlock, Heading, Paragraph, Strong
from webbpulse.identity.email import EmailMessage

from app.common.core.config import settings
from app.common.email.brand import render
from app.common.email.delivery import with_reply_to

ReportedKind = Literal["issue", "comment"]


@dataclass(frozen=True)
class Reporter:
    """The member who reported something."""

    user_id: str
    name: str
    email: str


@dataclass(frozen=True)
class ReportedContent:
    """What was reported, named so support can find it without its text."""

    kind: ReportedKind
    url: str
    author_id: str
    workspace_id: str
    workspace_name: str
    target_id: str


def render_content_report(*, to: str, reporter: Reporter, target: ReportedContent, reason: str) -> EmailMessage:
    """The message telling support that a member reported an issue or a comment.

    Args:
        to: The support address.
        reporter: Who reported it, whose address becomes the reply address.
        target: What was reported.
        reason: What the reporter wrote, possibly nothing.

    Returns:
        The rendered message, replying to the reporter.
    """
    workspace = target.workspace_name.strip() or "a workspace"
    name = reporter.name.strip() or "A member"
    article = "an" if target.kind == "issue" else "a"
    blocks: list[EmailBlock] = [
        Heading(f"Reported {target.kind}"),
        Paragraph(
            f"{name} ({reporter.email}) reported {article} {target.kind} in ",
            Strong(workspace),
            f" on {settings.PROJECT_NAME}.",
        ),
        Paragraph("Their reason: ", Strong(reason.strip() or "None given.")),
        Button(f"Open the {target.kind}", target.url, show_url=True),
        Paragraph(
            f"Workspace {target.workspace_id}. {target.kind.capitalize()} {target.target_id}. "
            f"Written by user {target.author_id}. Reported by user {reporter.user_id}.",
            muted=True,
        ),
        Paragraph("Reply to this email to answer the person who reported it.", muted=True),
    ]
    return with_reply_to(
        render(
            to=to,
            subject=f"Reported {target.kind} in {workspace}",
            preheader=f"{name} reported {target.kind} {target.target_id}.",
            blocks=blocks,
            tags={"purpose": "content_report"},
        ),
        reporter.email,
    )

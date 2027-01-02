"""Rendering the email that carries a member's content report to support.

It carries the reported text as it was when reported, because support cannot open a
private workspace and the author could edit or delete the text first. The copy stays
in the body, quoted under its own label: never in the subject, the preheader or the
tags. The reporter is named because support has to answer them; nothing in the
workspace is told who reported.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import Literal

from webbpulse.email_layout import Button, EmailBlock, Heading, Paragraph, Quote, Strong
from webbpulse.identity.email import EmailMessage

from app.common.core.config import settings
from app.common.email.brand import render
from app.common.email.delivery import with_reply_to

ReportedKind = Literal["issue", "comment"]

REPORTED_TEXT_MAX = 10_000
"""The most characters of the reported text an email carries."""


@dataclass(frozen=True)
class Reporter:
    """The member who reported something."""

    user_id: str
    name: str
    email: str


@dataclass(frozen=True)
class ReportedContent:
    """What was reported.

    `text` is the stored text of the reported item alone, with every mention and
    reference as written, since resolving one could reveal something the reporter
    cannot read.
    """

    kind: ReportedKind
    url: str
    author_id: str
    workspace_id: str
    workspace_name: str
    target_id: str
    text: str


def one_line(value: str) -> str:
    """A name somebody chose, made safe to put in a subject.

    A subject with a line break or a control character can be refused by the mail
    provider, which would let a workspace's name stop every report from it.

    Args:
        value: The name as stored.

    Returns:
        The name with each run of whitespace as one space and every other
        unprintable character dropped.
    """
    spaced = "".join(" " if character.isspace() else character for character in value)
    return " ".join("".join(character for character in spaced if character.isprintable()).split())


def readable_text(value: str) -> str:
    """Written text with its lines kept and the characters no mail should carry dropped.

    Args:
        value: The text as stored or sent.

    Returns:
        The text with line endings as newlines and without control characters or
        lone surrogates, trimmed at both ends.
    """
    lines = value.replace("\r\n", "\n").replace("\r", "\n")
    return "".join(
        character for character in lines if character in "\n\t" or unicodedata.category(character) not in {"Cc", "Cs"}
    ).strip()


def _reported_text_blocks(target: ReportedContent) -> list[EmailBlock]:
    """The copy of the reported text under its own label, saying so when it was cut."""
    text = readable_text(target.text)
    label = f"The {target.kind} as it was when reported:"
    if not text:
        return [Paragraph(f"The {target.kind} had no text when it was reported.")]
    if len(text) <= REPORTED_TEXT_MAX:
        return [Paragraph(label), Quote(text)]
    return [
        Paragraph(label),
        Quote(text[:REPORTED_TEXT_MAX]),
        Paragraph(f"The text was cut here. These are the first {REPORTED_TEXT_MAX:,} of its {len(text):,} characters."),
    ]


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
    workspace = one_line(target.workspace_name) or "a workspace"
    name = one_line(reporter.name) or "A member"
    written = readable_text(reason)
    article = "an" if target.kind == "issue" else "a"
    blocks: list[EmailBlock] = [
        Heading(f"Reported {target.kind}"),
        Paragraph(
            f"{name} ({reporter.email}) reported {article} {target.kind} in ",
            Strong(workspace),
            f" on {settings.PROJECT_NAME}.",
        ),
        *([Paragraph("Their reason:"), Quote(written)] if written else [Paragraph("They gave no reason.")]),
        *_reported_text_blocks(target),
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

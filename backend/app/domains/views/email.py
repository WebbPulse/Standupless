"""Rendering the notification emails an inbox row also goes out as.

One message per notification kind, built from the same row the inbox renders, so
an email and the badge behind it can never describe different things. Both parts
come from the same blocks through the shared branded shell, which escapes every
value, so a new kind cannot be added with an unescaped title in it.

The link is built from `settings.frontend_base_url` rather than a request host,
because a stream consumer serves no request and the SPA lives on its own domain.
"""

from __future__ import annotations

import re
from datetime import date
from string import Template
from typing import Mapping, Sequence
from urllib.parse import quote

from webbpulse.email_layout import (
    BulletList,
    Button,
    EmailBlock,
    EmailLink,
    Heading,
    ListItem,
    Paragraph,
    Quote,
)
from webbpulse.identity.email import EmailMessage

from app.common.core.config import settings
from app.common.db.dynamo.notify_digests import DigestEntry
from app.common.email.brand import notification_settings_url, render
from app.common.email_unsubscribe import list_unsubscribe_headers
from app.common.readable_ids import initiative_web_url, project_web_url
from app.common.standup import StandupDigest, StandupItem, StandupPerson

EXCERPT_LIMIT = 280
"""How much of a comment an email carries before it is cut.

Long enough that most comments arrive whole and short enough that a pasted stack
trace does not become the message.
"""

EXCERPT_SOURCE_LIMIT = 8192
"""How many leading characters of a body an excerpt is made from.

Far more than an excerpt shows, and small enough that the longest comment costs
the consumer every workspace shares no more than a short one.
"""

_HEADLINES: Mapping[str, str] = {
    "assigned": "$actor assigned this issue to you.",
    "mentioned": "$actor mentioned you in a comment.",
    "commented": "$actor commented on this issue.",
    "status_changed": "$actor changed the status of this issue.",
    "subscribed": "$actor subscribed you to this issue.",
    "mentioned_in_description": "$actor mentioned you in this issue.",
    "due_soon": "This issue assigned to you is due soon.",
    "overdue": "This issue assigned to you is overdue.",
    "sla_at_risk": "This issue assigned to you is close to breaching its SLA.",
    "sla_breached": "This issue assigned to you has breached its SLA.",
    "reminder": "You asked to be reminded about this issue.",
    "triage_new": "A new issue is waiting in triage for your team.",
    "view_issue_added": "An issue was added to a view you follow.",
    "view_project_added": "A project was added to a view you follow.",
    "reaction": "$actor reacted to your comment.",
    "issue_completed": "$actor completed this issue.",
    "issue_cancelled": "$actor canceled this issue.",
    "priority_urgent": "$actor marked this issue as urgent.",
    "blocking_changed": "$actor changed what blocks this issue.",
    "blocked_by": "$actor marked this issue as blocked by another.",
    "blocking": "$actor marked this issue as blocking another.",
    "unblocked_by": "$actor removed an issue blocking this one.",
    "no_longer_blocking": "$actor removed an issue this one was blocking.",
    "blocker_resolved": "$actor resolved an issue blocking this one.",
    "team_issue_created": "$actor created an issue in a team you follow.",
    "project_lead_assigned": "$actor made you the lead of this project.",
    "project_member_added": "$actor added you to this project.",
    "initiative_owner_assigned": "$actor made you the owner of this initiative.",
}

DUE_KINDS: frozenset[str] = frozenset({"due_soon", "overdue", "sla_at_risk", "sla_breached"})
"""The due date and SLA reminders, which have no actor and reach the assignee alone."""

_ISSUE_REASON = (
    "You are receiving this because you follow activity on this issue. "
    "Turn these off in your {product} notification settings."
)
_ASSIGNEE_REASON = (
    "You are receiving this because this issue is assigned to you. "
    "Turn these off in your {product} notification settings."
)
_REMINDER_REASON = (
    "You are receiving this because you set a reminder on this issue. "
    "Turn these off in your {product} notification settings."
)
_TRIAGE_REASON = (
    "You are receiving this because you are on triage duty for this team. "
    "Turn these off in your {product} notification settings."
)
_VIEW_REASON = (
    "You are receiving this because you subscribed to a view this issue now matches. "
    "Turn these off in your {product} notification settings."
)
_TEAM_REASON = (
    "You are receiving this because you subscribed to new issues in this team. "
    "Turn these off in the team's notification menu or your {product} notification settings."
)
_COMMENT_REASON = (
    "You are receiving this because you wrote the comment. Turn these off in your {product} notification settings."
)
_PROJECT_REASON = (
    "You are receiving this because you lead or are a member of this project. "
    "Turn these off in your {product} notification settings."
)
_VIEW_PROJECT_REASON = (
    "You are receiving this because you subscribed to a view this project now matches. "
    "Turn these off in your {product} notification settings."
)
_DIGEST_REASON = (
    "You are receiving this because you follow activity in {product}. Turn these off in your notification settings."
)


def _issue_reason(kind: str) -> str:
    """The footer line saying why one issue notification reached its reader."""
    if kind == "reminder":
        return _REMINDER_REASON
    if kind == "triage_new":
        return _TRIAGE_REASON
    if kind == "view_issue_added":
        return _VIEW_REASON
    if kind == "reaction":
        return _COMMENT_REASON
    if kind == "team_issue_created":
        return _TEAM_REASON
    return _ASSIGNEE_REASON if kind in DUE_KINDS else _ISSUE_REASON


def issue_url(workspace_slug: str, issue_key: str) -> str:
    """The SPA link to one issue, or to the workspace list when the slug is gone.

    A workspace whose row cannot be read still gets a working link rather than a
    broken path, because an email that arrives after a rename is a link problem
    and not a reason to withhold the notification.
    """
    base = settings.frontend_base_url
    if not workspace_slug:
        return f"{base}/workspaces"
    return f"{base}/w/{quote(workspace_slug, safe='')}/issues/{quote(issue_key, safe='')}"


MARKDOWN_IMAGE = re.compile(
    r"!\[(?P<alt>(?:[^\[\]]|(?<!!)\[)*+)\]"
    r"\((?P<src>(?:[^()\s]++|\([^()\s]*+\))++)"
    r"(?:\s++\"[^\"]*+\")?\)"
)
"""An inline image or video embed in a Markdown body.

The label stops at the next `![` and the address at an unbalanced parenthesis, and
neither gives back what it matched, so a run of unfinished embeds is read once
rather than once per embed.
"""


def _media_label(match: "re.Match[str]") -> str:
    """The plain text an embedded image or video reads as in an email."""
    kind = "Video" if "media=video" in match.group("src") else "Image"
    alt = match.group("alt").strip()
    return f"[{kind}: {alt}]" if alt else f"[{kind}]"


CALLOUT_BLOCK = re.compile(
    r"^ {0,3}>[ \t]?\[!(?P<kind>note|tip|important|warning|caution)\][ \t]*(?P<rest>.*)(?P<body>(?:\n {0,3}>.*)*)",
    re.IGNORECASE | re.MULTILINE,
)
"""A GitHub alert callout, such as `> [!NOTE]`, with the quoted lines under it."""

CALLOUT_LABELS = {
    "note": "Note",
    "tip": "Tip",
    "important": "Important",
    "warning": "Warning",
    "caution": "Danger",
}
"""The name each alert kind reads as, matching the editor's kind switcher."""

QUOTE_PREFIX = re.compile(r"^ {0,3}>[ \t]?", re.MULTILINE)
"""The marker that opens each line of a quote."""


def _callout_text(match: "re.Match[str]") -> str:
    """The plain text a callout reads as in an email, its kind leading its body."""
    label = CALLOUT_LABELS[match.group("kind").lower()]
    body = QUOTE_PREFIX.sub("", match.group("body"))
    text = " ".join(f"{match.group('rest')} {body}".split())
    return f"{label}: {text}" if text else label


def _excerpt_source(body: str) -> str:
    """The leading part of a body an excerpt is made from.

    An embed whose address the cut falls inside is closed again, so it still reads
    as its label instead of a piece of its address.

    Args:
        body: The whole Markdown body.

    Returns:
        The body itself when it is short enough, otherwise its opening.
    """
    if len(body) <= EXCERPT_SOURCE_LIMIT:
        return body
    head = body[:EXCERPT_SOURCE_LIMIT]
    _, opened, address = head[max(head.rfind("!["), 0) :].partition("](")
    return f"{head})" if opened and ")" not in address else head


def excerpt(body: str) -> str:
    """One comment cut to `EXCERPT_LIMIT`, with an ellipsis when it was cut.

    Embedded images and videos read as a short label rather than a URL, because
    the content URL needs a token the email cannot carry; the issue link beside
    the excerpt is where the reader sees them. A callout reads as its kind and
    its text rather than the alert marker GitHub stores it with. Only the first
    `EXCERPT_SOURCE_LIMIT` characters are read.
    """
    readable = CALLOUT_BLOCK.sub(_callout_text, MARKDOWN_IMAGE.sub(_media_label, _excerpt_source(body)))
    collapsed = " ".join(readable.split())
    if len(collapsed) <= EXCERPT_LIMIT and len(body) <= EXCERPT_SOURCE_LIMIT:
        return collapsed
    return collapsed[:EXCERPT_LIMIT].rstrip() + "..."


def _settings_link(workspace_slug: str) -> tuple[EmailLink, ...]:
    """The footer link to the reader's notification settings."""
    return (EmailLink("Notification settings", notification_settings_url(workspace_slug)),)


REPLY_HINT = "Reply to this email to add a comment."


def render_notification(
    *,
    kind: str,
    to: str,
    actor_name: str,
    issue_key: str,
    issue_title: str,
    workspace_slug: str,
    comment_excerpt: str = "",
    headline_key: str | None = None,
    accent: str | None = None,
    replyable: bool = False,
    unsubscribe_links: Sequence[EmailLink] = (),
) -> EmailMessage:
    """Render the email for one inbox notification.

    The subject is `[ABC-123] Title`, which is what threads a conversation about
    one issue together in a mail client and what a person scans for. An unknown
    kind falls back to the plainest headline rather than raising: the inbox row is
    already written, and a kind added without a template here should still mail.
    `headline_key` picks a more specific headline than the kind's own, such as a
    mention in a description rather than in a comment. `replyable` adds the line
    saying a reply to the email posts as a comment, for an email sent with a
    reply address.
    """
    actor = actor_name.strip() or "Someone"
    title = issue_title.strip() or "Untitled issue"
    label = f"{issue_key} {title}" if issue_key else title
    subject = f"[{issue_key}] {title}" if issue_key else title
    link = issue_url(workspace_slug, issue_key)
    headline = Template(_HEADLINES.get(headline_key or kind, "$actor updated this issue.")).substitute(actor=actor)
    trimmed = excerpt(comment_excerpt)

    blocks: list[EmailBlock] = [Heading(label), Paragraph(headline)]
    if trimmed:
        blocks.append(Quote(trimmed))
    blocks.append(Button("Open issue", link, show_url=True))
    if replyable:
        blocks.append(Paragraph(REPLY_HINT))
    return render(
        to=to,
        subject=subject,
        preheader=headline,
        blocks=blocks,
        footer_note=_issue_reason(kind).format(product=settings.PROJECT_NAME),
        footer_links=(*unsubscribe_links, *_settings_link(workspace_slug)),
        headers=list_unsubscribe_headers(unsubscribe_links),
        tags={"purpose": "notification", "kind": kind},
        accent=accent,
    )


_HEALTH_LABELS: Mapping[str, str] = {"on_track": "On track", "at_risk": "At risk", "off_track": "Off track"}


def project_url(workspace_slug: str, project_id: str, project_name: str = "") -> str:
    """The SPA link to one project's updates, or to the workspace list when the slug is gone."""
    if not workspace_slug:
        return f"{settings.frontend_base_url}/workspaces"
    return f"{project_web_url(workspace_slug, project_id, project_name)}?tab=updates"


def render_project_update_notification(
    *,
    to: str,
    actor_name: str,
    project_id: str,
    project_name: str,
    health: str,
    workspace_slug: str,
    body: str = "",
    accent: str | None = None,
    report: Sequence[str] = (),
    unsubscribe_links: Sequence[EmailLink] = (),
) -> EmailMessage:
    """Render the email for one project update notification.

    The subject is `[Project] Name`, so every update on one project threads
    together in a mail client the way an issue's notifications do. `report` is
    the update's progress report, listed as plain lines under the excerpt.
    """
    actor = actor_name.strip() or "Someone"
    title = project_name.strip() or "Untitled project"
    health_label = _HEALTH_LABELS.get(health, "updated").lower()
    trimmed = excerpt(body)

    blocks: list[EmailBlock] = [
        Heading(title),
        Paragraph(f"{actor} posted a project update."),
        Paragraph(f"{title} is {health_label}."),
    ]
    if trimmed:
        blocks.append(Quote(trimmed))
    if report:
        blocks.append(BulletList(tuple(ListItem(line) for line in report)))
    blocks.append(Button("Open project updates", project_url(workspace_slug, project_id, project_name), show_url=True))
    return render(
        to=to,
        subject=f"[Project] {title}",
        preheader=f"{actor} posted a project update. {title} is {health_label}.",
        blocks=blocks,
        footer_note=_PROJECT_REASON.format(product=settings.PROJECT_NAME),
        footer_links=(*unsubscribe_links, *_settings_link(workspace_slug)),
        headers=list_unsubscribe_headers(unsubscribe_links),
        tags={"purpose": "notification", "kind": "project_update"},
        accent=accent,
    )


VIEW_PROJECT_ADDED = "view_project_added"


def project_page_url(workspace_slug: str, project_id: str, project_name: str = "") -> str:
    """The SPA link to one project's overview, or to the workspace list when the slug is gone."""
    if not workspace_slug:
        return f"{settings.frontend_base_url}/workspaces"
    return project_web_url(workspace_slug, project_id, project_name)


def render_view_project_added_notification(
    *,
    to: str,
    project_id: str,
    project_name: str,
    workspace_slug: str,
    accent: str | None = None,
    unsubscribe_links: Sequence[EmailLink] = (),
) -> EmailMessage:
    """Render the email a project view's subscriber gets when a project enters the view.

    The subject is `[Project] Name`, so it threads with the project's other mail.
    """
    title = project_name.strip() or "Untitled project"
    line = _HEADLINES[VIEW_PROJECT_ADDED]
    return render(
        to=to,
        subject=f"[Project] {title}",
        preheader=f"{title}: {line}",
        blocks=[
            Heading(title),
            Paragraph(line),
            Button("Open project", project_page_url(workspace_slug, project_id, project_name), show_url=True),
        ],
        footer_note=_VIEW_PROJECT_REASON.format(product=settings.PROJECT_NAME),
        footer_links=(*unsubscribe_links, *_settings_link(workspace_slug)),
        headers=list_unsubscribe_headers(unsubscribe_links),
        tags={"purpose": "notification", "kind": VIEW_PROJECT_ADDED},
        accent=accent,
    )


PROJECT_LEAD_ASSIGNED = "project_lead_assigned"
PROJECT_MEMBER_ADDED = "project_member_added"
INITIATIVE_OWNER_ASSIGNED = "initiative_owner_assigned"

PROJECT_ROLE_KINDS: frozenset[str] = frozenset({PROJECT_LEAD_ASSIGNED, PROJECT_MEMBER_ADDED})
"""The kinds telling a person they were handed a project, linked to its overview."""

_PROJECT_ROLE_REASON = (
    "You are receiving this because someone made you this project's lead or added you to its members. "
    "Turn these off in your {product} notification settings."
)
_INITIATIVE_ROLE_REASON = (
    "You are receiving this because someone made you this initiative's owner. "
    "Turn these off in your {product} notification settings."
)


def render_project_role_notification(
    *,
    kind: str,
    to: str,
    actor_name: str,
    project_id: str,
    project_name: str,
    workspace_slug: str,
    accent: str | None = None,
    unsubscribe_links: Sequence[EmailLink] = (),
) -> EmailMessage:
    """Render the email a person gets when someone else makes them a project's lead or adds them to its members.

    The subject is `[Project] Name`, so it threads with the project's other mail.
    """
    title = project_name.strip() or "Untitled project"
    actor = actor_name.strip() or "Someone"
    line = Template(_HEADLINES[kind]).substitute(actor=actor)
    return render(
        to=to,
        subject=f"[Project] {title}",
        preheader=f"{title}: {line}",
        blocks=[
            Heading(title),
            Paragraph(line),
            Button("Open project", project_page_url(workspace_slug, project_id, project_name), show_url=True),
        ],
        footer_note=_PROJECT_ROLE_REASON.format(product=settings.PROJECT_NAME),
        footer_links=(*unsubscribe_links, *_settings_link(workspace_slug)),
        headers=list_unsubscribe_headers(unsubscribe_links),
        tags={"purpose": "notification", "kind": kind},
        accent=accent,
    )


PROJECT_UPDATE_DUE = "project_update_due"

_DUE_REASON = (
    "You are receiving this because you lead this project. Change its update cadence in the project, "
    "or turn these off in your {product} notification settings."
)


def _project_due_line(due_state: str) -> str:
    """The sentence a project reminder says, by whether the update is due or overdue."""
    if due_state == "overdue":
        return "A project update is overdue."
    return "A project update is due."


def render_project_update_due_notification(
    *,
    to: str,
    project_id: str,
    project_name: str,
    workspace_slug: str,
    due_state: str = "due",
    accent: str | None = None,
    unsubscribe_links: Sequence[EmailLink] = (),
) -> EmailMessage:
    """Render the reminder a project lead gets when the project's update comes due or goes overdue.

    The subject is `[Project] Name`, so the reminder threads with the project's
    update notifications.
    """
    title = project_name.strip() or "Untitled project"
    line = _project_due_line(due_state)
    return render(
        to=to,
        subject=f"[Project] {title}",
        preheader=f"{line[:-1]} for {title}.",
        blocks=[
            Heading(title),
            Paragraph(line),
            Button(
                f"Write an update for {title}", project_url(workspace_slug, project_id, project_name), show_url=True
            ),
        ],
        footer_note=_DUE_REASON.format(product=settings.PROJECT_NAME),
        footer_links=(*unsubscribe_links, *_settings_link(workspace_slug)),
        headers=list_unsubscribe_headers(unsubscribe_links),
        tags={"purpose": "notification", "kind": PROJECT_UPDATE_DUE},
        accent=accent,
    )


INITIATIVE_UPDATE_DUE = "initiative_update_due"

_INITIATIVE_DUE_REASON = (
    "You are receiving this because you own this initiative. Change its update cadence in the initiative, "
    "or turn these off in your {product} notification settings."
)


def initiative_url(workspace_slug: str, initiative_id: str, initiative_name: str = "") -> str:
    """The SPA link to one initiative's updates, or to the workspace list when the slug is gone."""
    if not workspace_slug:
        return f"{settings.frontend_base_url}/workspaces"
    return f"{initiative_web_url(workspace_slug, initiative_id, initiative_name)}?tab=updates"


def initiative_page_url(workspace_slug: str, initiative_id: str, initiative_name: str = "") -> str:
    """The SPA link to one initiative's overview, or to the workspace list when the slug is gone."""
    if not workspace_slug:
        return f"{settings.frontend_base_url}/workspaces"
    return initiative_web_url(workspace_slug, initiative_id, initiative_name)


def render_initiative_owner_notification(
    *,
    to: str,
    actor_name: str,
    initiative_id: str,
    initiative_name: str,
    workspace_slug: str,
    accent: str | None = None,
    unsubscribe_links: Sequence[EmailLink] = (),
) -> EmailMessage:
    """Render the email a person gets when someone else makes them an initiative's owner.

    The subject is `[Initiative] Name`, so it threads with the initiative's reminders.
    """
    title = initiative_name.strip() or "Untitled initiative"
    actor = actor_name.strip() or "Someone"
    line = Template(_HEADLINES[INITIATIVE_OWNER_ASSIGNED]).substitute(actor=actor)
    return render(
        to=to,
        subject=f"[Initiative] {title}",
        preheader=f"{title}: {line}",
        blocks=[
            Heading(title),
            Paragraph(line),
            Button(
                "Open initiative",
                initiative_page_url(workspace_slug, initiative_id, initiative_name),
                show_url=True,
            ),
        ],
        footer_note=_INITIATIVE_ROLE_REASON.format(product=settings.PROJECT_NAME),
        footer_links=(*unsubscribe_links, *_settings_link(workspace_slug)),
        headers=list_unsubscribe_headers(unsubscribe_links),
        tags={"purpose": "notification", "kind": INITIATIVE_OWNER_ASSIGNED},
        accent=accent,
    )


def _initiative_due_line(due_state: str) -> str:
    """The sentence an initiative reminder says, by whether the update is due or overdue."""
    if due_state == "overdue":
        return "An initiative update is overdue."
    return "An initiative update is due."


def render_initiative_update_due_notification(
    *,
    to: str,
    initiative_id: str,
    initiative_name: str,
    due_state: str,
    workspace_slug: str,
    accent: str | None = None,
    unsubscribe_links: Sequence[EmailLink] = (),
) -> EmailMessage:
    """Render the reminder an initiative owner gets when the initiative's update comes due or goes overdue.

    The subject is `[Initiative] Name`, so both reminders for one initiative
    thread together in a mail client.
    """
    title = initiative_name.strip() or "Untitled initiative"
    line = _initiative_due_line(due_state)
    return render(
        to=to,
        subject=f"[Initiative] {title}",
        preheader=f"{line[:-1]} for {title}.",
        blocks=[
            Heading(title),
            Paragraph(line),
            Button(
                f"Write an update for {title}",
                initiative_url(workspace_slug, initiative_id, initiative_name),
                show_url=True,
            ),
        ],
        footer_note=_INITIATIVE_DUE_REASON.format(product=settings.PROJECT_NAME),
        footer_links=(*unsubscribe_links, *_settings_link(workspace_slug)),
        headers=list_unsubscribe_headers(unsubscribe_links),
        tags={"purpose": "notification", "kind": INITIATIVE_UPDATE_DUE},
        accent=accent,
    )


DIGEST_LINE_LIMIT = 50
"""How many notifications one digest lists before it points at the inbox for the rest.

A bulk edit can put hundreds of lines into one window, and an email that long is
read by nobody; the inbox holds every one of them anyway.
"""


def _entry_line(entry: DigestEntry) -> str:
    """The one sentence a digest says about one notification."""
    if entry.kind == PROJECT_UPDATE_DUE:
        return _project_due_line(entry.due_state)
    if entry.kind == INITIATIVE_UPDATE_DUE:
        return _initiative_due_line(entry.due_state)
    if entry.kind == STANDUP_DIGEST:
        return f"The standup for {_standup_day_label(entry.standup_date)} is ready."
    actor = entry.actor_name.strip() or "Someone"
    if entry.kind == "project_update":
        health = _HEALTH_LABELS.get(entry.health, "updated").lower()
        return f"{actor} posted a project update. The project is {health}."
    template = _HEADLINES.get(entry.headline_key or entry.kind, "$actor updated this issue.")
    return Template(template).substitute(actor=actor)


PROJECT_KINDS: frozenset[str] = frozenset(
    {"project_update", PROJECT_UPDATE_DUE, VIEW_PROJECT_ADDED, *PROJECT_ROLE_KINDS}
)
"""The kinds about a project rather than an issue, grouped and linked under the project."""

INITIATIVE_KINDS: frozenset[str] = frozenset({INITIATIVE_UPDATE_DUE, INITIATIVE_OWNER_ASSIGNED})
"""The kinds about an initiative, grouped and linked under the initiative."""


def _entry_group(entry: DigestEntry, workspace_slug: str) -> tuple[str, str, str]:
    """The group one entry is listed under: its grouping key, its label and its link."""
    if entry.kind in PROJECT_KINDS:
        name = entry.project_name.strip() or "Untitled project"
        link = project_page_url if entry.kind in (VIEW_PROJECT_ADDED, *PROJECT_ROLE_KINDS) else project_url
        return (
            f"project#{entry.project_id}",
            f"Project: {name}",
            link(workspace_slug, entry.project_id, entry.project_name),
        )
    if entry.kind in INITIATIVE_KINDS:
        name = entry.initiative_name.strip() or "Untitled initiative"
        link = initiative_page_url if entry.kind == INITIATIVE_OWNER_ASSIGNED else initiative_url
        return (
            f"initiative#{entry.initiative_id}",
            f"Initiative: {name}",
            link(workspace_slug, entry.initiative_id, entry.initiative_name),
        )
    if entry.kind == STANDUP_DIGEST:
        return (
            f"standup#{entry.team_id}#{entry.standup_date}",
            f"Standup: {entry.issue_title.strip() or entry.issue_key}",
            standup_url(workspace_slug, entry.issue_key, entry.standup_date),
        )
    title = entry.issue_title.strip() or "Untitled issue"
    label = f"{entry.issue_key} {title}" if entry.issue_key else title
    return f"issue#{entry.issue_id or entry.issue_key}", label, issue_url(workspace_slug, entry.issue_key)


def render_single(
    entry: DigestEntry,
    *,
    to: str,
    workspace_slug: str,
    accent: str | None = None,
    replyable: bool = False,
    unsubscribe_links: Sequence[EmailLink] = (),
) -> EmailMessage:
    """Render a window holding one notification as that notification's own email.

    A quiet window reads exactly as it did before digests, which keeps the
    per-issue subject a mail client threads by. `replyable` is passed on to an
    issue notification sent with a reply address. `unsubscribe_links` lead the
    footer, ahead of the settings link, on whichever email it renders as.
    """
    if entry.kind == PROJECT_UPDATE_DUE:
        return render_project_update_due_notification(
            to=to,
            project_id=entry.project_id,
            project_name=entry.project_name,
            workspace_slug=workspace_slug,
            due_state=entry.due_state,
            accent=accent,
            unsubscribe_links=unsubscribe_links,
        )
    if entry.kind == INITIATIVE_UPDATE_DUE:
        return render_initiative_update_due_notification(
            to=to,
            initiative_id=entry.initiative_id,
            initiative_name=entry.initiative_name,
            due_state=entry.due_state,
            workspace_slug=workspace_slug,
            accent=accent,
            unsubscribe_links=unsubscribe_links,
        )
    if entry.kind in PROJECT_ROLE_KINDS:
        return render_project_role_notification(
            kind=entry.kind,
            to=to,
            actor_name=entry.actor_name,
            project_id=entry.project_id,
            project_name=entry.project_name,
            workspace_slug=workspace_slug,
            accent=accent,
            unsubscribe_links=unsubscribe_links,
        )
    if entry.kind == INITIATIVE_OWNER_ASSIGNED:
        return render_initiative_owner_notification(
            to=to,
            actor_name=entry.actor_name,
            initiative_id=entry.initiative_id,
            initiative_name=entry.initiative_name,
            workspace_slug=workspace_slug,
            accent=accent,
            unsubscribe_links=unsubscribe_links,
        )
    if entry.kind == VIEW_PROJECT_ADDED:
        return render_view_project_added_notification(
            to=to,
            project_id=entry.project_id,
            project_name=entry.project_name,
            workspace_slug=workspace_slug,
            accent=accent,
            unsubscribe_links=unsubscribe_links,
        )
    if entry.kind == "project_update":
        return render_project_update_notification(
            to=to,
            actor_name=entry.actor_name,
            project_id=entry.project_id,
            project_name=entry.project_name,
            health=entry.health,
            workspace_slug=workspace_slug,
            body=entry.excerpt,
            accent=accent,
            unsubscribe_links=unsubscribe_links,
            report=entry.report,
        )
    if entry.kind == STANDUP_DIGEST:
        return render_standup_ready(
            entry, to=to, workspace_slug=workspace_slug, accent=accent, unsubscribe_links=unsubscribe_links
        )
    return render_notification(
        kind=entry.kind,
        to=to,
        actor_name=entry.actor_name,
        issue_key=entry.issue_key,
        issue_title=entry.issue_title,
        workspace_slug=workspace_slug,
        comment_excerpt=entry.excerpt,
        headline_key=entry.headline_key,
        accent=accent,
        replyable=replyable,
        unsubscribe_links=unsubscribe_links,
    )


def render_digest(
    entries: Sequence[DigestEntry],
    *,
    to: str,
    workspace_slug: str,
    accent: str | None = None,
    replyable: bool = False,
    unsubscribe_links: Sequence[EmailLink] = (),
) -> EmailMessage:
    """Render one window's notifications as one email, grouped by issue, project or initiative.

    One notification renders as its own email. More are grouped under the issue
    or project they are about, in the order they happened, and the subject is the
    one issue's own when they are all about the same one, so a burst on one issue
    still threads with its earlier mail. `replyable` is passed on to a lone
    notification, since only that email carries a reply address.
    """
    if len(entries) == 1:
        return render_single(
            entries[0],
            to=to,
            workspace_slug=workspace_slug,
            accent=accent,
            replyable=replyable,
            unsubscribe_links=unsubscribe_links,
        )

    ordered = sorted(entries, key=lambda entry: (entry.created_at, entry.notification_id))
    listed = ordered[:DIGEST_LINE_LIMIT]
    groups: dict[str, tuple[str, str, list[DigestEntry]]] = {}
    for entry in listed:
        key, label, link = _entry_group(entry, workspace_slug)
        groups.setdefault(key, (label, link, []))[2].append(entry)

    subjects = {_entry_group(entry, workspace_slug)[0] for entry in ordered}
    if len(subjects) == 1 and ordered[0].kind not in (
        *PROJECT_KINDS,
        *INITIATIVE_KINDS,
        STANDUP_DIGEST,
    ):
        title = ordered[0].issue_title.strip() or "Untitled issue"
        subject = f"[{ordered[0].issue_key}] {title}" if ordered[0].issue_key else title
    else:
        subject = f"{len(ordered)} new notifications in {settings.PROJECT_NAME}"
    headline = f"You have {len(ordered)} new notifications."

    blocks: list[EmailBlock] = [Heading(headline)]
    for label, link, members in groups.values():
        blocks.append(Paragraph(EmailLink(label, link)))
        blocks.append(BulletList(tuple(ListItem(_entry_line(entry), excerpt(entry.excerpt)) for entry in members)))

    hidden = len(ordered) - len(listed)
    if hidden:
        blocks.append(Paragraph(f"And {hidden} more in your inbox."))
    blocks.append(Button("Open your inbox", _inbox_url(workspace_slug)))
    return render(
        to=to,
        subject=subject,
        preheader=headline,
        blocks=blocks,
        footer_note=_DIGEST_REASON.format(product=settings.PROJECT_NAME),
        footer_links=(*unsubscribe_links, *_settings_link(workspace_slug)),
        headers=list_unsubscribe_headers(unsubscribe_links),
        tags={"purpose": "notification", "kind": "digest"},
        accent=accent,
    )


def _inbox_url(workspace_slug: str) -> str:
    """The SPA inbox of one workspace, or the workspace list when the slug is gone."""
    base = settings.frontend_base_url
    if not workspace_slug:
        return f"{base}/workspaces"
    return f"{base}/w/{quote(workspace_slug, safe='')}/inbox"


STANDUP_DIGEST = "standup_digest"

STANDUP_PERSON_LINE_LIMIT = 12
"""How many lines one person's part of a standup email lists before pointing at the page."""

_STANDUP_REASON = (
    "You are receiving this because you are a member of this team and it has a standup schedule. "
    "Turn these off in your {product} notification settings."
)


def standup_url(workspace_slug: str, team_key: str, day: str) -> str:
    """The SPA link to one team's standup page on one date, or to the workspace list when the slug is gone."""
    base = settings.frontend_base_url
    if not workspace_slug:
        return f"{base}/workspaces"
    slug = quote(workspace_slug, safe="")
    return f"{base}/w/{slug}/team/{quote(team_key, safe='')}/standup?date={quote(day, safe='')}"


def _issue_label(line: StandupItem) -> str:
    """One issue line as its key and title."""
    title = line.title.strip() or "Untitled issue"
    return f"{line.key} {title}" if line.key else title


def _standup_lines(person: StandupPerson) -> list[ListItem]:
    """Every line one person's part of a standup email says, in the page's order."""
    lines: list[ListItem] = []
    if person.note:
        lines.append(ListItem("Note", excerpt(person.note)))
    lines.extend(ListItem(f"Completed {_issue_label(line)}") for line in person.completed)
    lines.extend(ListItem(f"Started {_issue_label(line)}") for line in person.started)
    for line in person.commented:
        times = f" ({line.count} comments)" if line.count > 1 else ""
        lines.append(ListItem(f"Commented on {_issue_label(line)}{times}"))
    for update in person.project_updates:
        health = _HEALTH_LABELS.get(update.health, "updated").lower()
        name = update.project_name.strip() or "Untitled project"
        lines.append(ListItem(f"Posted an update on {name}, {health}", excerpt(update.body)))
    lines.extend(ListItem(f"Blocked: {_issue_label(line)}") for line in person.blocked)
    lines.extend(ListItem(f"Overdue: {_issue_label(line)}, due {line.due_date}") for line in person.overdue)
    lines.extend(ListItem(f"Due soon: {_issue_label(line)}, due {line.due_date}") for line in person.due_soon)
    return lines


def _standup_day_label(day: str) -> str:
    """A digest date as a weekday and day, such as Wednesday, October 7."""
    parsed = date.fromisoformat(day)
    return f"{parsed.strftime('%A, %B')} {parsed.day}"


def render_standup_digest(
    digest: StandupDigest,
    *,
    to: str,
    workspace_slug: str,
    accent: str | None = None,
    unsubscribe_links: Sequence[EmailLink] = (),
) -> EmailMessage:
    """Render one team's standup digest as one email, a section per person with something in it.

    The subject is `[KEY] Standup for <day>`, so a team's digests sort together in
    a mail client. Long sections are cut and point at the standup page, which
    always holds the whole digest.
    """
    label = _standup_day_label(digest.date)
    team = digest.team_name.strip() or digest.team_key
    link = standup_url(workspace_slug, digest.team_key, digest.date)
    people = [person for person in digest.people if not person.is_empty]
    headline = f"{team} standup for {label}."
    blocks: list[EmailBlock] = [Heading(f"{team} standup"), Paragraph(f"What the team did up to {label}.")]
    for person in people:
        lines = _standup_lines(person)
        blocks.append(Paragraph(person.display_name.strip() or "Someone"))
        blocks.append(BulletList(tuple(lines[:STANDUP_PERSON_LINE_LIMIT])))
        hidden = len(lines) - STANDUP_PERSON_LINE_LIMIT
        if hidden > 0:
            blocks.append(Paragraph(f"And {hidden} more on the standup page.", muted=True))
    blocks.append(Button("Open the standup", link, show_url=True))
    return render(
        to=to,
        subject=f"[{digest.team_key}] Standup for {label}",
        preheader=headline,
        blocks=blocks,
        footer_note=_STANDUP_REASON.format(product=settings.PROJECT_NAME),
        footer_links=(*unsubscribe_links, *_settings_link(workspace_slug)),
        headers=list_unsubscribe_headers(unsubscribe_links),
        tags={"purpose": "notification", "kind": STANDUP_DIGEST},
        accent=accent,
    )


def render_standup_ready(
    entry: DigestEntry,
    *,
    to: str,
    workspace_slug: str,
    accent: str | None = None,
    unsubscribe_links: Sequence[EmailLink] = (),
) -> EmailMessage:
    """Render the short email that stands in for a standup digest the provider turned away at first.

    It keeps the digest's own subject and links to the standup page, which holds the
    whole of it.
    """
    label = _standup_day_label(entry.standup_date)
    team = entry.issue_title.strip() or entry.issue_key
    return render(
        to=to,
        subject=f"[{entry.issue_key}] Standup for {label}",
        preheader=f"{team} standup for {label}.",
        blocks=[
            Heading(f"{team} standup"),
            Paragraph(_entry_line(entry)),
            Button("Open the standup", standup_url(workspace_slug, entry.issue_key, entry.standup_date), show_url=True),
        ],
        footer_note=_STANDUP_REASON.format(product=settings.PROJECT_NAME),
        footer_links=(*unsubscribe_links, *_settings_link(workspace_slug)),
        headers=list_unsubscribe_headers(unsubscribe_links),
        tags={"purpose": "notification", "kind": STANDUP_DIGEST},
        accent=accent,
    )


PULSE_DIGEST = "pulse_digest"

PULSE_DIGEST_LINE_LIMIT = 20
"""How many entries a Pulse digest lists before pointing at the Pulse page."""

_PULSE_REASON = (
    "You are receiving this because you turned on the Pulse digest for the projects and initiatives you follow. "
    "Turn it off in your {product} notification settings."
)


def pulse_url(workspace_slug: str) -> str:
    """The SPA link to one workspace's Pulse, or to the workspace list when the slug is gone."""
    base = settings.frontend_base_url
    if not workspace_slug:
        return f"{base}/workspaces"
    return f"{base}/w/{quote(workspace_slug, safe='')}/pulse"


def pulse_line(
    *,
    event_type: str,
    actor_name: str,
    project_name: str,
    initiative_name: str,
    milestone_name: str,
    health: str,
    body: str,
) -> ListItem:
    """One Pulse entry as one line of the digest, with the update's excerpt beneath it."""
    actor = actor_name.strip() or "Someone"
    project = project_name.strip() or "Untitled project"
    initiative = initiative_name.strip() or "Untitled initiative"
    health_label = _HEALTH_LABELS.get(health, "updated").lower()
    if event_type == "project_update":
        return ListItem(f"{actor} posted an update on {project}, {health_label}", excerpt(body))
    if event_type == "initiative_update":
        return ListItem(f"{actor} posted an update on {initiative}, {health_label}", excerpt(body))
    if event_type == "project_health":
        return ListItem(f"{actor} marked {project} {health_label}")
    if event_type == "initiative_health":
        return ListItem(f"{actor} marked {initiative} {health_label}")
    milestone = milestone_name.strip() or "A milestone"
    return ListItem(f"{milestone} in {project} is complete")


def render_pulse_digest(
    lines: Sequence[ListItem],
    *,
    total: int,
    cadence: str,
    to: str,
    workspace_name: str,
    workspace_slug: str,
    accent: str | None = None,
    unsubscribe_links: Sequence[EmailLink] = (),
) -> EmailMessage:
    """Render one person's Pulse digest: what changed in what they follow since the last one.

    The subject names the workspace, so each workspace's digest threads apart.
    Past `PULSE_DIGEST_LINE_LIMIT` entries it points at the Pulse page, which
    always holds the whole feed.
    """
    workspace = workspace_name.strip() or "your workspace"
    period = "week" if cadence == "weekly" else "day"
    label = "Weekly" if cadence == "weekly" else "Daily"
    count = "1 update" if total == 1 else f"{total} updates"
    blocks: list[EmailBlock] = [
        Heading(f"{label} Pulse for {workspace}"),
        Paragraph(f"{count} from the projects and initiatives you follow this past {period}."),
        BulletList(tuple(lines[:PULSE_DIGEST_LINE_LIMIT])),
    ]
    hidden = total - min(len(lines), PULSE_DIGEST_LINE_LIMIT)
    if hidden > 0:
        blocks.append(Paragraph(f"And {hidden} more in Pulse.", muted=True))
    blocks.append(Button("Open Pulse", pulse_url(workspace_slug), show_url=True))
    return render(
        to=to,
        subject=f"{label} Pulse for {workspace}",
        preheader=f"{count} from the projects and initiatives you follow.",
        blocks=blocks,
        footer_note=_PULSE_REASON.format(product=settings.PROJECT_NAME),
        footer_links=(*unsubscribe_links, *_settings_link(workspace_slug)),
        headers=list_unsubscribe_headers(unsubscribe_links),
        tags={"purpose": "notification", "kind": PULSE_DIGEST},
        accent=accent,
    )

"""The notification digest flush: one email per recipient per five minute window.

The notify consumer writes inbox rows at once and holds their emails as digest
entries. An EventBridge Scheduler schedule invokes the notify consumer every
minute with one synthetic record, the consumer route hands it here, and every
window that closed at least `FLUSH_GRACE` ago is claimed, rendered and mailed.

Claiming leases the window's due marker, so two overlapping flushes never mail one
window twice, and the marker is deleted only after the send, so a flush Lambda kills
part way, or one that fails, is retried once the lease runs out. Each try waits longer
than the last, a waiting window never holds up the ones behind it, and one out of
attempts is set aside with an error logged. What was mailed is recorded before any of it
is cleaned up, so a failed cleanup is finished later without mailing it again. A flush
starts no window once its time is spent, so a kill between a send and that record, the
one way a window could be mailed again, takes a single window outlasting the reserve. A
window the provider turned away for now is a failed one too, while a message it may have
taken is never sent again. The recipient's email preference and team visibility are
checked again here, so switching email off or losing access during the window is
honoured, and so is each entry's inbox row: one read, archived or deleted before the
flush is dropped from the email, and a window with nothing left sends nothing, as in
Linear.

A person who chose immediate email skips the window: `send_immediately` mails
each notification on its own as it is written, and only one the provider turned away
for now waits for a window.

A person who paused notifications or is outside their working hours has their
emails held instead, whichever format they chose. Every flush re-reads each held
person, and once they may be reached again their held entries go out as one
digest, so resuming early is honoured on the next run.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping

from webbpulse.email_layout import EmailLink
from webbpulse.identity.email import EmailMessage

from app.common.api.dependencies.repositories import Repositories
from app.common.db.dynamo.leased_markers import MAX_ATTEMPTS
from app.common.db.dynamo.notify_digests import DigestEntry, DigestStore, DueDigest
from app.common.email import DeliveryOutcome, attempt_delivery, with_reply_to
from app.common.email_replies import mint_reply_address
from app.common.email_unsubscribe import unsubscribe_links
from app.common.notification_pause import held_until
from app.common.stream_deadline import Expiring, current_deadline
from app.domains.views.email import render_digest

_log = logging.getLogger(__name__)

NOTIFY_DIGEST_SOURCE = "standupless.notify-digest"
"""The `eventSource` the flush schedule's synthetic record carries."""

FLUSH_GRACE = timedelta(seconds=30)
"""How long after a window closes before it is flushed.

Covers an entry whose window was read off the clock just before it closed and
written just after, so it lands in the email rather than in a second one.
"""

FLUSH_BATCH = 50
"""The most windows one flush mails, so a backlog never runs a flush past its timeout.

Whatever is left is the oldest work for the next run a minute later.
"""


class DigestRefusedForNow(Exception):
    """The provider did not take a window's email and may take it on a later try."""


def is_digest_flush(record: Mapping[str, Any]) -> bool:
    """Whether one record is the flush schedule's trigger rather than a stream record."""
    return str(record.get("eventSource", "")) == NOTIFY_DIGEST_SOURCE


@dataclass
class FlushSummary:
    """What one flush did, for the log line and the tests."""

    windows: int = 0
    sent: int = 0
    skipped: int = 0
    failed: int = 0
    deferred: int = 0


def still_unhandled(repositories: Repositories, entry: DigestEntry) -> bool:
    """Whether the inbox row behind one held entry is still there and, when it was held unread, still unread."""
    if entry.unread_when_held is None:
        return True
    row = repositories.inbox.get(entry.workspace_id, entry.recipient_id, entry.notification_id)
    if row is None:
        return False
    return row.unread_at is not None or not entry.unread_when_held


def _compose(
    repositories: Repositories,
    workspace_id: str,
    recipient_id: str,
    entries: list[DigestEntry],
    *,
    check_inbox: bool = True,
) -> EmailMessage | None:
    """The one email some held entries become, or `None` when nothing in them should still be mailed.

    `check_inbox` drops entries whose inbox row was handled since; an immediate
    send skips it, because its row was written a moment ago.
    """
    from app.domains.views.consumers.notify import can_receive

    if not entries:
        return None
    recipient = repositories.users.get(recipient_id)
    if recipient is None or recipient.disabled:
        return None
    workspace = repositories.workspaces.get(workspace_id)
    if workspace is None:
        return None

    visible_teams: dict[str, bool] = {}
    kept: list[DigestEntry] = []
    for entry in entries:
        if not recipient.wants_notification(entry.kind, "email"):
            continue
        if entry.team_id not in visible_teams:
            visible_teams[entry.team_id] = can_receive(repositories, workspace_id, entry.team_id, recipient_id)
        if not visible_teams[entry.team_id]:
            continue
        if check_inbox and not still_unhandled(repositories, entry):
            continue
        kept.append(entry)
    if not kept:
        return None
    footer = footer_unsubscribe_links(workspace_id, recipient_id, kept)
    if len(kept) == 1 and replyable(kept[0]):
        entry = kept[0]
        reply_to = mint_reply_address(
            repositories.inbox.email_replies,
            workspace_id=workspace_id,
            issue_id=entry.issue_id,
            user_id=recipient_id,
            comment_id=entry.comment_id,
        )
        message = render_digest(
            kept,
            to=str(recipient.email),
            workspace_slug=workspace.slug,
            accent=workspace.accent_color,
            replyable=bool(reply_to),
            unsubscribe_links=footer,
        )
        return with_reply_to(message, reply_to)
    return render_digest(
        kept,
        to=str(recipient.email),
        workspace_slug=workspace.slug,
        accent=workspace.accent_color,
        unsubscribe_links=footer,
    )


def footer_unsubscribe_links(workspace_id: str, recipient_id: str, kept: list[DigestEntry]) -> tuple[EmailLink, ...]:
    """The unsubscribe links one window's email carries in its footer.

    The issue or project link appears only when every entry is about that one
    issue or project, and the kind link only when every entry is one kind, so a
    link in a mixed digest never stops mail the reader did not see an example of.
    """
    issues = {entry.issue_id for entry in kept}
    projects = {entry.project_id for entry in kept}
    issue_id = next(iter(issues)) if len(issues) == 1 else ""
    project_id = next(iter(projects)) if len(projects) == 1 else ""
    return unsubscribe_links(
        user_id=recipient_id,
        workspace_id=workspace_id,
        kinds=[entry.kind for entry in kept],
        issue_id=issue_id,
        issue_key=kept[0].issue_key if issue_id else "",
        project_id=project_id,
    )


UNREPLYABLE_KINDS = frozenset(
    {
        "project_update",
        "project_update_comment",
        "project_update_due",
        "initiative_update_due",
        "project_lead_assigned",
        "project_member_added",
        "initiative_owner_assigned",
        "document_comment",
        "standup_digest",
    }
)
"""Kinds whose email is not about one issue, so a reply to it has nowhere to post."""


def replyable(entry: DigestEntry) -> bool:
    """Whether one held notification is about a single issue a reply can comment on."""
    return bool(entry.issue_id) and entry.kind not in UNREPLYABLE_KINDS


def _send(message: EmailMessage | None) -> DeliveryOutcome:
    """Hand one composed email to SES, answering what became of it, `dropped` when there was none to send."""
    if message is None:
        return "dropped"
    kind = message.tags.get("kind", "digest") if message.tags else "digest"
    return attempt_delivery(message, event=f"views.notify.email.{kind}")


def send_immediately(repositories: Repositories, entry: DigestEntry) -> bool:
    """Mail one notification on its own now, for a person who chose immediate email, answering whether it went.

    One the provider turned away for now joins the person's open digest window, whose
    flush tries it again with the digest's own waits and limit.
    """
    outcome = _send(_compose(repositories, entry.workspace_id, entry.recipient_id, [entry], check_inbox=False))
    if outcome == "refused_for_now":
        repositories.inbox.digests.add(entry)
    return outcome == "sent"


def give_up(store: DigestStore, due: DueDigest, now: datetime) -> None:
    """Set aside a window that is out of attempts, and log it for someone to look into.

    Shared with the chat digest. The log names the workspace and never the recipient.
    """
    if store.set_aside(due, now):
        _log.error(
            "A notification digest kept failing and was set aside.",
            extra={
                "event": "views.notify.digest_set_aside",
                "workspace_id": due.workspace_id,
                "attempts": due.attempts,
            },
        )


def flush_window(repositories: Repositories, due: DueDigest, now: datetime | None = None) -> bool:
    """Claim, mail and clear one due window, answering whether an email was handed to SES.

    A window another flush already claimed is left alone. One that fails keeps its
    claim, so it is tried again when that runs out, and is set aside once it is out of
    attempts. An entry that arrives late re-opens the marker and is mailed on its own
    rather than repeating what already went.

    Raises:
        DigestRefusedForNow: When the provider turned the email away for now. Nothing is
            settled, so the window is tried again like any other that fails.
    """
    moment = now or datetime.now(timezone.utc)
    store = repositories.inbox.digests
    if due.attempts >= MAX_ATTEMPTS:
        give_up(store, due, moment)
        return False
    if not store.claim(due, moment):
        return False
    entries = store.entries(due)
    outcome = _send(_compose(repositories, due.workspace_id, due.recipient_id, entries))
    if outcome == "refused_for_now":
        raise DigestRefusedForNow("The email provider turned the digest away for now.")
    store.settle(due, entries, moment)
    return outcome == "sent"


def released(repositories: Repositories, now: datetime) -> list[DueDigest]:
    """The held windows whose people may be reached again at `now`, at most `FLUSH_BATCH` of them.

    The people are read in one batch. Someone whose row is gone is released too,
    so the compose step drops their entries rather than leaving them held.
    """
    held = repositories.inbox.digests.held(now)
    if not held:
        return []
    people = repositories.users.get_many(sorted({due.recipient_id for due in held}))
    ready = [due for due in held if (person := people.get(due.recipient_id)) is None or held_until(person, now) is None]
    return ready[:FLUSH_BATCH]


def flush_due(
    repositories: Repositories, now: datetime | None = None, *, deadline: Expiring | None = None
) -> FlushSummary:
    """Mail every window that closed at least `FLUSH_GRACE` before `now`, oldest first, then every released hold.

    One window failing is logged and skipped, so it never holds up the rest. Windows
    left when `deadline` expires are counted as deferred and keep their markers.
    """
    budget = deadline or current_deadline()
    moment = now or datetime.now(timezone.utc)
    summary = FlushSummary()
    windows = repositories.inbox.digests.due(moment - FLUSH_GRACE, limit=FLUSH_BATCH, now=moment)
    for due in [*windows, *released(repositories, moment)]:
        summary.windows += 1
        if budget.expired():
            summary.deferred += 1
            continue
        try:
            if flush_window(repositories, due, moment):
                summary.sent += 1
            else:
                summary.skipped += 1
        except Exception:
            summary.failed += 1
            _log.exception(
                "A notification digest failed to flush.",
                extra={"event": "views.notify.digest_failed", "workspace_id": due.workspace_id},
            )
    if summary.windows:
        _log.info(
            "Flushed notification digests.",
            extra={
                "event": "views.notify.digest",
                "windows": summary.windows,
                "sent": summary.sent,
                "skipped": summary.skipped,
                "failed": summary.failed,
                "deferred": summary.deferred,
            },
        )
    return summary

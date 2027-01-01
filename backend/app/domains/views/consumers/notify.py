"""The notify consumer: turns issue, comment, subscription, project update, reaction and link records into inbox rows.

It reads six streams on one route, the `issues` table's, the `comments` table's,
the `subscriptions` table's, filtered to inserted rows one member made for
another, the `planning` table's, filtered to inserted project updates and
replies on them and to written projects and initiatives, the `reactions` table's, filtered to new reactions on
comments, and the `relations` table's, filtered to blocking links added or
removed by a person, and tells them apart by `eventSourceARN` rather than by
guessing from the attributes present, because a filtered record carries no
marker of its own.

A project has no subscriptions of its own, so a project update reaches the
project's lead and members, never its author. A reply on a project or initiative
update reaches the update's author, an initiative's owner, everyone who replied
before and anyone it mentions, in the inbox only. A project created or changed
into a saved project view reaches the view's subscribers, except the person whose
write moved it there, each time it enters. A person made a project's lead, added
to its members or made an initiative's owner by someone else hears about it once;
a removal says nothing.

Who hears about an issue is its subscribers, as in Linear: a comment or a status
change reaches everyone following the issue except the person who made it, while
an assignment and a mention go to the one person they name. Subscriptions are
written by the domains that own the writes, so this consumer only reads them.

Every recipient is filtered through team visibility before a row is written, so
a guest who is no longer in a team stops receiving its notifications without
anything having to be cleaned up. A recipient with no membership is dropped
silently: a notification is not an authorization decision worth surfacing. Each
recipient's own per kind preferences then decide whether the row lands unread in
the inbox, whether it is mailed, or both.

The inbox row is written at once. The email follows the recipient's notification
format. With `digest`, the default, it is held as a digest entry and mailed by the
flush in `digest`, one message per recipient per five minute window, so a burst of
activity on an issue becomes one email rather than one per change; a notification
about an urgent issue makes its window due on the next flush. With `immediate` it
is mailed on its own at once. While the recipient has paused notifications or is
outside their working hours, either format is held until they may be reached and
then goes out as one digest. The flush rides this consumer's own function,
triggered by a scheduled synthetic record. One record reaches at most `MAX_RECIPIENTS_PER_EVENT` people.

Idempotency is the notification id. It is derived from the record rather than
minted fresh, so a record redelivered by the event source mapping's partial-batch
retry writes the same key and the conditional put makes the second attempt a no-op
rather than a duplicate badge.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping

from fastapi import APIRouter
from webbpulse.dynamodb import table_name
from webbpulse.events import deserialize_image, source_table

from app.common.api.dependencies.repositories import Repositories
from app.common.bulk_import import from_bulk_import
from app.common.comment_drafts import clear_posted_draft
from app.common.composition.consumers import CONSUMERS
from app.common.core.config import settings
from app.common.db.dynamo.inbox import (
    BLOCKING_CHANGED,
    ISSUE_CANCELLED,
    ISSUE_COMPLETED,
    PRIORITY_URGENT,
    PROJECT_UPDATE_REPLIED,
    REACTION,
    TEAM_ISSUE_CREATED,
    TRIAGE_NEW,
    VIEW_ISSUE_ADDED,
    VIEW_PROJECT_ADDED,
    Notification,
    expires_at,
    inbox_partition,
    notification_id,
)
from app.common.db.dynamo.issues import Issue
from app.common.db.dynamo.notify_digests import DigestEntry
from app.common.db.dynamo.planning import (
    INITIATIVE,
    INITIATIVE_UPDATE,
    PROJECT,
    PROJECT_UPDATE,
    Initiative,
    Project,
)
from app.common.db.dynamo.update_threads import INITIATIVE_UPDATE_COMMENT, PROJECT_UPDATE_COMMENT
from app.common.db.dynamo.users import User
from app.common.db.dynamo.views import SavedView, UpdateDraftTarget
from app.common.issue_keys import display_key
from app.common.issue_privacy import person_can_see_issue
from app.common.issue_rules import COMPLETED_CATEGORIES
from app.common.notification_pause import bypasses_hold, held_until
from app.common.project_update_report import report_for_item
from app.common.push import deliver_push, wants_push
from app.common.stream_deadline import current_deadline, deadline_stream_router
from app.common.team_privacy import person_can_see_initiative, person_can_see_team
from app.common.trash_stream import touches_trash
from app.common.triage_duty import duty_notified
from app.common.update_drafts import clear_posted_update_draft
from app.domains.views.consumers.chat_digest import flush_due_chats, hold_for_chat, wants_chat
from app.domains.views.consumers.digest import flush_due, is_digest_flush, send_immediately
from app.domains.views.consumers.document_comments import handle_document_comment
from app.domains.views.consumers.initiative_update_replies import handle_initiative_update_reply
from app.domains.views.consumers.planning_roles import (
    RoleGrant,
    image_initiative,
    initiative_role_grants,
    project_role_grants,
)
from app.domains.views.consumers.project_view_watch import image_project, newly_entered_projects
from app.domains.views.consumers.view_watch import image_issue, newly_entered
from app.domains.views.email import excerpt

_log = logging.getLogger(__name__)

_GRANT = CONSUMERS["views-notify-consumer"]
"""The tables this consumer's function is granted, which every record is handled within."""

ASSIGNED = "assigned"

MENTIONED = "mentioned"

COMMENTED = "commented"

STATUS_CHANGED = "status_changed"

SUBSCRIBED = "subscribed"

PROJECT_UPDATED = "project_update"

ANCESTOR_DEPTH = 16
"""How far up a comment thread an ancestor author is still notified.

A reply chain is one level deep by contract, so this only bounds a malformed or
future-deeper thread rather than cutting a legitimate one short.
"""

REACTION_WINDOW = timedelta(hours=1)
"""How long reactions on one comment fold into the single inbox row the first one wrote.

The row's id is built from the start of the window rather than the reaction's own
time, so a second reaction in the same window lands on the existing row and the
conditional put drops it, and a burst of reactions is one notification.
"""

MAX_RECIPIENTS_PER_EVENT = 100
"""The most people one stream record notifies.

Each recipient costs three reads and a conditional put, and possibly an email,
so without a bound a bulk edit of an issue with a large following fans out
without limit. Direct recipients come first: the assignee and the people named
in a mention or replied to, then subscribers in id order. Whoever falls past the
cap gets neither an inbox row nor an email for that record, and the overflow is
logged as `views.notify.recipients_capped` with the number dropped.
"""


def _text(image: Mapping[str, Any], name: str) -> str:
    """One attribute of a stream image as a string, empty when absent or null."""
    value = image.get(name)
    return str(value).strip() if value is not None else ""


def _strings(image: Mapping[str, Any], name: str) -> list[str]:
    """One list-valued attribute of a stream image, as strings."""
    value = image.get(name)
    if not isinstance(value, (list, tuple, set)):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def _stamped_at(image: Mapping[str, Any]) -> datetime | None:
    """When the record's own row says it changed, or `None` when it does not say.

    Read off the image rather than taken from the clock, because this is what the
    notification id's timestamp half is built from and a replay months later has to
    compute the id the first delivery did. `None` rather than a clock reading, so a
    caller cannot accidentally make an id that is stable only within one invocation.
    """
    for name in ("updated_at", "created_at"):
        raw = _text(image, name)
        if raw:
            try:
                parsed = datetime.fromisoformat(raw)
            except ValueError:
                continue
            return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)
    return None


def can_receive(repositories: Repositories, workspace_id: str, team_id: str, user_id: str) -> bool:
    """Whether one member may still see the team a notification is about.

    The same fail-closed shape the routes use, made here without a request: a
    workspace membership is required, and a guest or anyone on a private team
    additionally needs a membership in that team. An empty team names a
    workspace level subject such as an initiative, which every member but a
    guest may see, as the initiative routes decide.
    """
    if not team_id:
        return can_receive_workspace_subject(repositories, workspace_id, user_id)
    return person_can_see_team(repositories, workspace_id, team_id, user_id)


def can_receive_workspace_subject(repositories: Repositories, workspace_id: str, user_id: str) -> bool:
    """Whether one person is an active workspace member other than a guest, who alone reads workspace level subjects."""
    if not workspace_id or not user_id:
        return False
    membership = repositories.memberships.get(workspace_id, user_id)
    return membership is not None and membership.role != "guest" and not membership.is_suspended


def actor_name(repositories: Repositories, actor_id: str) -> str:
    """The display name a notification renders the actor with.

    Denormalised onto the row at write time, so the inbox renders without a read per
    notification and still renders after the account is gone.
    """
    if not actor_id:
        return ""
    user = repositories.users.get(actor_id)
    if user is None:
        return ""
    return user.display_name or user.email


def cap_recipients(recipients: list[str], *, workspace_id: str, source: str) -> list[str]:
    """The first `MAX_RECIPIENTS_PER_EVENT` of an ordered audience, logging any overflow."""
    if len(recipients) <= MAX_RECIPIENTS_PER_EVENT:
        return recipients
    _log.warning(
        "Capped the recipients of one notification event.",
        extra={
            "event": "views.notify.recipients_capped",
            "workspace_id": workspace_id,
            "source": source,
            "recipients": len(recipients),
            "dropped": len(recipients) - MAX_RECIPIENTS_PER_EVENT,
        },
    )
    return recipients[:MAX_RECIPIENTS_PER_EVENT]


def digest_entry(row: Notification, **fields: Any) -> DigestEntry:
    """The held copy of one inbox row, carrying everything an email or chat line needs."""
    return DigestEntry(
        workspace_id=row.workspace_id,
        recipient_id=row.recipient_id,
        notification_id=row.notification_id,
        kind=row.kind,
        team_id=row.team_id,
        actor_name=row.actor_name,
        issue_id=row.issue_id,
        issue_key=row.issue_key,
        issue_title=row.issue_title,
        comment_id=row.comment_id or "",
        project_id=row.project_id or "",
        project_name=row.project_name or "",
        initiative_id=row.initiative_id or "",
        initiative_name=row.initiative_name or "",
        due_state=row.due_state or "",
        unread_when_held=row.unread_at is not None,
        created_at=row.created_at,
        **fields,
    )


URGENT_PRIORITY = "urgent"
"""The issue priority whose notifications skip the rest of the digest window."""


def is_urgent(issue: Any) -> bool:
    """Whether a notification about this subject should reach a digest reader sooner."""
    return getattr(issue, "priority", "") == URGENT_PRIORITY


def hold_for_digest(
    repositories: Repositories,
    row: Notification,
    *,
    recipient: User | None = None,
    urgent: bool = False,
    **fields: Any,
) -> None:
    """Send or hold the email for one inbox row that was just written, the way its recipient chose.

    A recipient who paused notifications or is outside their working hours has the
    entry held until they may be reached again, unless they let urgent ones through
    and this is a direct mention or an urgent assignment. A recipient on immediate
    email is mailed now. Everyone else has the entry held until their digest is
    flushed, and an `urgent` one makes that window due on the next flush.
    Everything the email needs is captured off the row now, so no path reads the
    subject again. `recipient` saves a read when the caller has the row already.
    """
    entry = digest_entry(row, **fields)
    person = recipient if recipient is not None else repositories.users.get(row.recipient_id)
    if person is not None and held_until(person) is not None and not bypasses_hold(person, row.kind, urgent):
        repositories.inbox.digests.hold(entry)
        return
    if person is not None and person.immediate_email:
        send_immediately(repositories, entry)
        return
    repositories.inbox.digests.add(entry, expedite=urgent)


def write_notification(
    repositories: Repositories,
    *,
    workspace_id: str,
    recipient_id: str,
    kind: str,
    issue: Any,
    comment_id: str | None,
    actor_id: str,
    actor_display: str,
    created_at: datetime | None,
    source_id: str,
    comment_excerpt: str = "",
    headline_key: str | None = None,
    source: str | None = None,
    new_value: str | None = None,
    coalesce_at: datetime | None = None,
) -> bool:
    """Write one inbox row, unless the recipient is the actor or cannot see it.

    `new_value` is what the subject became, such as the status name a change moved
    to, so the row can say "moved to Done" without a read at render time.
    `comment_excerpt` is text already cut by `excerpt`, once for every recipient.
    `coalesce_at`, when given, stands in for `created_at` in the id alone, so every
    record sharing it folds into one row.

    The recipient's preferences for this kind decide the rest. With the inbox off
    the row is still written but already read, so it never raises the badge and
    still guards the email and chat holds against a redelivery; with every channel
    off nothing is written at all.

    The row's own `created_at` falls back to the clock so the inbox renders a
    sensible time, while the id keeps the record's stamp alone, so a record carrying
    no timestamp is still written once rather than once per delivery.

    The email hangs off the conditional put answering true, not off reaching this
    function, which is what makes the mail as idempotent as the badge: a redelivered
    record writes no row and so holds no second copy. It is held for the recipient's
    next digest, so a burst of activity becomes one email, unless they chose
    immediate email, and a linked chat account gets the same row in its own
    shorter batch.
    """
    if not recipient_id or recipient_id == actor_id:
        return False
    if not can_receive(repositories, workspace_id, issue.team_id, recipient_id):
        return False
    if isinstance(issue, Issue) and issue.private and not person_can_see_issue(repositories, issue, recipient_id):
        return False
    recipient = repositories.users.get(recipient_id)
    in_app = recipient.wants_notification(kind, "in_app") if recipient is not None else True
    email = recipient is not None and recipient.wants_notification(kind, "email")
    chat = wants_chat(repositories, recipient, kind, workspace_id)
    push = wants_push(repositories, recipient, kind)
    if not in_app and not email and not chat and not push:
        return False

    stamped = created_at if created_at is not None else datetime.now(timezone.utc)
    row = Notification(
        ws_user=inbox_partition(workspace_id, recipient_id),
        notification_id=notification_id(
            coalesce_at if coalesce_at is not None else created_at, kind, recipient_id, source_id
        ),
        workspace_id=workspace_id,
        kind=kind,
        issue_id=issue.issue_id,
        issue_key=display_key(repositories.teams, workspace_id, issue.team_id, issue.key),
        issue_title=issue.title,
        team_id=issue.team_id,
        comment_id=comment_id,
        new_value=new_value,
        actor_id=actor_id,
        actor_name=actor_display,
        source=source,
        recipient_id=recipient_id,
        created_at=stamped,
        unread_at=stamped.isoformat() if in_app else None,
        expires_at=expires_at(stamped),
    )
    if not repositories.inbox.create(row):
        return False

    if email:
        hold_for_digest(
            repositories,
            row,
            recipient=recipient,
            urgent=is_urgent(issue),
            headline_key=headline_key,
            excerpt=comment_excerpt,
        )
    if chat:
        hold_for_chat(repositories, row, headline_key=headline_key, excerpt=comment_excerpt)
    deliver_push(repositories, row, recipient=recipient, urgent=is_urgent(issue))
    return True


def handle_issue_record(repositories: Repositories, record: Mapping[str, Any]) -> int:
    """Notify from one `issues` record, answering how many rows were written.

    An assignment notifies only the new assignee, never the one it moved away from:
    losing an issue is not news the contract sends. A description mention notifies
    only the people the description names now and did not before, so editing a
    description that already mentions someone does not ping them again. A status
    change reaches every subscriber and the assignee, as `issue_completed` or
    `issue_cancelled` when it closes the issue, and closing it also tells the
    followers of every issue it was blocking. A raise to urgent priority reaches
    the same people as `priority_urgent`. Nobody hears about the same
    record twice, so a person assigned and mentioned in one write gets the
    assignment alone. An issue entering a team's triage inbox, created there or
    sent back, tells everyone on that team's triage duty when the team notifies.
    An issue newly matching a saved view tells each of the view's subscribers,
    naming the view in `new_value`, unless the record already earned them
    something more specific, and only the first time that issue enters that view
    for them. Last, each member subscribed to the issue's team hears of the
    events they turned on, an issue created, entering triage, completed or
    cancelled, when nothing above already reached them for this record.

    The actor is `updated_by`, or on an insert the creator. A modify without an
    `updated_by`, such as a GitHub transition, has no human actor to leave out.
    A row a bulk import wrote notifies nobody.
    """
    new_image = deserialize_image(record, "NewImage")
    old_image = deserialize_image(record, "OldImage")
    if not new_image or from_bulk_import(record):
        return 0

    workspace_id = _text(new_image, "workspace_id")
    issue_id = _text(new_image, "issue_id")
    if not workspace_id or not issue_id:
        return 0

    issue = repositories.issues.get(workspace_id, issue_id)
    if issue is None:
        return 0

    actor_id = _text(new_image, "updated_by") or ("" if old_image else _text(new_image, "created_by"))
    display = actor_name(repositories, actor_id)
    created_at = _stamped_at(new_image)

    new_assignee = _text(new_image, "assignee_id")
    old_assignee = _text(old_image, "assignee_id")
    planned: dict[str, tuple[str, str, dict[str, Any]]] = {}

    def plan(recipient_id: str, kind: str, source_id: str, **extra: Any) -> None:
        """Queue one notification for this record, keeping the first kind a person earns."""
        if recipient_id and recipient_id != actor_id and recipient_id not in planned:
            planned[recipient_id] = (kind, source_id, extra)

    if new_assignee and new_assignee != old_assignee:
        plan(new_assignee, ASSIGNED, f"{issue_id}#assignee#{new_assignee}")

    previously_mentioned = set(_strings(old_image, "mentioned_user_ids"))
    newly_mentioned = [
        user_id for user_id in _strings(new_image, "mentioned_user_ids") if user_id not in previously_mentioned
    ]
    description_excerpt = excerpt(_text(new_image, "body")) if newly_mentioned else ""
    for user_id in newly_mentioned:
        plan(
            user_id,
            MENTIONED,
            f"{issue_id}#mention#{user_id}",
            comment_excerpt=description_excerpt,
            headline_key="mentioned_in_description",
        )

    team_events: list[tuple[str, str, str, dict[str, Any]]] = []
    if new_image.get("in_triage") and not (old_image and old_image.get("in_triage")):
        entered_at = _text(new_image, "updated_at") or _text(new_image, "created_at")
        for user_id in duty_notified(repositories, workspace_id, issue.team_id):
            plan(user_id, TRIAGE_NEW, f"{issue_id}#triage#{entered_at}")
        team_events.append(("triage", TRIAGE_NEW, f"{issue_id}#triage#{entered_at}", {}))
    if not old_image:
        team_events.append(("issue_created", TEAM_ISSUE_CREATED, f"{issue_id}#team_created", {}))

    new_status = _text(new_image, "status_id")
    old_status = _text(old_image, "status_id")
    resolved = False
    followers: list[str] | None = None
    if old_image and new_status and new_status != old_status:
        status = repositories.team_config.get_status(workspace_id, issue.team_id, new_status)
        previous = repositories.team_config.get_status(workspace_id, issue.team_id, old_status) if old_status else None
        category = status.category if status is not None else ""
        resolved = category in COMPLETED_CATEGORIES and (
            previous is None or previous.category not in COMPLETED_CATEGORIES
        )
        moved_to = {"new_value": status.name} if status is not None and status.name else {}
        kind = STATUS_KINDS.get(category, STATUS_CHANGED)
        followers = issue_followers(repositories, workspace_id, issue_id, new_assignee)
        for recipient_id in followers:
            plan(recipient_id, kind, f"{issue_id}#status#{new_status}", **moved_to)
        if category in STATUS_KINDS and (previous is None or previous.category != category):
            team_events.append((category, kind, f"{issue_id}#status#{new_status}", moved_to))

    if (
        old_image
        and _text(new_image, "priority") == URGENT_PRIORITY
        and _text(old_image, "priority") != URGENT_PRIORITY
    ):
        if followers is None:
            followers = issue_followers(repositories, workspace_id, issue_id, new_assignee)
        for recipient_id in followers:
            plan(recipient_id, PRIORITY_URGENT, f"{issue_id}#priority#{URGENT_PRIORITY}")

    changed_at = _text(new_image, "updated_at") or _text(new_image, "created_at")
    before = image_issue(old_image) if old_image else None
    view_notices: dict[str, str] = {}
    if before is not None or not old_image:
        for entry in newly_entered(repositories, workspace_id, before, image_issue(new_image)):
            plan(
                entry.user_id,
                VIEW_ISSUE_ADDED,
                f"{issue_id}#view#{entry.view.view_id}#{changed_at}",
                new_value=entry.view.name,
            )
            if entry.user_id in planned and planned[entry.user_id][0] == VIEW_ISSUE_ADDED:
                view_notices.setdefault(entry.user_id, entry.view.view_id)

    if team_events:
        subscriptions = repositories.views.team_subscriptions(workspace_id, issue.team_id)
        for event, kind, source_id, extra in team_events:
            for subscription in subscriptions:
                if subscription.wants(event):
                    plan(subscription.user_id, kind, source_id, **extra)

    written = 0
    for recipient_id in cap_recipients(list(planned), workspace_id=workspace_id, source=f"issue#{issue_id}"):
        kind, source_id, extra = planned[recipient_id]
        written += int(
            write_notification(
                repositories,
                workspace_id=workspace_id,
                recipient_id=recipient_id,
                kind=kind,
                issue=issue,
                comment_id=None,
                actor_id=actor_id,
                actor_display=display,
                created_at=created_at,
                source_id=source_id,
                source=_text(new_image, "updated_source") or None,
                **extra,
            )
        )
        if kind == VIEW_ISSUE_ADDED and recipient_id in view_notices:
            repositories.views.record_notice(workspace_id, view_notices[recipient_id], recipient_id, issue_id)
    if resolved:
        written += notify_blocker_resolved(
            repositories,
            issue,
            actor_id=actor_id,
            actor_display=display,
            created_at=created_at,
            status_id=new_status,
            source=_text(new_image, "updated_source") or None,
        )
    return written


STATUS_KINDS: Mapping[str, str] = {"completed": ISSUE_COMPLETED, "cancelled": ISSUE_CANCELLED}
"""The kind a move into each closing status category takes in place of a plain status change."""


def issue_followers(repositories: Repositories, workspace_id: str, issue_id: str, assignee_id: str) -> list[str]:
    """Who hears about a change to one issue: its assignee first, then its subscribers in id order."""
    subscribers = sorted(set(repositories.subscriptions.user_ids(workspace_id, issue_id)))
    return [user_id for user_id in dict.fromkeys([assignee_id, *subscribers]) if user_id]


def notify_blocker_resolved(
    repositories: Repositories,
    blocker: Any,
    *,
    actor_id: str,
    actor_display: str,
    created_at: datetime | None,
    status_id: str,
    source: str | None,
) -> int:
    """Tell the followers of every issue a just closed blocker was blocking, answering how many rows were written.

    Each row is about the blocked issue, naming the blocker in `new_value`, since
    that is the issue its reader can now move on.
    """
    workspace_id = blocker.workspace_id
    blocker_key = display_key(repositories.teams, workspace_id, blocker.team_id, blocker.key)
    written = 0
    for relation in repositories.relations.list_for_issue(workspace_id, blocker.issue_id):
        if relation.relation_type != "blocks":
            continue
        blocked = repositories.issues.get(workspace_id, relation.target_issue_id)
        if blocked is None:
            continue
        audience = issue_followers(repositories, workspace_id, blocked.issue_id, blocked.assignee_id or "")
        for recipient_id in cap_recipients(
            [user_id for user_id in audience if user_id != actor_id],
            workspace_id=workspace_id,
            source=f"blocker_resolved#{blocker.issue_id}",
        ):
            written += int(
                write_notification(
                    repositories,
                    workspace_id=workspace_id,
                    recipient_id=recipient_id,
                    kind=BLOCKING_CHANGED,
                    issue=blocked,
                    comment_id=None,
                    actor_id=actor_id,
                    actor_display=actor_display,
                    created_at=created_at,
                    source_id=f"{blocked.issue_id}#blocker_resolved#{blocker.issue_id}#{status_id}",
                    headline_key="blocker_resolved",
                    source=source,
                    new_value=f"blocker_resolved:{blocker_key}",
                )
            )
    return written


def handle_comment_record(repositories: Repositories, record: Mapping[str, Any]) -> int:
    """Notify from one `comments` record, answering how many rows were written.

    A comment reaches every subscriber of the issue, its assignee and the authors
    up the thread it replies to, never the commenter themselves. A member who would
    earn both a mention and a comment notification gets only the mention, which is
    the stronger signal, so the mentions are written first and the commented set has
    them removed.

    The thread is walked from the record's own `parent_comment_id` rather than from
    the new comment's id. The record is the comment's insert, so at this point the
    row may not be readable yet, and walking from it would find no ancestors and
    quietly notify nobody who was being replied to. A comment a bulk import
    wrote notifies nobody. An edit is handed to `handle_comment_edit`, which
    pings only the people it newly mentions.
    """
    if from_bulk_import(record):
        return 0
    if (deserialize_image(record, "NewImage") or {}).get("document_id"):
        return handle_document_comment(repositories, record, limit=MAX_RECIPIENTS_PER_EVENT)
    event = str(record.get("eventName", "")).upper()
    if event == "MODIFY":
        return handle_comment_edit(repositories, record)
    if event != "INSERT":
        return 0

    new_image = deserialize_image(record, "NewImage")
    if not new_image:
        return 0

    workspace_id = _text(new_image, "workspace_id")
    issue_id = _text(new_image, "issue_id")
    comment_id = _text(new_image, "comment_id")
    if not workspace_id or not issue_id or not comment_id:
        return 0

    issue = repositories.issues.get(workspace_id, issue_id)
    if issue is None:
        return 0

    actor_id = _text(new_image, "author_id") or _text(new_image, "created_by")
    display = actor_name(repositories, actor_id)
    created_at = _stamped_at(new_image)

    body_excerpt = excerpt(_text(new_image, "body"))

    mentioned = {user_id for user_id in _strings(new_image, "mentions") if user_id}

    direct: set[str] = set()
    assignee = issue.assignee_id or ""
    if assignee:
        direct.add(assignee)

    parent_id = _text(new_image, "parent_comment_id")
    if parent_id:
        parent = repositories.comments.get(workspace_id, issue_id, parent_id)
        if parent is not None:
            if parent.author_id:
                direct.add(parent.author_id)
            for ancestor in repositories.comments.ancestors(workspace_id, issue_id, parent_id, depth=ANCESTOR_DEPTH):
                if ancestor.author_id:
                    direct.add(ancestor.author_id)
    direct -= mentioned
    subscribers = set(repositories.subscriptions.user_ids(workspace_id, issue_id)) - mentioned - direct

    ordered = [
        *((user_id, MENTIONED) for user_id in sorted(mentioned)),
        *((user_id, COMMENTED) for user_id in sorted(direct)),
        *((user_id, COMMENTED) for user_id in sorted(subscribers)),
    ]
    kinds = {user_id: kind for user_id, kind in ordered if user_id and user_id != actor_id}

    written = 0
    for recipient_id in cap_recipients(list(kinds), workspace_id=workspace_id, source=f"comment#{comment_id}"):
        written += int(
            write_notification(
                repositories,
                workspace_id=workspace_id,
                recipient_id=recipient_id,
                kind=kinds[recipient_id],
                issue=issue,
                comment_id=comment_id,
                actor_id=actor_id,
                actor_display=display,
                created_at=created_at,
                source_id=comment_id,
                comment_excerpt=body_excerpt,
                source=_text(new_image, "source") or None,
            )
        )
    return written


def handle_comment_edit(repositories: Repositories, record: Mapping[str, Any]) -> int:
    """Notify from one edited `comments` record, answering how many rows were written.

    Only the people the edit adds to the comment's mentions are notified, as a
    mention: everyone else heard about the comment when it was posted, and a fixed
    typo is not news. A modify that does not stamp a new `edited_at`, such as a
    reply count moving, notifies nobody. The edit time is the id's timestamp half,
    so someone mentioned, dropped and mentioned again in later edits hears each time
    while a redelivered record still writes nothing new.
    """
    new_image = deserialize_image(record, "NewImage")
    old_image = deserialize_image(record, "OldImage") or {}
    if not new_image:
        return 0

    edited_raw = _text(new_image, "edited_at")
    if not edited_raw or edited_raw == _text(old_image, "edited_at"):
        return 0
    try:
        edited_at = datetime.fromisoformat(edited_raw)
    except ValueError:
        return 0
    if edited_at.tzinfo is None:
        edited_at = edited_at.replace(tzinfo=timezone.utc)

    workspace_id = _text(new_image, "workspace_id")
    issue_id = _text(new_image, "issue_id")
    comment_id = _text(new_image, "comment_id")
    if not workspace_id or not issue_id or not comment_id:
        return 0

    actor_id = _text(new_image, "author_id")
    before = set(_strings(old_image, "mentions"))
    added = sorted(
        user_id for user_id in set(_strings(new_image, "mentions")) - before if user_id and user_id != actor_id
    )
    if not added:
        return 0

    issue = repositories.issues.get(workspace_id, issue_id)
    if issue is None:
        return 0

    display = actor_name(repositories, actor_id)
    body_excerpt = excerpt(_text(new_image, "body"))
    written = 0
    for recipient_id in cap_recipients(added, workspace_id=workspace_id, source=f"comment#{comment_id}"):
        written += int(
            write_notification(
                repositories,
                workspace_id=workspace_id,
                recipient_id=recipient_id,
                kind=MENTIONED,
                issue=issue,
                comment_id=comment_id,
                actor_id=actor_id,
                actor_display=display,
                created_at=edited_at,
                source_id=comment_id,
                comment_excerpt=body_excerpt,
                source=_text(new_image, "source") or None,
            )
        )
    return written


def handle_subscription_record(repositories: Repositories, record: Mapping[str, Any]) -> int:
    """Notify from one `subscriptions` record, answering how many rows were written.

    Only an insert carrying `added_by` notifies, which is a member subscribing
    someone else: the person subscribed hears who added them. A row someone made
    for themselves, or one an automatic subscription wrote, carries no `added_by`
    and is skipped, as is any removal.
    """
    if str(record.get("eventName", "")).upper() != "INSERT":
        return 0
    new_image = deserialize_image(record, "NewImage")
    if not new_image:
        return 0

    workspace_id = _text(new_image, "workspace_id")
    issue_id = _text(new_image, "issue_id")
    recipient_id = _text(new_image, "user_id")
    actor_id = _text(new_image, "added_by")
    if not workspace_id or not issue_id or not recipient_id or not actor_id:
        return 0

    issue = repositories.issues.get(workspace_id, issue_id)
    if issue is None:
        return 0

    return int(
        write_notification(
            repositories,
            workspace_id=workspace_id,
            recipient_id=recipient_id,
            kind=SUBSCRIBED,
            issue=issue,
            comment_id=None,
            actor_id=actor_id,
            actor_display=actor_name(repositories, actor_id),
            created_at=_stamped_at(new_image),
            source_id=f"{issue_id}#subscribed#{recipient_id}",
        )
    )


def receiving_team(repositories: Repositories, project: Project, user_id: str) -> str:
    """The first of a project's teams one member can see, or empty when they see none."""
    for team_id in project.team_ids:
        if can_receive(repositories, project.workspace_id, team_id, user_id):
            return team_id
    return ""


def write_project_update_notification(
    repositories: Repositories,
    *,
    project: Project,
    recipient_id: str,
    update_id: str,
    health: str,
    body_excerpt: str,
    actor_id: str,
    actor_display: str,
    created_at: datetime | None,
    source: str | None = None,
    report: list[str] | None = None,
) -> bool:
    """Write one project update inbox row, and mail it, under the same rules an issue row follows.

    The recipient must still see at least one of the project's teams, and that
    team is the one the row carries, so the inbox's visibility checks read it as
    they read an issue's team. `body_excerpt` is the update already cut by
    `excerpt`, once for every recipient. `report` is the update's progress report, which
    the email lists under the excerpt. A recipient who unfollowed the project,
    from Pulse or from an email's unsubscribe link, still gets the inbox row but
    no email.
    """
    if not recipient_id or recipient_id == actor_id:
        return False
    team_id = receiving_team(repositories, project, recipient_id)
    if not team_id:
        return False
    recipient = repositories.users.get(recipient_id)
    in_app = recipient.wants_notification(PROJECT_UPDATED, "in_app") if recipient is not None else True
    email = (
        recipient is not None
        and recipient.wants_notification(PROJECT_UPDATED, "email")
        and repositories.planning.get_pulse_follow(project.workspace_id, recipient_id, "project", project.project_id)
        is not False
    )
    chat = wants_chat(repositories, recipient, PROJECT_UPDATED, project.workspace_id)
    push = wants_push(repositories, recipient, PROJECT_UPDATED)
    if not in_app and not email and not chat and not push:
        return False

    stamped = created_at if created_at is not None else datetime.now(timezone.utc)
    row = Notification(
        ws_user=inbox_partition(project.workspace_id, recipient_id),
        notification_id=notification_id(created_at, PROJECT_UPDATED, recipient_id, update_id),
        workspace_id=project.workspace_id,
        kind=PROJECT_UPDATED,
        team_id=team_id,
        project_id=project.project_id,
        project_name=project.name,
        project_update_id=update_id,
        actor_id=actor_id,
        actor_name=actor_display,
        source=source,
        recipient_id=recipient_id,
        created_at=stamped,
        unread_at=stamped.isoformat() if in_app else None,
        expires_at=expires_at(stamped),
    )
    if not repositories.inbox.create(row):
        return False

    if email:
        hold_for_digest(
            repositories, row, recipient=recipient, health=health, excerpt=body_excerpt, report=list(report or [])
        )
    if chat:
        hold_for_chat(repositories, row, health=health, excerpt=body_excerpt)
    deliver_push(repositories, row, recipient=recipient)
    return True


def write_update_reply_notification(
    repositories: Repositories,
    *,
    project: Project,
    recipient_id: str,
    update_id: str,
    comment_id: str,
    actor_id: str,
    actor_display: str,
    created_at: datetime | None,
    source: str | None = None,
) -> bool:
    """Write one inbox row for a reply on a project update, in the inbox only.

    The recipient must still see one of the project's teams, as for the update
    itself. A reply is never mailed or posted to chat: it is a conversation the
    inbox folds under its project, not news worth a message of its own.
    """
    if not recipient_id or recipient_id == actor_id:
        return False
    team_id = receiving_team(repositories, project, recipient_id)
    if not team_id:
        return False
    recipient = repositories.users.get(recipient_id)
    if recipient is not None and not recipient.wants_notification(PROJECT_UPDATE_REPLIED, "in_app"):
        return False
    stamped = created_at if created_at is not None else datetime.now(timezone.utc)
    row = Notification(
        ws_user=inbox_partition(project.workspace_id, recipient_id),
        notification_id=notification_id(created_at, PROJECT_UPDATE_REPLIED, recipient_id, comment_id),
        workspace_id=project.workspace_id,
        kind=PROJECT_UPDATE_REPLIED,
        team_id=team_id,
        comment_id=comment_id,
        project_id=project.project_id,
        project_name=project.name,
        project_update_id=update_id,
        actor_id=actor_id,
        actor_name=actor_display,
        source=source,
        recipient_id=recipient_id,
        created_at=stamped,
        unread_at=stamped.isoformat(),
        expires_at=expires_at(stamped),
    )
    created = repositories.inbox.create(row)
    if created:
        deliver_push(repositories, row)
    return created


def handle_update_reply(repositories: Repositories, new_image: Mapping[str, Any]) -> int:
    """Notify from one new reply on a project update, answering how many rows were written."""
    workspace_id = _text(new_image, "workspace_id")
    project_id = _text(new_image, "project_id")
    update_id = _text(new_image, "update_id")
    comment_id = _text(new_image, "comment_id")
    if not workspace_id or not project_id or not update_id or not comment_id:
        return 0
    project = repositories.planning.get_project(workspace_id, project_id)
    update = repositories.planning.get_project_update(workspace_id, project_id, update_id)
    if project is None or update is None:
        return 0

    actor_id = _text(new_image, "author_id")
    thread = repositories.planning.update_threads.read(workspace_id, project_id, update_id)
    mentions = [str(user_id) for user_id in new_image.get("mentions") or [] if user_id]
    audience = dict.fromkeys([update.author_id, *(comment.author_id for comment in thread.comments), *mentions])
    display = actor_name(repositories, actor_id)
    created_at = _stamped_at(new_image)
    written = 0
    for recipient_id in cap_recipients(
        [user_id for user_id in audience if user_id and user_id != actor_id],
        workspace_id=workspace_id,
        source=f"project_update_comment#{comment_id}",
    ):
        written += int(
            write_update_reply_notification(
                repositories,
                project=project,
                recipient_id=recipient_id,
                update_id=update_id,
                comment_id=comment_id,
                actor_id=actor_id,
                actor_display=display,
                created_at=created_at,
                source=_text(new_image, "source") or None,
            )
        )
    return written


def write_view_project_notification(
    repositories: Repositories,
    *,
    project: Project,
    recipient_id: str,
    view_id: str,
    view_name: str,
    actor_id: str,
    actor_display: str,
) -> bool:
    """Write one inbox row telling a project view's subscriber a project entered it, and mail it as they chose.

    The recipient must still see one of the project's teams, which the row
    carries. The id is keyed on the write's time, so a project that leaves the
    view and comes back notifies again while a redelivered record stays one row.
    """
    if not recipient_id or recipient_id == actor_id:
        return False
    team_id = receiving_team(repositories, project, recipient_id)
    if not team_id:
        return False
    recipient = repositories.users.get(recipient_id)
    in_app = recipient.wants_notification(VIEW_PROJECT_ADDED, "in_app") if recipient is not None else True
    email = recipient is not None and recipient.wants_notification(VIEW_PROJECT_ADDED, "email")
    chat = wants_chat(repositories, recipient, VIEW_PROJECT_ADDED, project.workspace_id)
    push = wants_push(repositories, recipient, VIEW_PROJECT_ADDED)
    if not in_app and not email and not chat and not push:
        return False

    stamped = (
        project.updated_at if project.updated_at.tzinfo is not None else project.updated_at.replace(tzinfo=timezone.utc)
    )
    source_id = f"{project.project_id}#view#{view_id}#{stamped.isoformat()}"
    row = Notification(
        ws_user=inbox_partition(project.workspace_id, recipient_id),
        notification_id=notification_id(stamped, VIEW_PROJECT_ADDED, recipient_id, source_id),
        workspace_id=project.workspace_id,
        kind=VIEW_PROJECT_ADDED,
        team_id=team_id,
        project_id=project.project_id,
        project_name=project.name,
        new_value=view_name,
        actor_id=actor_id,
        actor_name=actor_display,
        recipient_id=recipient_id,
        created_at=stamped,
        unread_at=stamped.isoformat() if in_app else None,
        expires_at=expires_at(stamped),
    )
    if not repositories.inbox.create(row):
        return False
    if email:
        hold_for_digest(repositories, row, recipient=recipient)
    if chat:
        hold_for_chat(repositories, row)
    deliver_push(repositories, row, recipient=recipient)
    return True


def handle_project_record(repositories: Repositories, record: Mapping[str, Any]) -> int:
    """Notify the project view subscribers a created or changed project newly entered a view of.

    Each subscriber hears once per write, about the first of their views it
    entered, and never about their own write. A write that changes nothing a
    view reads, such as a rollup of the project's issue counts, is skipped
    before any read.
    """
    after = image_project(deserialize_image(record, "NewImage"))
    if after is None:
        return 0
    old_image = deserialize_image(record, "OldImage")
    before = image_project(old_image) if old_image else None
    if old_image and before is None:
        return 0
    entries = newly_entered_projects(repositories, after.workspace_id, before, after)
    if not entries:
        return 0
    actor_id = after.created_by if before is None else (after.updated_by or "")
    chosen: dict[str, SavedView] = {}
    for entry in entries:
        if entry.user_id != actor_id:
            chosen.setdefault(entry.user_id, entry.view)
    if not chosen:
        return 0
    display = actor_name(repositories, actor_id)
    written = 0
    for recipient_id in cap_recipients(
        list(chosen), workspace_id=after.workspace_id, source=f"project#{after.project_id}"
    ):
        view = chosen[recipient_id]
        written += int(
            write_view_project_notification(
                repositories,
                project=after,
                recipient_id=recipient_id,
                view_id=view.view_id,
                view_name=view.name,
                actor_id=actor_id,
                actor_display=display,
            )
        )
    return written


def write_role_notification(
    repositories: Repositories,
    *,
    grant: RoleGrant,
    stamped: datetime,
    actor_id: str,
    actor_display: str,
    project: Project | None = None,
    initiative: Initiative | None = None,
) -> bool:
    """Write one inbox row telling a person they were handed a project or initiative role, and mail it as they chose.

    A project row carries one of the project's teams the person can see, and an
    initiative row is workspace level with an empty team, as its update reminder
    is. The id is keyed on the write's time, so a redelivered record stays one
    row while a later hand-back after a removal notifies again.
    """
    recipient_id = grant.user_id
    if not recipient_id or recipient_id == actor_id:
        return False
    if project is not None:
        workspace_id = project.workspace_id
        subject_id = project.project_id
        team_id = receiving_team(repositories, project, recipient_id)
        if not team_id:
            return False
    elif initiative is not None:
        workspace_id = initiative.workspace_id
        subject_id = initiative.initiative_id
        team_id = ""
        if not person_can_see_initiative(repositories, initiative, recipient_id):
            return False
    else:
        return False
    recipient = repositories.users.get(recipient_id)
    if recipient is None or recipient.disabled:
        return False
    in_app = recipient.wants_notification(grant.kind, "in_app")
    email = recipient.wants_notification(grant.kind, "email")
    chat = wants_chat(repositories, recipient, grant.kind, workspace_id)
    push = wants_push(repositories, recipient, grant.kind)
    if not in_app and not email and not chat and not push:
        return False

    moment = stamped if stamped.tzinfo is not None else stamped.replace(tzinfo=timezone.utc)
    source_id = f"{subject_id}#{grant.kind}#{moment.isoformat()}"
    row = Notification(
        ws_user=inbox_partition(workspace_id, recipient_id),
        notification_id=notification_id(moment, grant.kind, recipient_id, source_id),
        workspace_id=workspace_id,
        kind=grant.kind,
        team_id=team_id,
        project_id=project.project_id if project is not None else None,
        project_name=project.name if project is not None else None,
        initiative_id=initiative.initiative_id if initiative is not None else None,
        initiative_name=initiative.name if initiative is not None else None,
        actor_id=actor_id,
        actor_name=actor_display,
        recipient_id=recipient_id,
        created_at=moment,
        unread_at=moment.isoformat() if in_app else None,
        expires_at=expires_at(moment),
    )
    if not repositories.inbox.create(row):
        return False
    if email:
        hold_for_digest(repositories, row, recipient=recipient)
    if chat:
        hold_for_chat(repositories, row)
    deliver_push(repositories, row, recipient=recipient)
    return True


def handle_project_roles(repositories: Repositories, record: Mapping[str, Any]) -> int:
    """Tell the people a created or changed project newly made its lead or a member, except whoever made the write."""
    after = image_project(deserialize_image(record, "NewImage"))
    if after is None:
        return 0
    old_image = deserialize_image(record, "OldImage")
    before = image_project(old_image) if old_image else None
    if old_image and before is None:
        return 0
    actor_id = after.created_by if before is None else (after.updated_by or "")
    grants = [grant for grant in project_role_grants(before, after) if grant.user_id != actor_id]
    if not grants:
        return 0
    display = actor_name(repositories, actor_id)
    capped = set(
        cap_recipients(
            [grant.user_id for grant in grants], workspace_id=after.workspace_id, source=f"project#{after.project_id}"
        )
    )
    return sum(
        int(
            write_role_notification(
                repositories,
                grant=grant,
                stamped=after.updated_at,
                actor_id=actor_id,
                actor_display=display,
                project=after,
            )
        )
        for grant in grants
        if grant.user_id in capped
    )


def handle_initiative_record(repositories: Repositories, record: Mapping[str, Any]) -> int:
    """Tell the person a created or changed initiative newly made its owner, unless they made the write."""
    after = image_initiative(deserialize_image(record, "NewImage"))
    if after is None:
        return 0
    old_image = deserialize_image(record, "OldImage")
    before = image_initiative(old_image) if old_image else None
    if old_image and before is None:
        return 0
    actor_id = after.created_by if before is None else (after.updated_by or "")
    grants = [grant for grant in initiative_role_grants(before, after) if grant.user_id != actor_id]
    if not grants:
        return 0
    display = actor_name(repositories, actor_id)
    return sum(
        int(
            write_role_notification(
                repositories,
                grant=grant,
                stamped=after.updated_at,
                actor_id=actor_id,
                actor_display=display,
                initiative=after,
            )
        )
        for grant in grants
    )


def handle_planning_record(repositories: Repositories, record: Mapping[str, Any]) -> int:
    """Notify from one `planning` record, answering how many rows were written.

    A newly posted project update or reply is news, and so is a project created
    or changed into a saved project view someone follows, and a project or
    initiative write that hands someone its lead, a membership or its ownership.
    An update reaches the project's lead and members, each once, except its
    author; an edit or a delete of an update notifies nobody, and neither does a
    row a bulk import wrote.
    """
    if from_bulk_import(record):
        return 0
    event = str(record.get("eventName", "")).upper()
    new_image = deserialize_image(record, "NewImage")
    if event in ("INSERT", "MODIFY") and new_image and _text(new_image, "kind") == PROJECT:
        return handle_project_record(repositories, record) + handle_project_roles(repositories, record)
    if event in ("INSERT", "MODIFY") and new_image and _text(new_image, "kind") == INITIATIVE:
        return handle_initiative_record(repositories, record)
    if event != "INSERT":
        return 0
    if new_image and _text(new_image, "kind") == PROJECT_UPDATE_COMMENT:
        return handle_update_reply(repositories, new_image)
    if new_image and _text(new_image, "kind") == INITIATIVE_UPDATE_COMMENT:
        return handle_initiative_update_reply(repositories, new_image, limit=MAX_RECIPIENTS_PER_EVENT)
    if not new_image or _text(new_image, "kind") != PROJECT_UPDATE:
        return 0

    workspace_id = _text(new_image, "workspace_id")
    project_id = _text(new_image, "project_id")
    update_id = _text(new_image, "update_id")
    if not workspace_id or not project_id or not update_id:
        return 0

    project = repositories.planning.get_project(workspace_id, project_id)
    if project is None:
        return 0

    actor_id = _text(new_image, "author_id")
    display = actor_name(repositories, actor_id)
    created_at = _stamped_at(new_image)
    audience = [user_id for user_id in dict.fromkeys([project.lead_id or "", *project.member_ids]) if user_id]
    report = report_for_item(new_image)
    body_excerpt = excerpt(_text(new_image, "body"))
    written = 0
    for recipient_id in cap_recipients(
        [user_id for user_id in audience if user_id != actor_id],
        workspace_id=workspace_id,
        source=f"project_update#{update_id}",
    ):
        written += int(
            write_project_update_notification(
                repositories,
                project=project,
                recipient_id=recipient_id,
                update_id=update_id,
                health=_text(new_image, "health"),
                body_excerpt=body_excerpt,
                actor_id=actor_id,
                actor_display=display,
                created_at=created_at,
                source=_text(new_image, "source") or None,
                report=report,
            )
        )
    return written


def coalescing_window(moment: datetime | None) -> datetime | None:
    """The start of the `REACTION_WINDOW` one reaction falls in, or `None` when it carries no time."""
    if moment is None:
        return None
    width = int(REACTION_WINDOW.total_seconds())
    return datetime.fromtimestamp(int(moment.timestamp()) // width * width, tz=timezone.utc)


def handle_reaction_record(repositories: Repositories, record: Mapping[str, Any]) -> int:
    """Notify from one `reactions` record, answering how many rows were written.

    Only a new reaction on a comment is news, and it reaches the comment's author
    alone, never someone reacting to their own comment. Reactions on one comment
    within one `REACTION_WINDOW` fold into the row the first wrote, which names
    that reactor and emoji. A row written before reactions carried their issue
    cannot be read back to its comment and notifies nobody.
    """
    if str(record.get("eventName", "")).upper() != "INSERT":
        return 0
    new_image = deserialize_image(record, "NewImage")
    if not new_image or _text(new_image, "target_kind") != "comment":
        return 0

    workspace_id = _text(new_image, "workspace_id")
    issue_id = _text(new_image, "issue_id")
    comment_id = _text(new_image, "target_id")
    actor_id = _text(new_image, "user_id")
    if not workspace_id or not issue_id or not comment_id or not actor_id:
        return 0

    comment = repositories.comments.get(workspace_id, issue_id, comment_id)
    if comment is None or not comment.author_id or comment.author_id == actor_id:
        return 0
    issue = repositories.issues.get(workspace_id, issue_id)
    if issue is None:
        return 0

    reacted_at = _stamped_at(new_image)
    return int(
        write_notification(
            repositories,
            workspace_id=workspace_id,
            recipient_id=comment.author_id,
            kind=REACTION,
            issue=issue,
            comment_id=comment_id,
            actor_id=actor_id,
            actor_display=actor_name(repositories, actor_id),
            created_at=reacted_at,
            source_id=f"{comment_id}#reaction",
            comment_excerpt=excerpt(comment.body),
            new_value=_text(new_image, "emoji") or None,
            coalesce_at=coalescing_window(reacted_at),
        )
    )


BLOCKING_CHANGES: Mapping[tuple[bool, bool], str] = {
    (True, True): "blocked_by",
    (True, False): "blocking",
    (False, True): "unblocked_by",
    (False, False): "no_longer_blocking",
}
"""The change a `blocking_changed` row names.

Keyed by whether the link was added and whether the reader's issue is the blocked side.
"""


def handle_relation_record(repositories: Repositories, record: Mapping[str, Any]) -> int:
    """Notify from one `relations` record, answering how many rows were written.

    Only the `blocks` row of a blocking link is read, so a link announces once
    rather than once per direction. Adding or removing it tells the followers of
    both issues, each row about the follower's own issue and naming the other in
    `new_value`. The actor is the link's creator, or on a removal the `removed_by`
    the delete stamped; a removal without one, such as an issue's links going
    with the issue, and a link a bulk import wrote, notify nobody.
    """
    event = str(record.get("eventName", "")).upper()
    if event == "INSERT":
        if from_bulk_import(record):
            return 0
        image = deserialize_image(record, "NewImage")
        actor_id = _text(image, "created_by") if image else ""
        stamped = _stamped_at(image) if image else None
    elif event == "REMOVE":
        image = deserialize_image(record, "OldImage")
        actor_id = _text(image, "removed_by") if image else ""
        stamped = _stamped_at({"created_at": image.get("removed_at")}) if image else None
    else:
        return 0
    if not image or not actor_id or _text(image, "relation_type") != "blocks":
        return 0

    workspace_id = _text(image, "workspace_id")
    blocker = repositories.issues.get(workspace_id, _text(image, "issue_id")) if workspace_id else None
    blocked = repositories.issues.get(workspace_id, _text(image, "target_issue_id")) if workspace_id else None
    if blocker is None or blocked is None:
        return 0

    added = event == "INSERT"
    link_id = _text(image, "link_id")
    display = actor_name(repositories, actor_id)
    written = 0
    for subject, other, is_blocked in ((blocked, blocker, True), (blocker, blocked, False)):
        change = BLOCKING_CHANGES[(added, is_blocked)]
        other_key = display_key(repositories.teams, workspace_id, other.team_id, other.key)
        audience = issue_followers(repositories, workspace_id, subject.issue_id, subject.assignee_id or "")
        for recipient_id in cap_recipients(
            [user_id for user_id in audience if user_id != actor_id],
            workspace_id=workspace_id,
            source=f"relation#{link_id}",
        ):
            written += int(
                write_notification(
                    repositories,
                    workspace_id=workspace_id,
                    recipient_id=recipient_id,
                    kind=BLOCKING_CHANGED,
                    issue=subject,
                    comment_id=None,
                    actor_id=actor_id,
                    actor_display=display,
                    created_at=stamped,
                    source_id=f"{subject.issue_id}#{change}#{link_id}",
                    headline_key=change,
                    new_value=f"{change}:{other_key}",
                )
            )
    return written


def clear_comment_draft(repositories: Repositories, record: Mapping[str, Any]) -> bool:
    """Clear the author's draft in the thread a new comment was posted to, reporting whether one went.

    Done here rather than in the comment write, because the discussion image may
    not write the table drafts live in, and this covers every client that posts.
    A draft the author saved after the comment was posted is kept, so starting the
    next comment before this record lands loses nothing. A bulk import clears nothing.
    """
    if str(record.get("eventName", "")).upper() != "INSERT" or from_bulk_import(record):
        return False
    new_image = deserialize_image(record, "NewImage")
    if not new_image:
        return False
    workspace_id = _text(new_image, "workspace_id")
    issue_id = _text(new_image, "issue_id")
    author_id = _text(new_image, "author_id")
    posted_at = _stamped_at({"created_at": new_image.get("created_at")})
    if not workspace_id or not issue_id or not author_id or posted_at is None:
        return False
    return clear_posted_draft(
        repositories, workspace_id, author_id, issue_id, _text(new_image, "parent_comment_id") or None, posted_at
    )


def clear_update_draft(repositories: Repositories, record: Mapping[str, Any]) -> bool:
    """Clear the author's status update draft on the project or initiative a new update was posted to.

    The status update counterpart of `clear_comment_draft`, done here because
    the planning image may not write the table drafts live in, and this covers
    every client that posts. A draft saved after the update was posted is kept.
    A bulk import clears nothing.
    """
    if str(record.get("eventName", "")).upper() != "INSERT" or from_bulk_import(record):
        return False
    new_image = deserialize_image(record, "NewImage")
    if not new_image:
        return False
    kind = _text(new_image, "kind")
    target_kind: UpdateDraftTarget
    if kind == PROJECT_UPDATE:
        target_kind, target_id = "project", _text(new_image, "project_id")
    elif kind == INITIATIVE_UPDATE:
        target_kind, target_id = "initiative", _text(new_image, "initiative_id")
    else:
        return False
    workspace_id = _text(new_image, "workspace_id")
    author_id = _text(new_image, "author_id")
    posted_at = _stamped_at({"created_at": new_image.get("created_at")})
    if not workspace_id or not target_id or not author_id or posted_at is None:
        return False
    return clear_posted_update_draft(repositories, workspace_id, author_id, target_kind, target_id, posted_at)


def clear_update_reply_draft(repositories: Repositories, record: Mapping[str, Any]) -> bool:
    """Clear the author's reply draft on the update thread a new reply was posted to.

    The update thread counterpart of `clear_comment_draft`: a reply's draft is
    filed under the update's id, and one saved after the reply was posted is
    kept. A bulk import clears nothing.
    """
    if str(record.get("eventName", "")).upper() != "INSERT" or from_bulk_import(record):
        return False
    new_image = deserialize_image(record, "NewImage")
    if not new_image or _text(new_image, "kind") not in (PROJECT_UPDATE_COMMENT, INITIATIVE_UPDATE_COMMENT):
        return False
    workspace_id = _text(new_image, "workspace_id")
    update_id = _text(new_image, "update_id")
    author_id = _text(new_image, "author_id")
    posted_at = _stamped_at({"created_at": new_image.get("created_at")})
    if not workspace_id or not update_id or not author_id or posted_at is None:
        return False
    return clear_posted_draft(repositories, workspace_id, author_id, update_id, None, posted_at)


def handle_record(repositories: Repositories, record: Mapping[str, Any]) -> None:
    """Route one record to the handler for the table it came from.

    The digest flush schedule's synthetic record runs the email and chat flushes, the issue
    reminders that have come due on every tick, the project update reminder
    sweep every quarter hour, the standup digest sweep every five minutes, and
    the issue due date and Pulse digest sweeps every hour, and nothing else. Each sweep
    runs on the first tick of its window, so a late tick does not skip a pass. The sweeps
    are imported here rather than at the top because they build on this module's
    writers.

    An issue moving into, out of or within the trash notifies nobody.

    A record whose ARN names none of the six tables is ignored rather than raised on: a
    mapping pointed at a third stream is a deployment mistake, and failing every
    such record would retry it until the stream aged out.
    """
    repositories = _GRANT.narrow(repositories)
    if is_digest_flush(record):
        deadline = current_deadline()
        flush_due(repositories, deadline=deadline)
        flush_due_chats(repositories, deadline=deadline)
        from app.domains.views.consumers import due_reminders, issue_reminders, pulse_digest, standups
        from app.domains.views.consumers.project_reminders import run_reminders, sweep_due

        now = datetime.now(timezone.utc)
        issue_reminders.run_issue_reminders(repositories, now, deadline=deadline)
        if sweep_due(repositories, now):
            run_reminders(repositories, now)
        if standups.sweep_due(repositories, now):
            standups.run_standups(repositories, now)
        if due_reminders.sweep_due(repositories, now):
            due_reminders.run_due_reminders(repositories, now)
        if pulse_digest.sweep_due(repositories, now):
            pulse_digest.run_pulse_digests(repositories, now)
        return

    physical = source_table(record)
    prefix = settings.dynamodb_table_prefix

    if physical == table_name("issues", prefix):
        if touches_trash(record):
            return
        written = handle_issue_record(repositories, record)
    elif physical == table_name("comments", prefix):
        written = handle_comment_record(repositories, record)
        clear_comment_draft(repositories, record)
    elif physical == table_name("subscriptions", prefix):
        written = handle_subscription_record(repositories, record)
    elif physical == table_name("planning", prefix):
        written = handle_planning_record(repositories, record)
        clear_update_draft(repositories, record)
        clear_update_reply_draft(repositories, record)
    elif physical == table_name("reactions", prefix):
        written = handle_reaction_record(repositories, record)
    elif physical == table_name("relations", prefix):
        written = handle_relation_record(repositories, record)
    else:
        _log.warning(
            "Ignored a stream record from an unexpected table.",
            extra={"event": "views.notify.unknown_source", "table": physical},
        )
        return

    if written:
        _log.info(
            "Wrote notifications.",
            extra={"event": "views.notify", "table": physical, "written": written},
        )


def build_router(repositories: Repositories | None = None) -> APIRouter:
    """The notify consumer's router, mounted at the root with no API prefix.

    Unprefixed because the Lambda Web Adapter posts the invocation to its own
    pass-through path, which is not under `/api`. The bundle is closed over rather
    than taken as a dependency, because the route is registered by the shared
    package and its signature is not this domain's to extend; passing one in is what
    lets a test drive the consumer against moto's tables.
    """
    bundle = repositories if repositories is not None else _GRANT.bundle()

    def consume(record: Mapping[str, Any]) -> None:
        """Handle one record against this domain's bundle."""
        handle_record(bundle, record)

    return deadline_stream_router(consume, log_event="views.notify.batch")

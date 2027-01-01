"""The `inbox` table: one partition per recipient, with a sparse unread index.

A notification is written by the notify consumer and read only by the member it
belongs to. The partition is built from the authorization context rather than from
a route parameter, which is what leaves no path by which one member reads another's
inbox. `unread_at` exists only while a notification is unread, so the badge counts
a short index instead of filtering a whole partition.

Snoozing needs no sweep. A snoozed row carries `snoozed_until` and has `unread_at`
set to the same instant, and every unread read bounds the index's range key at now,
so the row stays out of the badge and the unread list until its time comes and then
counts as unread by itself, with nothing having to wake it.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Collection, Iterable, Literal, Mapping
from uuid import uuid4

from boto3.dynamodb.conditions import Attr, Key
from pydantic import BaseModel, Field
from webbpulse.dynamodb import ConditionFailed, Page, Repository

from app.common.db.dynamo.base import as_item, build_repository, delete_partition, utc_now
from app.common.db.dynamo.chat_routes import ChatRouteStore
from app.common.db.dynamo.email_replies import EmailReplyStore
from app.common.db.dynamo.issue_reminders import IssueReminderStore
from app.common.db.dynamo.leased_markers import CLAIM_LEASE
from app.common.db.dynamo.notify_digests import (
    CHAT_DIGEST_WINDOW,
    CHAT_DUE_PARTITION,
    CHAT_ENTRY_PREFIX,
    DigestStore,
)
from app.common.db.dynamo.push_devices import PushDeviceStore
from app.common.db.dynamo.tables import INBOX

NotificationKind = Literal[
    "assigned",
    "mentioned",
    "commented",
    "status_changed",
    "subscribed",
    "project_update",
    "project_update_comment",
    "project_update_due",
    "initiative_update_due",
    "due_soon",
    "overdue",
    "standup_digest",
    "sla_at_risk",
    "sla_breached",
    "review_requested",
    "reminder",
    "triage_new",
    "view_issue_added",
    "reaction",
    "issue_completed",
    "issue_cancelled",
    "priority_urgent",
    "blocking_changed",
    "document_comment",
    "team_issue_created",
    "view_project_added",
    "project_lead_assigned",
    "project_member_added",
    "initiative_owner_assigned",
]

NOTIFICATION_KINDS: tuple[str, ...] = (
    "assigned",
    "mentioned",
    "commented",
    "status_changed",
    "subscribed",
    "project_update",
    "project_update_comment",
    "project_update_due",
    "initiative_update_due",
    "due_soon",
    "overdue",
    "standup_digest",
    "sla_at_risk",
    "sla_breached",
    "review_requested",
    "reminder",
    "triage_new",
    "view_issue_added",
    "reaction",
    "issue_completed",
    "issue_cancelled",
    "priority_urgent",
    "blocking_changed",
    "document_comment",
    "team_issue_created",
    "view_project_added",
    "project_lead_assigned",
    "project_member_added",
    "initiative_owner_assigned",
)

PROJECT_UPDATE_REPLIED = "project_update_comment"
"""The kind a reply on a project update takes, reaching the update's author, earlier repliers and anyone mentioned."""

ISSUE_REMINDER = "reminder"
"""The kind a reminder a member set on an issue for themselves takes when it comes due."""

REVIEW_REQUESTED = "review_requested"
"""The kind a GitHub review request takes in the requested member's inbox, in app only."""

TRIAGE_NEW = "triage_new"
"""The kind that tells each member on a team's triage duty an issue entered its inbox."""

VIEW_ISSUE_ADDED = "view_issue_added"
"""The kind that tells a view's subscriber an issue newly matches it, naming the view in `new_value`."""

VIEW_PROJECT_ADDED = "view_project_added"
"""The kind that tells a project view's subscriber a project entered it, naming the view in `new_value`.

Unlike an issue view, a project that leaves the view and comes back notifies again.
"""

PROJECT_LEAD_ASSIGNED = "project_lead_assigned"
"""The kind that tells a person someone else made them a project's lead, naming the project."""

PROJECT_MEMBER_ADDED = "project_member_added"
"""The kind that tells a person someone else added them to a project's members, naming the project."""

INITIATIVE_OWNER_ASSIGNED = "initiative_owner_assigned"
"""The kind that tells a person someone else made them an initiative's owner, naming the initiative."""

REACTION = "reaction"
"""The kind that tells a comment's author someone reacted to it, naming the emoji in `new_value`."""

ISSUE_COMPLETED = "issue_completed"
"""The kind a move into a completed status takes for the assignee and subscribers, naming the status in `new_value`."""

ISSUE_CANCELLED = "issue_cancelled"
"""The kind a move into a cancelled status takes for the assignee and subscribers, naming the status in `new_value`."""

TEAM_ISSUE_CREATED = "team_issue_created"
"""The kind that tells a member subscribed to a team's new issues that one was created in it."""

PRIORITY_URGENT = "priority_urgent"
"""The kind that tells the assignee and subscribers an issue was raised to urgent priority."""

BLOCKING_CHANGED = "blocking_changed"
"""The kind a blocking link added, removed or resolved takes, `new_value` saying which and naming the other issue.

`new_value` reads `<change>:<other issue key>`, the change one of `blocked_by`,
`blocking`, `unblocked_by`, `no_longer_blocking` and `blocker_resolved`.
"""

DOCUMENT_COMMENTED = "document_comment"
"""The kind a new comment on a document takes, reaching its subscribers and anyone mentioned, in the inbox only."""

REMINDER_PREFIX = "reminder#"
"""The partition prefix reminder markers live under, which no inbox can name.

Project update reminders, initiative update reminders and issue due date
reminders share it, each subject id carrying its own shape so they can never
collide.
"""

STANDUP_PREFIX = "standup#"
"""The partition prefix standup digest delivery markers live under, which no inbox can name."""

SWEEP_PARTITION = "sweep#passes"
"""The partition the scheduled sweeps record their last pass in, which no inbox can name."""


@dataclass(frozen=True)
class SweepClaim:
    """One tick's hold on a sweep's pass, and where the pass had got to.

    `tries` is how many earlier ticks took the pass from this position and got no further.
    """

    name: str
    token: str
    position: str
    tries: int = 0


RETENTION = timedelta(days=90)

UNREAD_INDEX = "ws_user-unread-index"

COUNT_CAP = 100

SNOOZE_MAX = RETENTION

SPLIT_COUNT_SCAN = 1000
"""The most unread rows the split inbox counts read through, so a huge unread pile costs a bounded read."""

FILL_SCAN = SPLIT_COUNT_SCAN
"""The most rows one filtered list page reads through while filling, matching what the counts read."""

FILL_READ = 100
"""The fewest rows each read behind a filtered list page asks DynamoDB for."""

_TABLE_KEYS = ("ws_user", "notification_id")

_INDEX_KEYS = ("ws_user", "notification_id", "unread_at")


_ULID_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"

_ULID_TIME_CHARS = 10

_ULID_HASH_CHARS = 16


def _ulid_time(moment: datetime) -> str:
    """The time half of a ULID for one moment, so ids still sort chronologically.

    Only the timestamp is taken from the ULID format; the random half is replaced by
    a hash of what the notification is about, which is what makes the id a function
    of the record rather than of when it was handled.
    """
    milliseconds = int(moment.timestamp() * 1000)
    encoded = ""
    for _ in range(_ULID_TIME_CHARS):
        encoded = _ULID_ALPHABET[milliseconds & 0x1F] + encoded
        milliseconds >>= 5
    return encoded


def notification_id(created_at: datetime | None, kind: str, recipient_id: str, source_id: str) -> str:
    """A notification id that is a function of what the notification is about.

    Chronological by its ULID timestamp prefix, so an inbox partition still reads
    newest first, and deterministic in its tail, so a redelivered record produces
    the same key and the conditional put drops it. Truncated because the tail only
    has to separate the notifications of one millisecond, not resist an attacker:
    nothing is authorized by this id.

    `created_at` is the moment the record itself carries, or `None` when it carries
    none. It is never the wall clock: a clock reading would move between the first
    delivery and a replay, and the whole id has to be stable for the conditional put
    to recognise the replay. Without one, the timestamp half falls back to the epoch,
    which sorts such a notification oldest rather than making it a duplicate.
    """
    digest = hashlib.sha256(f"{kind}\x00{recipient_id}\x00{source_id}".encode("utf-8")).digest()
    value = int.from_bytes(digest, "big")
    tail = ""
    for _ in range(_ULID_HASH_CHARS):
        tail = _ULID_ALPHABET[value & 0x1F] + tail
        value >>= 5
    moment = created_at if created_at is not None else datetime.fromtimestamp(0, tz=timezone.utc)
    return _ulid_time(moment) + tail


def instant(moment: datetime) -> str:
    """One moment as the fixed-width UTC string `unread_at` and `snoozed_until` compare as.

    Microseconds are always present, so a string comparison on the index range key
    orders the same way the instants do.
    """
    return moment.astimezone(timezone.utc).isoformat(timespec="microseconds")


def _awake(now: datetime) -> Any:
    """The filter keeping rows whose snooze has not yet run out off a list."""
    return Attr("snoozed_until").not_exists() | Attr("snoozed_until").lte(instant(now))


def _asleep(now: datetime) -> Any:
    """The filter keeping only the rows still snoozed."""
    return Attr("snoozed_until").gt(instant(now))


def inbox_partition(workspace_id: str, user_id: str) -> str:
    """The partition one member's notifications live in, workspace first."""
    return f"{workspace_id}#{user_id}"


def expires_at(created_at: datetime) -> int:
    """The epoch second DynamoDB drops this notification at, 90 days out.

    Retention is a table TTL rather than a cleanup job because an inbox row has no
    value once it has aged out and nothing else references it.
    """
    return int((created_at + RETENTION).timestamp())


class Notification(BaseModel):
    """One inbox row: what happened, on which issue or project, and who caused it.

    An issue notification carries the issue fields. A project update notification
    carries the project fields instead and leaves the issue fields empty, with
    `team_id` naming one of the project's teams the recipient can see. A standup
    digest carries its team's key in `issue_key`, the team name in `issue_title`
    and the digest's team local date in `standup_date`. A review request carries
    the pull request's `owner/repo#number` in `issue_key`, its title in
    `issue_title` and its GitHub address in `url`. An initiative update reminder
    is about a workspace level subject, so it carries an empty `team_id`, the
    initiative fields, and `due_state` saying whether the update is due or overdue.
    A reply on an initiative update is a `project_update_comment` row with an
    empty `team_id`, the initiative fields and the update in `project_update_id`.
    A status change carries the status it moved to in `new_value`, by name as it
    read when the row was written; rows written before that field existed have none.
    A document comment carries an empty `team_id` and names its document in
    `document_id` and `document_title`.

    A third-party app approval row, `app_approval_requested` for an admin or
    `app_approval_decided` for the requester, carries an empty `team_id`, the app's
    name in `issue_title`, and the request reason or the decision in `new_value`.

    A `download_limit_near` row for an admin carries an empty `team_id` and its whole
    sentence in `issue_title`.
    """

    ws_user: str
    notification_id: str
    workspace_id: str
    kind: str
    issue_id: str = ""
    issue_key: str = ""
    issue_title: str = ""
    team_id: str
    comment_id: str | None = None
    project_id: str | None = None
    project_name: str | None = None
    project_update_id: str | None = None
    initiative_id: str | None = None
    initiative_name: str | None = None
    due_state: str | None = None
    standup_date: str | None = None
    url: str | None = None
    new_value: str | None = None
    document_id: str | None = None
    document_title: str | None = None
    actor_id: str
    actor_name: str
    source: str | None = None
    recipient_id: str
    created_at: datetime = Field(default_factory=utc_now)
    unread_at: str | None = None
    snoozed_until: str | None = None
    expires_at: int = 0

    def snoozed(self, now: datetime | None = None) -> bool:
        """Whether this notification is snoozed and its time has not yet come."""
        return self.snoozed_until is not None and self.snoozed_until > instant(now or utc_now())

    @property
    def unread(self) -> bool:
        """Whether this notification is still unread.

        Derived from the presence of `unread_at` rather than stored as a flag, so
        the sparse index and the reported state cannot drift apart. A row still
        snoozed is not unread yet: it becomes unread when its snooze runs out.
        """
        return self.unread_at is not None and not self.snoozed()


class InboxRepository:
    """Reads and writes `inbox` rows for exactly one recipient at a time.

    `digests` holds the pending notification emails, `chat_digests` the pending
    chat direct messages, `chat_routes` the chat accounts members linked and
    `reminders` the issue reminders members set for themselves,
    `email_replies` the reply addresses notification emails carry and
    `push_devices` the phones people registered, all sharing
    this table under partitions no inbox can name.
    """

    def __init__(self, repository: Repository | None = None) -> None:
        """Take an injected package repository, or build this table's own."""
        self._repository = build_repository(INBOX, repository)
        self.digests = DigestStore(self._repository)
        self.reminders = IssueReminderStore(self._repository)
        self.chat_digests = DigestStore(
            self._repository,
            prefix=CHAT_ENTRY_PREFIX,
            due_partition=CHAT_DUE_PARTITION,
            window=CHAT_DIGEST_WINDOW,
        )
        self.chat_routes = ChatRouteStore(self._repository)
        self.email_replies = EmailReplyStore(self._repository)
        self.push_devices = PushDeviceStore(self._repository)

    def delete_all(self, workspace_id: str, user_id: str) -> int:
        """Delete one person's whole inbox in one workspace, reminders and chat routes included, for the purges."""
        self.reminders.delete_all(workspace_id, user_id)
        self.chat_routes.delete_all(workspace_id, user_id)
        self.push_devices.forget_workspace(workspace_id, user_id)
        return delete_partition(self._repository, INBOX, inbox_partition(workspace_id, user_id))

    def get(self, workspace_id: str, user_id: str, notification_id: str) -> Notification | None:
        """One notification of one member, or `None`."""
        if not workspace_id or not user_id or not notification_id:
            return None
        item = self._repository.get(
            {"ws_user": inbox_partition(workspace_id, user_id), "notification_id": notification_id}
        )
        return Notification.model_validate(dict(item)) if item is not None else None

    def create(self, notification: Notification) -> bool:
        """Store a notification unless its id is already there.

        The consumer derives the id from the record it is handling, so a replayed
        stream record puts the same id and this condition turns the second attempt
        into a no-op rather than a duplicate badge.

        An absent `unread_at` is dropped rather than written as a null, because it is
        the sparse index's sort key and DynamoDB rejects a null there outright. That
        is the same shape `mark_read` leaves behind, so a notification stored read and
        one marked read afterwards are indistinguishable.
        """
        item = as_item(notification)
        item["expires_at"] = notification.expires_at or expires_at(notification.created_at)
        for sparse in ("unread_at", "snoozed_until"):
            if item.get(sparse) is None:
                item.pop(sparse, None)
        try:
            self._repository.put(item, condition=Attr("notification_id").not_exists())
        except ConditionFailed:
            return False
        return True

    def list(
        self,
        workspace_id: str,
        user_id: str,
        *,
        unread_only: bool = False,
        snoozed_only: bool = False,
        include_snoozed: bool = False,
        kinds: Iterable[str] = (),
        limit: int = 50,
        start_key: Mapping[str, Any] | None = None,
        now: datetime | None = None,
    ) -> Page:
        """One page of a member's notifications, newest first.

        `unread_only` reads the sparse index, which holds only what is unread, so an
        old inbox does not make the unread filter read a large partition; bounding
        its range key at now leaves out what is still snoozed. The full list filters
        snoozed rows out and `snoozed_only` keeps only them, which is the Snoozed
        view. `include_snoozed` keeps rows still snoozed beside the rest, which with
        `unread_only` reads the partition for every row carrying `unread_at` rather
        than the index, so the order stays newest first. `kinds` keeps only those
        kinds. A filtered page reads on until it fills, so it comes back short with a
        cursor only once it has read `FILL_SCAN` rows without filling.
        """
        moment = now or utc_now()
        partition = inbox_partition(workspace_id, user_id)
        of_kind = Attr("kind").is_in(list(kinds)) if kinds else None
        if unread_only and not include_snoozed:
            return self._filled(
                Key("ws_user").eq(partition) & Key("unread_at").lte(instant(moment)),
                index_name=UNREAD_INDEX,
                filter_expression=of_kind,
                limit=limit,
                start_key=start_key,
            )
        if unread_only:
            state: Any = Attr("unread_at").exists()
        elif snoozed_only:
            state = _asleep(moment)
        elif include_snoozed:
            state = None
        else:
            state = _awake(moment)
        conditions = [condition for condition in (state, of_kind) if condition is not None]
        filter_expression = None
        for condition in conditions:
            filter_expression = condition if filter_expression is None else filter_expression & condition
        return self._filled(
            Key("ws_user").eq(partition),
            index_name=None,
            filter_expression=filter_expression,
            limit=limit,
            start_key=start_key,
        )

    def _filled(
        self,
        key_condition: Any,
        *,
        index_name: str | None,
        filter_expression: Any | None,
        limit: int,
        start_key: Mapping[str, Any] | None,
    ) -> Page:
        """One newest first page holding up to `limit` rows that pass `filter_expression`.

        DynamoDB applies `Limit` before the filter, so a single read of a sparse
        filter, such as the Priority tab over a partition of comments, can come back
        empty while still carrying a cursor. This keeps reading until the page fills,
        the partition runs out, or `FILL_SCAN` rows have been read. A read that passes
        the page's end is cut at the last row kept and the cursor is built from it,
        so the next page starts exactly after it.
        """
        held: list[Any] = []
        scanned = 0
        key: Mapping[str, Any] | None = start_key
        while True:
            page = self._repository.query(
                key_condition,
                index_name=index_name,
                filter_expression=filter_expression,
                limit=limit if filter_expression is None else max(limit, FILL_READ),
                start_key=dict(key) if key else None,
                ascending=False,
            )
            scanned += page.scanned_count
            room = limit - len(held)
            if len(page.items) > room:
                held.extend(page.items[:room])
                names = _INDEX_KEYS if index_name else _TABLE_KEYS
                last = {name: held[-1][name] for name in names}
                return Page(held, last, len(held), scanned)
            held.extend(page.items)
            key = page.last_evaluated_key
            if key is None or len(held) >= limit or filter_expression is None or scanned >= FILL_SCAN:
                return Page(held, dict(key) if key else None, len(held), scanned)

    def unread_count(self, workspace_id: str, user_id: str) -> int:
        """How many notifications are unread, counted no further than the cap.

        The contract reports anything above the cap as the cap, so reading one item
        past it is enough and a very busy inbox costs the same as a quiet one.
        """
        page = self._repository.query(
            Key("ws_user").eq(inbox_partition(workspace_id, user_id)) & Key("unread_at").lte(instant(utc_now())),
            index_name=UNREAD_INDEX,
            limit=COUNT_CAP + 1,
        )
        return min(len(page.items), COUNT_CAP)

    def split_unread_counts(self, workspace_id: str, user_id: str, priority: Callable[[str], bool]) -> tuple[int, int]:
        """How many unread notifications fall in the Priority tab and in Other, each capped.

        Reads the sparse index as `unread_count` does, sorting each row by its kind,
        in one query bounded at `SPLIT_COUNT_SCAN` rows and projected to the kind
        alone, so a poll costs one round trip rather than a page per hundred rows.
        A second query follows only when DynamoDB's response size cap ends the first
        before the bound.

        Args:
            workspace_id: The workspace the inbox belongs to.
            user_id: The member whose inbox is counted.
            priority: Answers whether a kind belongs in the Priority tab.

        Returns:
            The Priority and Other unread counts, each no higher than `COUNT_CAP`.
        """
        held = [0, 0]
        scanned = 0
        start_key: dict[str, Any] | None = None
        condition = Key("ws_user").eq(inbox_partition(workspace_id, user_id)) & Key("unread_at").lte(instant(utc_now()))
        while scanned < SPLIT_COUNT_SCAN:
            page = self._repository.query(
                condition,
                index_name=UNREAD_INDEX,
                limit=SPLIT_COUNT_SCAN - scanned,
                start_key=start_key,
                projection="kind",
            )
            for item in page.items:
                held[0 if priority(str(item.get("kind", ""))) else 1] += 1
            scanned += len(page.items)
            if page.last_evaluated_key is None:
                break
            start_key = dict(page.last_evaluated_key)
        return min(held[0], COUNT_CAP), min(held[1], COUNT_CAP)

    def mark_read(self, workspace_id: str, user_id: str, notification_ids: Iterable[str]) -> int:
        """Mark the named notifications read, reporting how many changed.

        Reading removes `unread_at` rather than setting it null, because a null
        attribute still teams into the sparse index and would keep counting. The
        same write clears any snooze, since a read row has nothing to come back for.
        """
        partition = inbox_partition(workspace_id, user_id)
        updated = 0
        for notification_id in notification_ids:
            key = {"ws_user": partition, "notification_id": notification_id}
            try:
                self._repository.remove_attributes(
                    key, ["unread_at", "snoozed_until"], condition=Attr("unread_at").exists()
                )
            except ConditionFailed:
                continue
            updated += 1
        return updated

    def mark_all_read(self, workspace_id: str, user_id: str, *, kinds: Iterable[str] = ()) -> int:
        """Mark every unread notification of one member read, or only those of some kinds.

        Walks the sparse index, so the work is proportional to what is unread rather
        than to how much the member has ever been sent. Bounded at now, so a row
        still snoozed keeps its snooze rather than being swept up with the rest.
        `kinds` keeps to those kinds, matching the list's filter.
        """
        partition = inbox_partition(workspace_id, user_id)
        wanted = list(kinds)
        unread = list(
            self._repository.iter_query(
                Key("ws_user").eq(partition) & Key("unread_at").lte(instant(utc_now())),
                index_name=UNREAD_INDEX,
                filter_expression=Attr("kind").is_in(wanted) if wanted else None,
            )
        )
        return self.mark_read(
            workspace_id,
            user_id,
            [str(item["notification_id"]) for item in unread],
        )

    def mark_unread(self, workspace_id: str, user_id: str, notification_ids: Iterable[str]) -> int:
        """Mark the named notifications unread now, reporting how many changed.

        Writing `unread_at` back returns the row to the sparse index, and the same
        write drops any snooze, so marking a snoozed row unread brings it back at
        once. The write is conditional on the row existing in this member's
        partition, so an id from anyone else's inbox creates nothing, and on it
        being read or snoozed, so a row already unread is not counted as changed.
        """
        partition = inbox_partition(workspace_id, user_id)
        stamp = instant(utc_now())
        condition = Attr("notification_id").exists() & (Attr("unread_at").not_exists() | Attr("snoozed_until").exists())
        updated = 0
        for notification_id in notification_ids:
            key = {"ws_user": partition, "notification_id": notification_id}
            try:
                self._repository.update(
                    key,
                    update_expression="SET #unread = :stamp REMOVE #snoozed",
                    expression_names={"#unread": "unread_at", "#snoozed": "snoozed_until"},
                    expression_values={":stamp": stamp},
                    condition=condition,
                )
            except ConditionFailed:
                continue
            updated += 1
        return updated

    def snooze(self, workspace_id: str, user_id: str, notification_ids: Iterable[str], until: datetime) -> int:
        """Snooze the named notifications until one moment, reporting how many changed.

        `unread_at` is set to the same moment, which keeps the row out of every
        unread read until then and makes it unread afterwards with no further
        write. The expiry is pushed past the snooze, so the TTL never drops a
        notification while it is waiting to come back.
        """
        partition = inbox_partition(workspace_id, user_id)
        stamp = instant(until)
        updated = 0
        for notification_id in notification_ids:
            key = {"ws_user": partition, "notification_id": notification_id}
            try:
                self._repository.set_attributes(
                    key,
                    {"unread_at": stamp, "snoozed_until": stamp, "expires_at": expires_at(until)},
                    condition=Attr("notification_id").exists(),
                    return_values="NONE",
                )
            except ConditionFailed:
                continue
            updated += 1
        return updated

    def reminded(self, workspace_id: str, subject_id: str, due_at: datetime) -> bool:
        """Whether the reminder for this subject due at `due_at` has already gone out.

        The subject is a project id for an update reminder, `initiative#<id>#<stage>`
        for an initiative update reminder, or the kind, issue and assignee of an
        issue due date reminder.
        """
        item = self._repository.get(
            {"ws_user": f"{REMINDER_PREFIX}{workspace_id}", "notification_id": _due_key(subject_id, due_at)}
        )
        return item is not None

    def mark_reminded(self, workspace_id: str, subject_id: str, due_at: datetime, now: datetime) -> bool:
        """Record that this due date's reminder went out, answering false when it already had.

        The marker outlives the notification it guards, so a person who deletes the
        reminder is not sent it again, and the table TTL drops it with the inbox rows.
        """
        try:
            self._repository.put(
                {
                    "ws_user": f"{REMINDER_PREFIX}{workspace_id}",
                    "notification_id": _due_key(subject_id, due_at),
                    "workspace_id": workspace_id,
                    "subject_id": subject_id,
                    "expires_at": expires_at(now),
                },
                condition=Attr("notification_id").not_exists(),
            )
        except ConditionFailed:
            return False
        return True

    def standup_sent(self, workspace_id: str, team_id: str, day: str) -> bool:
        """Whether one team's standup digest for the team local date `day` has already gone out."""
        item = self._repository.get(
            {"ws_user": f"{STANDUP_PREFIX}{workspace_id}", "notification_id": f"{team_id}#{day}"}
        )
        return item is not None

    def mark_standup_sent(self, workspace_id: str, team_id: str, day: str, now: datetime) -> bool:
        """Record that one team's digest for `day` went out, answering false when it already had.

        Like the reminder marker it outlives the rows it guards, so a member who
        deletes the digest is not sent it again, and the table TTL drops it.
        """
        try:
            self._repository.put(
                {
                    "ws_user": f"{STANDUP_PREFIX}{workspace_id}",
                    "notification_id": f"{team_id}#{day}",
                    "workspace_id": workspace_id,
                    "team_id": team_id,
                    "expires_at": expires_at(now),
                },
                condition=Attr("notification_id").not_exists(),
            )
        except ConditionFailed:
            return False
        return True

    def claim_sweep(self, name: str, slot: int, now: datetime) -> SweepClaim | None:
        """Claim one sweep's pass for the window starting at epoch second `slot`, or the rest of an unfinished one.

        An unfinished pass is carried on before a new one starts, once no live claim
        holds it. Otherwise a pass starts when the last one is from an earlier window,
        or there is none. The write is conditional on the row still being as it was
        read, so two ticks racing on one pass cannot both run it.

        Args:
            name: The sweep's name.
            slot: The epoch second the current window opened at.
            now: The moment the claim's lease runs from.

        Returns:
            The claim, with the position to carry on from, or `None` when nothing is owed.
        """
        key = {"ws_user": SWEEP_PARTITION, "notification_id": name}
        stamp = int(now.timestamp())
        row = self._repository.get(key) or {}
        unfinished = bool(row.get("claim_token"))
        if unfinished:
            if int(row["claimed_until"]) > stamp:
                return None
            condition = Attr("claim_token").eq(row["claim_token"]) & Attr("claimed_until").eq(row["claimed_until"])
        elif row and int(row["slot"]) >= slot:
            return None
        else:
            condition = Attr("claim_token").not_exists() & (Attr("slot").not_exists() | Attr("slot").lt(slot))
        claim = SweepClaim(
            name=name,
            token=uuid4().hex,
            position=str(row.get("position") or "") if unfinished else "",
            tries=int(row.get("tries") or 0) if unfinished else 0,
        )
        try:
            self._repository.put(
                {
                    **key,
                    "slot": int(row["slot"]) if unfinished else slot,
                    "claimed_at": instant(now),
                    "expires_at": expires_at(now),
                    "claim_token": claim.token,
                    "claimed_until": stamp + int(CLAIM_LEASE.total_seconds()),
                    "position": claim.position,
                    "tries": claim.tries + 1,
                },
                condition=condition,
            )
        except ConditionFailed:
            return None
        return claim

    def pause_sweep(self, claim: SweepClaim, position: str) -> None:
        """Record how far a claimed pass got and free it, unless another has taken it over."""
        self._update_sweep(
            claim,
            "SET #position = :position, claimed_until = :free, tries = :tries",
            {":position": position, ":free": 0, ":tries": claim.tries + 1 if position == claim.position else 0},
        )

    def mark_sweep(self, claim: SweepClaim, position: str) -> None:
        """Record where a claimed pass carries on if this tick is killed, keeping the claim."""
        self._update_sweep(claim, "SET #position = :position", {":position": position})

    def finish_sweep(self, claim: SweepClaim) -> None:
        """Mark a claimed pass as through, unless another has taken it over."""
        self._update_sweep(claim, "REMOVE claim_token, claimed_until, tries, #position", None)

    def _update_sweep(self, claim: SweepClaim, expression: str, values: dict[str, str | int] | None) -> None:
        """Write one change to a pass row the claim still holds."""
        try:
            self._repository.update(
                {"ws_user": SWEEP_PARTITION, "notification_id": claim.name},
                update_expression=expression,
                expression_names={"#position": "position"},
                expression_values=values,
                condition=Attr("claim_token").eq(claim.token),
            )
        except ConditionFailed:
            pass

    def last_sweep(self, name: str) -> int | None:
        """The window one sweep last claimed, as its starting epoch second, or `None`."""
        item = self._repository.get({"ws_user": SWEEP_PARTITION, "notification_id": name})
        if item is None:
            return None
        return int(item["slot"])

    def delete_matching(
        self,
        workspace_id: str,
        user_id: str,
        *,
        read_only: bool = False,
        include_snoozed: bool = False,
        kinds: Iterable[str] = (),
        issue_filter: Callable[[set[str]], Collection[str]] | None = None,
        now: datetime | None = None,
    ) -> int:
        """Delete every notification of one member that matches, reporting how many went.

        `read_only` keeps to rows already read, which a snoozed row never is. Without
        it every row goes, except those still snoozed unless `include_snoozed` takes
        them too. `kinds` keeps to those kinds. `issue_filter`, when given, keeps to
        rows naming an issue: it is called once with every issue id the matching rows
        name and answers the ids whose rows go. Reads only this member's partition, so
        nothing outside their own inbox can match.
        """
        moment = now or utc_now()
        partition = inbox_partition(workspace_id, user_id)
        state: Any = Attr("unread_at").not_exists() if read_only else None if include_snoozed else _awake(moment)
        wanted = list(kinds)
        of_kind = Attr("kind").is_in(wanted) if wanted else None
        of_issue = Attr("issue_id").gt("") if issue_filter is not None else None
        filter_expression = None
        for condition in (state, of_kind, of_issue):
            if condition is not None:
                filter_expression = condition if filter_expression is None else filter_expression & condition
        items = list(self._repository.iter_query(Key("ws_user").eq(partition), filter_expression=filter_expression))
        if issue_filter is not None:
            issue_ids = {str(item.get("issue_id") or "") for item in items} - {""}
            chosen = set(issue_filter(issue_ids)) if issue_ids else set()
            items = [item for item in items if str(item.get("issue_id") or "") in chosen]
        keys = [{"ws_user": partition, "notification_id": str(item["notification_id"])} for item in items]
        return self._repository.delete_many(keys)

    def delete(self, workspace_id: str, user_id: str, notification_id: str) -> bool:
        """Remove one notification, reporting whether one was there."""
        if self.get(workspace_id, user_id, notification_id) is None:
            return False
        self._repository.delete({"ws_user": inbox_partition(workspace_id, user_id), "notification_id": notification_id})
        return True


def _due_key(subject_id: str, due_at: datetime) -> str:
    """The sort key one subject's reminder for one due date is recorded under."""
    return f"{subject_id}#{instant(due_at)}"

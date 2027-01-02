"""Pending notification emails, held in the `inbox` table until their digest is flushed.

Email is coalesced into one message per recipient per workspace per five minute
window. Each notification that should be mailed becomes an entry row in a window
partition, and the first entry of a window also writes a due marker into one
shared partition, keyed by the moment the window closes. A scheduled flush reads
the due markers, leases each through `leased_markers`, mails the window's entries
as one message and deletes the marker last, so a flush killed part way leaves the
window for a later one. Between the send and the cleanup it writes a receipt into
the window naming the entries it handled, so when the cleanup fails a later flush
finishes it without mailing them again. An urgent entry also writes a marker due at once, so
its window goes out on the next flush and the window's own marker later finds
nothing left to send.

An entry for a person who paused notifications or is outside their working
hours is held instead, in one held window per recipient per workspace, and a
held marker in its own partition names that window. The flush reads every held
marker, re-reads the person, and mails a window once they may be reached again,
so resuming early, changing the schedule or extending a pause all take effect
on the next run without anything having to be rescheduled.

The rows live in the `inbox` table under partitions no member's inbox can name,
because an inbox partition is always `<workspace>#<user>` built from the caller's
own context. That keeps the pending state inside the grant the notify consumer
already holds, and the table's TTL drops anything a flush never reached.
"""

from __future__ import annotations

import hashlib
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable
from uuid import uuid4

from boto3.dynamodb.conditions import Key
from pydantic import BaseModel, Field
from webbpulse.dynamodb import Repository

from app.common.db.dynamo.base import as_item, utc_now
from app.common.db.dynamo.leased_markers import MARKER_SCAN, LeasedMarkers, attempts_of

_log = logging.getLogger(__name__)

DIGEST_WINDOW = timedelta(minutes=5)
"""How long notification emails to one recipient are gathered before one message goes out."""

DIGEST_RETENTION = timedelta(days=2)
"""How long a pending row survives unflushed before the table TTL drops it.

Long enough that a flush schedule paused for a day still finds the backlog, and
short enough that a window nobody flushes does not linger.
"""

DUE_PARTITION = "digest#due"

HELD_PARTITION = "digest#held"
"""The partition naming every recipient whose emails wait for a pause or working hours to end."""

HELD_WINDOW = 0
"""The window number a recipient's held entries are kept under, which no real window starts at."""

HELD_RETENTION = timedelta(days=32)
"""How long a held row survives, which outlasts the longest pause a person may set."""

HELD_SCAN = MARKER_SCAN
"""The most held markers one flush reads, so a large pile of paused people costs a bounded read."""

_ENTRY_PREFIX = "digest#"

_RECEIPT = "receipt"
"""The sort key of a window's receipt, which no notification id can be."""

_HANDLED = "handled"

_EPOCH_WIDTH = 12


CHAT_DIGEST_WINDOW = timedelta(minutes=2)
"""How long chat direct messages to one recipient are gathered before one message goes out.

Shorter than the email window because a chat message is expected sooner, while
still turning a burst of edits into one message.
"""

CHAT_DUE_PARTITION = "chatdigest#due"

CHAT_ENTRY_PREFIX = "chatdigest#"


def window_start(moment: datetime, width: timedelta = DIGEST_WINDOW) -> int:
    """The epoch second the fixed window of `width` holding `moment` opens at."""
    seconds = int(moment.timestamp())
    span = int(width.total_seconds())
    return seconds - seconds % span


def window_partition(workspace_id: str, recipient_id: str, window: int, prefix: str = _ENTRY_PREFIX) -> str:
    """The partition one recipient's entries for one window are written to."""
    return f"{prefix}{workspace_id}#{recipient_id}#{window}"


def _expiry(moment: datetime) -> int:
    """The TTL stamp for a pending row written at `moment`."""
    return int((moment + DIGEST_RETENTION).timestamp())


def _handled_mark(notification_id: str) -> str:
    """A short stand-in for one notification id, so the receipt of a large window stays well inside one item."""
    return hashlib.sha256(notification_id.encode()).hexdigest()[:16]


class DigestEntry(BaseModel):
    """One notification waiting to be mailed, carrying everything its line in the email needs.

    The fields are captured when the inbox row is written, so the flush renders
    without reading the issue or the project again. `kind` and `team_id` are kept
    so the flush can re-check the recipient's preference and visibility.
    `unread_when_held` says whether the inbox row was unread when the entry was
    held, so the flush can drop one the person has since read; `None` marks an
    entry with no inbox row to check. `comment_id` is the comment a comment
    notification is about, which a reply to its email threads under. `standup_date`
    is the day of a standup whose own email the provider turned away.
    """

    workspace_id: str
    recipient_id: str
    notification_id: str
    kind: str
    team_id: str
    actor_name: str = ""
    headline_key: str | None = None
    issue_id: str = ""
    issue_key: str = ""
    issue_title: str = ""
    comment_id: str = ""
    excerpt: str = ""
    project_id: str = ""
    project_name: str = ""
    health: str = ""
    initiative_id: str = ""
    initiative_name: str = ""
    due_state: str = ""
    standup_date: str = ""
    report: list[str] = Field(default_factory=list)
    unread_when_held: bool | None = None
    created_at: datetime


class DueDigest(BaseModel):
    """One window whose entries are ready to be mailed.

    `partition` is where its marker lives: empty for the store's own due
    partition, or the held partition for a window waiting on a pause.
    `claim_token` is new on every read, so each flush claims under its own.
    `attempts` is how many flushes had claimed it by then.
    """

    workspace_id: str
    recipient_id: str
    window: int
    marker: str
    partition: str = ""
    attempts: int = 0
    claim_token: str = Field(default_factory=lambda: uuid4().hex)


class DigestStore:
    """Writes pending digest entries and hands due windows to the flush.

    The email digest uses the defaults. The chat direct message digest builds a
    second store over its own partitions and a shorter window, so the two flushes
    never claim each other's windows.
    """

    def __init__(
        self,
        repository: Repository,
        *,
        prefix: str = _ENTRY_PREFIX,
        due_partition: str = DUE_PARTITION,
        window: timedelta = DIGEST_WINDOW,
    ) -> None:
        """Share the `inbox` table's package repository under one set of partitions."""
        self._repository = repository
        self._markers = LeasedMarkers(repository)
        self._prefix = prefix
        self._due_partition = due_partition
        self._window = window

    def add(self, entry: DigestEntry, now: datetime | None = None, *, expedite: bool = False) -> int:
        """Hold one entry in its recipient's open window, answering that window.

        The entry is keyed by its notification id, so a second add of the same
        notification overwrites rather than duplicates. The entry is written before
        its marker, so a flush running meanwhile either reads the entry or leaves the
        marker for the next one.
        `expedite` also marks the window due now, so the next flush mails it
        without waiting for the window to close.
        """
        moment = now or datetime.now(timezone.utc)
        window = window_start(moment, self._window)
        partition = window_partition(entry.workspace_id, entry.recipient_id, window, self._prefix)
        self._repository.put(as_item(entry, ws_user=partition, expires_at=_expiry(moment)))

        self._mark_due(entry, window, window + int(self._window.total_seconds()), moment)
        if expedite:
            self._mark_due(entry, window, int(moment.timestamp()), moment)
        return window

    def _mark_due(self, entry: DigestEntry, window: int, due_at: int, moment: datetime) -> None:
        """Write one due marker for a window, or reopen the one already there."""
        marker = f"{due_at:0{_EPOCH_WIDTH}d}#{entry.workspace_id}#{entry.recipient_id}#{window}"
        self._markers.open(
            {"ws_user": self._due_partition, "notification_id": marker},
            {
                "workspace_id": entry.workspace_id,
                "recipient_id": entry.recipient_id,
                "window": window,
                "expires_at": _expiry(moment),
            },
        )

    def hold(self, entry: DigestEntry, now: datetime | None = None) -> None:
        """Keep one entry until its recipient may be reached again, in their held window.

        The marker is written every time rather than only when missing, so its
        TTL follows the newest entry and a long pause never loses its marker
        while entries remain.
        """
        moment = now or datetime.now(timezone.utc)
        expiry = int((moment + HELD_RETENTION).timestamp())
        partition = window_partition(entry.workspace_id, entry.recipient_id, HELD_WINDOW, self._prefix)
        self._repository.put(as_item(entry, ws_user=partition, expires_at=expiry))
        self._markers.open(
            {"ws_user": HELD_PARTITION, "notification_id": f"{entry.workspace_id}#{entry.recipient_id}"},
            {
                "workspace_id": entry.workspace_id,
                "recipient_id": entry.recipient_id,
                "window": HELD_WINDOW,
                "expires_at": expiry,
            },
        )

    def held(self, now: datetime | None = None, *, limit: int = HELD_SCAN) -> list[DueDigest]:
        """Every recipient with held entries and no live claim, at most `limit` of them, for the flush to re-check."""
        items = self._markers.ready(Key("ws_user").eq(HELD_PARTITION), now or utc_now(), limit=limit)
        return [
            DueDigest(
                workspace_id=str(item["workspace_id"]),
                recipient_id=str(item["recipient_id"]),
                window=int(item["window"]),
                marker=str(item["notification_id"]),
                partition=HELD_PARTITION,
                attempts=attempts_of(item),
            )
            for item in items
        ]

    def due(self, cutoff: datetime, *, limit: int, now: datetime | None = None) -> list[DueDigest]:
        """The oldest windows that closed at or before `cutoff` and no flush has claimed, at most `limit` of them.

        A window waiting to be retried is passed over, so it never keeps a newer one out.

        Args:
            cutoff: The latest close to answer.
            limit: The most windows to answer.
            now: The moment claims are checked at; `cutoff` when left out.
        """
        bound = f"{int(cutoff.timestamp()):0{_EPOCH_WIDTH}d}~"
        items = self._markers.ready(
            Key("ws_user").eq(self._due_partition) & Key("notification_id").lte(bound), now or cutoff, limit=limit
        )
        return [
            DueDigest(
                workspace_id=str(item["workspace_id"]),
                recipient_id=str(item["recipient_id"]),
                window=int(item["window"]),
                marker=str(item["notification_id"]),
                attempts=attempts_of(item),
            )
            for item in items
        ]

    def _marker_key(self, due: DueDigest) -> dict[str, str]:
        """The primary key of one due window's marker."""
        return {"ws_user": due.partition or self._due_partition, "notification_id": due.marker}

    def claim(self, due: DueDigest, now: datetime | None = None) -> bool:
        """Lease one due window to this flush, answering whether it was free to take.

        The lease is what keeps two overlapping flushes from mailing the same window
        twice. The marker stays until `finish`, so a flush killed in between is
        retried once the lease runs out.
        """
        return self._markers.claim(self._marker_key(due), due.claim_token, now or utc_now(), due.attempts)

    def finish(self, due: DueDigest) -> None:
        """Drop a flushed window's marker, or leave it open when an entry arrived during the flush."""
        self._markers.finish(self._marker_key(due), due.claim_token)

    def set_aside(self, due: DueDigest, now: datetime) -> bool:
        """Stop retrying a window that is out of attempts, answering whether this call did so.

        Its entries stay until their TTL, and go out with the next one that joins the window.
        """
        return self._markers.set_aside(self._marker_key(due), now)

    def _contents(self, due: DueDigest) -> tuple[list[dict[str, Any]], set[str]]:
        """One window's entry rows, oldest first, and the marks of those its receipt says were handled."""
        partition = window_partition(due.workspace_id, due.recipient_id, due.window, self._prefix)
        items: Iterable[Any] = self._repository.iter_query(Key("ws_user").eq(partition), consistent=True)
        rows: list[dict[str, Any]] = []
        handled: set[str] = set()
        for item in items:
            if item["notification_id"] == _RECEIPT:
                handled = set(item[_HANDLED])
            else:
                rows.append(dict(item))
        return rows, handled

    def entries(self, due: DueDigest) -> list[DigestEntry]:
        """Every entry of one window still to be handled, oldest first."""
        rows, handled = self._contents(due)
        return [
            DigestEntry.model_validate(row) for row in rows if _handled_mark(str(row["notification_id"])) not in handled
        ]

    def settle(self, due: DueDigest, entries: Iterable[DigestEntry], now: datetime) -> None:
        """Clean up after the entries a flush handled: receipt first, then the entries, then the marker.

        The receipt is what keeps a failure in the rest from mailing them again. Failing
        to write it is logged and the cleanup still tried, as either one is enough.

        Args:
            due: The claimed window.
            entries: What the flush mailed or dropped; one that arrived since stays.
            now: The moment the receipt's TTL runs from.
        """
        handled = list(entries)
        try:
            self._write_receipt(due, handled, now)
        except Exception:
            _log.exception(
                "A notification digest's receipt was not written.",
                extra={"event": "views.notify.digest_receipt_failed", "workspace_id": due.workspace_id},
            )
        self.clear(due, handled)
        self.finish(due)

    def _write_receipt(self, due: DueDigest, entries: list[DigestEntry], now: datetime) -> None:
        """Record entries as handled, beside any an earlier flush recorded."""
        if not entries:
            return
        retention = HELD_RETENTION if due.partition == HELD_PARTITION else DIGEST_RETENTION
        self._repository.update(
            {
                "ws_user": window_partition(due.workspace_id, due.recipient_id, due.window, self._prefix),
                "notification_id": _RECEIPT,
            },
            update_expression="SET #expires = :expires ADD #handled :marks",
            expression_names={"#expires": "expires_at", "#handled": _HANDLED},
            expression_values={
                ":expires": int((now + retention).timestamp()),
                ":marks": {_handled_mark(entry.notification_id) for entry in entries},
            },
        )

    def clear(self, due: DueDigest, entries: Iterable[DigestEntry]) -> int:
        """Delete handled entries, answering how many, so a late entry in the same window is mailed alone.

        Entries an earlier flush handled but failed to delete go too. The receipt goes
        last, once nothing it names is left.
        """
        partition = window_partition(due.workspace_id, due.recipient_id, due.window, self._prefix)
        rows, receipt = self._contents(due)
        handled = receipt | {_handled_mark(entry.notification_id) for entry in entries}
        keys = [
            {"ws_user": partition, "notification_id": str(row["notification_id"])}
            for row in rows
            if _handled_mark(str(row["notification_id"])) in handled
        ]
        cleared = self._repository.delete_many(keys) if keys else 0
        if receipt:
            self._repository.delete({"ws_user": partition, "notification_id": _RECEIPT})
        return cleared

"""Reminders a member set for themselves, held in the `inbox` table until they are due.

A member asks to be reminded about one issue, project, initiative or document at
one moment. The reminder is one pending row in that member's own reminder
partition, keyed by its subject, so a member holds at most one reminder per
subject and setting another replaces it. An issue's subject key is its bare id,
as it always was, and every other kind is `<entity_type>#<id>`, so the two can
never collide and rows written before other kinds existed read unchanged. The
subject key is also written as `issue_id`, the attribute those older rows carry. Each
pending row also writes a due marker into one shared partition, keyed by the
moment it is due, so the scheduled tick reads only what is due rather than every
member's reminders.

The rows live under partitions no member's inbox can name, like the digest rows,
which keeps the pending state inside the grant the views image and the notify
consumer already hold. The table's TTL drops a reminder nothing ever delivered.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Literal
from uuid import uuid4

from boto3.dynamodb.conditions import Attr, Key
from pydantic import BaseModel, Field, model_validator
from webbpulse.dynamodb import ConditionFailed, Repository

from app.common.db.dynamo.base import as_item, utc_now
from app.common.db.dynamo.leased_markers import LeasedMarkers, attempts_of

DUE_PARTITION = "issue_reminder#due"

_PENDING_PREFIX = "issue_reminder#"

REMINDER_GRACE = timedelta(days=7)
"""How long a reminder survives past its moment before the table TTL drops it unsent."""


ReminderEntity = Literal["issue", "project", "initiative", "document"]
"""The kinds of subject a reminder may be set on."""

REMINDER_ENTITIES: tuple[str, ...] = ("issue", "project", "initiative", "document")


def subject_key(entity_type: str, entity_id: str) -> str:
    """The sort key one subject's pending reminder is filed under: a bare id for an issue, typed for the rest."""
    return entity_id if entity_type == "issue" else f"{entity_type}#{entity_id}"


def _split_subject(key: str) -> tuple[str, str]:
    """The entity type and id a subject key names, an untyped key being an issue."""
    head, _, tail = key.partition("#")
    if tail and head in REMINDER_ENTITIES:
        return head, tail
    return "issue", key


def _legacy_fields(data: Any) -> Any:
    """Fill the entity type and id of a stored row from its `issue_id`, for rows written before they existed."""
    if not isinstance(data, dict) or data.get("entity_id"):
        return data
    entity_type, entity_id = _split_subject(str(data.get("issue_id") or ""))
    return {**data, "entity_type": entity_type, "entity_id": entity_id}


def reminder_partition(workspace_id: str, user_id: str) -> str:
    """The partition one member's pending reminders in one workspace live in."""
    return f"{_PENDING_PREFIX}{workspace_id}#{user_id}"


def _stamp(moment: datetime) -> str:
    """One moment as the fixed-width UTC string the due markers sort and compare by."""
    return moment.astimezone(timezone.utc).isoformat(timespec="microseconds")


def _marker(reminder: "IssueReminder") -> str:
    """The due partition sort key one reminder is filed under."""
    return f"{_stamp(reminder.remind_at)}#{reminder.workspace_id}#{reminder.user_id}#{reminder.subject}"


def _expiry(remind_at: datetime) -> int:
    """The TTL stamp for a reminder due at `remind_at`."""
    return int((remind_at + REMINDER_GRACE).timestamp())


class IssueReminder(BaseModel):
    """One pending reminder: who asked, about which subject, and when it is due."""

    workspace_id: str
    user_id: str
    entity_type: ReminderEntity = "issue"
    entity_id: str
    remind_at: datetime
    created_at: datetime

    @model_validator(mode="before")
    @classmethod
    def fill_legacy(cls, data: Any) -> Any:
        """Read a row written before reminders named their entity type and id."""
        return _legacy_fields(data)

    @property
    def subject(self) -> str:
        """The sort key this reminder's pending row is filed under."""
        return subject_key(self.entity_type, self.entity_id)

    @property
    def issue_id(self) -> str:
        """The issue this reminder is about, or empty for any other kind of subject."""
        return self.entity_id if self.entity_type == "issue" else ""


class DueReminder(BaseModel):
    """One due marker the scheduled tick hands to delivery, with the token this read would claim it under."""

    workspace_id: str
    user_id: str
    entity_type: ReminderEntity = "issue"
    entity_id: str
    remind_at: datetime
    marker: str
    attempts: int = 0
    claim_token: str = Field(default_factory=lambda: uuid4().hex)

    @model_validator(mode="before")
    @classmethod
    def fill_legacy(cls, data: Any) -> Any:
        """Read a row written before reminders named their entity type and id."""
        return _legacy_fields(data)

    @property
    def subject(self) -> str:
        """The sort key the pending row this marker stands for is filed under."""
        return subject_key(self.entity_type, self.entity_id)

    @property
    def issue_id(self) -> str:
        """The issue this marker is about, or empty for any other kind of subject."""
        return self.entity_id if self.entity_type == "issue" else ""


class IssueReminderStore:
    """Writes, lists and cancels reminders, and hands due ones to the tick."""

    def __init__(self, repository: Repository) -> None:
        """Share the `inbox` table's package repository."""
        self._repository = repository
        self._markers = LeasedMarkers(repository)

    def get(self, workspace_id: str, user_id: str, entity_id: str, entity_type: str = "issue") -> IssueReminder | None:
        """One member's pending reminder on one subject, an issue unless `entity_type` says otherwise, or `None`."""
        if not workspace_id or not user_id or not entity_id:
            return None
        item = self._repository.get(
            {
                "ws_user": reminder_partition(workspace_id, user_id),
                "notification_id": subject_key(entity_type, entity_id),
            },
            consistent=True,
        )
        return IssueReminder.model_validate(dict(item)) if item is not None else None

    def list(self, workspace_id: str, user_id: str) -> list[IssueReminder]:
        """Every pending reminder of one member in one workspace, soonest first."""
        items: Iterable[Any] = self._repository.iter_query(
            Key("ws_user").eq(reminder_partition(workspace_id, user_id)), consistent=True
        )
        reminders = [IssueReminder.model_validate(dict(item)) for item in items]
        return sorted(reminders, key=lambda reminder: (reminder.remind_at, reminder.subject))

    def set(
        self,
        workspace_id: str,
        user_id: str,
        entity_id: str,
        remind_at: datetime,
        now: datetime | None = None,
        entity_type: ReminderEntity = "issue",
    ) -> IssueReminder:
        """Set one member's reminder on one subject, replacing any reminder already there.

        The due marker is written before the pending row, so a reminder that is
        listed always has a marker to be delivered by. A replaced reminder's old
        marker is deleted after, and a marker left behind by a failure part way is
        dropped at delivery because its moment no longer matches the pending row.
        """
        previous = self.get(workspace_id, user_id, entity_id, entity_type)
        reminder = IssueReminder(
            workspace_id=workspace_id,
            user_id=user_id,
            entity_type=entity_type,
            entity_id=entity_id,
            remind_at=remind_at,
            created_at=now or utc_now(),
        )
        expiry = _expiry(remind_at)
        marker = _marker(reminder)
        self._repository.put(
            {
                "ws_user": DUE_PARTITION,
                "notification_id": marker,
                "workspace_id": workspace_id,
                "user_id": user_id,
                "issue_id": reminder.subject,
                "entity_type": entity_type,
                "entity_id": entity_id,
                "remind_at": _stamp(remind_at),
                "expires_at": expiry,
            }
        )
        self._repository.put(
            as_item(
                reminder,
                ws_user=reminder_partition(workspace_id, user_id),
                notification_id=reminder.subject,
                issue_id=reminder.subject,
                remind_at=_stamp(remind_at),
                expires_at=expiry,
            )
        )
        if previous is not None and _marker(previous) != marker:
            self._repository.delete({"ws_user": DUE_PARTITION, "notification_id": _marker(previous)})
        return reminder

    def cancel(self, workspace_id: str, user_id: str, entity_id: str, entity_type: str = "issue") -> bool:
        """Cancel one member's reminder on one subject, reporting whether one was pending."""
        reminder = self.get(workspace_id, user_id, entity_id, entity_type)
        if reminder is None:
            return False
        self._repository.delete({"ws_user": DUE_PARTITION, "notification_id": _marker(reminder)})
        self._repository.delete(
            {"ws_user": reminder_partition(workspace_id, user_id), "notification_id": reminder.subject}
        )
        return True

    def due(self, cutoff: datetime, *, limit: int) -> list[DueReminder]:
        """The oldest reminders due at or before `cutoff` and not claimed then, at most `limit` of them.

        One waiting to be retried is passed over, so it never keeps a newer one out.
        """
        items = self._markers.ready(
            Key("ws_user").eq(DUE_PARTITION) & Key("notification_id").lte(f"{_stamp(cutoff)}~"), cutoff, limit=limit
        )
        return [
            DueReminder.model_validate(
                {
                    "workspace_id": str(item["workspace_id"]),
                    "user_id": str(item["user_id"]),
                    "issue_id": str(item.get("issue_id") or ""),
                    "entity_type": str(item.get("entity_type") or "issue"),
                    "entity_id": str(item.get("entity_id") or ""),
                    "remind_at": datetime.fromisoformat(str(item["remind_at"])),
                    "marker": str(item["notification_id"]),
                    "attempts": attempts_of(item),
                }
            )
            for item in items
        ]

    def claim(self, due: DueReminder, now: datetime | None = None) -> bool:
        """Lease one due marker to this tick, answering whether it was free to take.

        The lease keeps two overlapping ticks from delivering the same reminder
        twice. The marker stays until `finish`, so a tick killed in between is
        retried once the lease runs out.
        """
        return self._markers.claim(self._marker_key(due), due.claim_token, now or utc_now(), due.attempts)

    def set_aside(self, due: DueReminder, now: datetime) -> bool:
        """Stop retrying a reminder that is out of attempts, answering whether this call did so.

        The pending row stays until its TTL, so the member still sees it and may set it again.
        """
        return self._markers.set_aside(self._marker_key(due), now)

    def _marker_key(self, due: DueReminder) -> dict[str, str]:
        """The primary key of one due marker."""
        return {"ws_user": DUE_PARTITION, "notification_id": due.marker}

    def finish(self, due: DueReminder) -> None:
        """Drop a handled reminder: its pending row, unless it was reset meanwhile, then its marker.

        The row's delete is conditional on it still being due at the handled moment,
        so a member who moved the reminder while it was being delivered keeps the new
        one. The marker goes last, so a tick killed in between handles it again.
        """
        try:
            self._repository.delete(
                {"ws_user": reminder_partition(due.workspace_id, due.user_id), "notification_id": due.subject},
                condition=Attr("remind_at").eq(_stamp(due.remind_at)),
            )
        except ConditionFailed:
            pass
        self._markers.finish(self._marker_key(due), due.claim_token)

    def delete_all(self, workspace_id: str, user_id: str) -> int:
        """Delete every reminder of one member in one workspace, markers included, for the purges."""
        reminders = self.list(workspace_id, user_id)
        if not reminders:
            return 0
        self._repository.delete_many(
            [{"ws_user": DUE_PARTITION, "notification_id": _marker(reminder)} for reminder in reminders]
        )
        return self._repository.delete_many(
            [
                {"ws_user": reminder_partition(workspace_id, user_id), "notification_id": reminder.subject}
                for reminder in reminders
            ]
        )

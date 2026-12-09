"""When a GitHub delivery's event happened, read from its signed payload, and whether that is too long ago.

The receiver claims a delivery's id and body digest for `MAX_DELIVERY_AGE`. Once
that window passes a captured signed body could be replayed and would pass both
claims, so a delivery whose own event time is older than the window is refused.
The time is read from a field GitHub sets, never one the sender chooses, and only
for actions that move it: a deletion, a dismissal or a rerequest carries the time of
the object's last change, not of the event, so those are left to the claims, as is
every event with no time field at all. Such deliveries change nothing a replay
could repeat harmfully.

WebbPulse Terraform keeps the same check in `backend/app/common/github/webhooks.py`
for the three events it consumes.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

MAX_DELIVERY_AGE = timedelta(days=3)
"""GitHub's redelivery window, and how long the receiver's claims last."""


@dataclass(frozen=True)
class EventTimeField:
    """Where one event carries the time GitHub recorded it, and for which actions that time is the event's.

    Attributes:
        holder: The top level payload key of the object holding the time.
        field: The time field on that object.
        actions: The actions whose deliveries set the field, or `None` for every action.
    """

    holder: str
    field: str
    actions: frozenset[str] | None = None


EVENT_TIME_FIELDS: Mapping[str, tuple[EventTimeField, ...]] = {
    "push": (EventTimeField("repository", "pushed_at"),),
    "pull_request": (
        EventTimeField(
            "pull_request",
            "updated_at",
            frozenset(
                {
                    "opened",
                    "edited",
                    "closed",
                    "reopened",
                    "synchronize",
                    "ready_for_review",
                    "converted_to_draft",
                    "review_requested",
                    "review_request_removed",
                    "labeled",
                    "unlabeled",
                    "assigned",
                    "unassigned",
                }
            ),
        ),
    ),
    "issues": (
        EventTimeField(
            "issue",
            "updated_at",
            frozenset(
                {
                    "opened",
                    "edited",
                    "closed",
                    "reopened",
                    "labeled",
                    "unlabeled",
                    "assigned",
                    "unassigned",
                    "milestoned",
                    "demilestoned",
                }
            ),
        ),
    ),
    "issue_comment": (EventTimeField("comment", "updated_at", frozenset({"created", "edited"})),),
    "pull_request_review": (EventTimeField("review", "submitted_at", frozenset({"submitted"})),),
    "check_run": (
        EventTimeField("check_run", "started_at", frozenset({"created"})),
        EventTimeField("check_run", "completed_at", frozenset({"completed"})),
    ),
    "deployment_status": (EventTimeField("deployment_status", "updated_at", frozenset({"created"})),),
    "release": (EventTimeField("release", "published_at", frozenset({"published"})),),
}
"""The time field each consumed event carries. `installation`, `installation_repositories`,
`repository`, `create`, `label` and `ping` carry none and are left to the claims."""


def _timestamp(raw: object) -> datetime | None:
    """A payload time as an aware datetime.

    Args:
        raw: An ISO 8601 string, or epoch seconds as `push` sends `pushed_at`.

    Returns:
        The time in UTC, or `None` for anything unreadable.
    """
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int | float):
        try:
            return datetime.fromtimestamp(raw, UTC)
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(raw, str) and raw:
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    return None


def event_time(event: str, payload: object) -> datetime | None:
    """When GitHub says the delivered event happened.

    Args:
        event: The `X-GitHub-Event` name.
        payload: The parsed, signature verified body.

    Returns:
        The event's time, or `None` when the event or its action carries none, or the
        field is missing or unreadable.
    """
    if not isinstance(payload, Mapping):
        return None
    action = payload.get("action")
    for spec in EVENT_TIME_FIELDS.get(event, ()):
        if spec.actions is not None and action not in spec.actions:
            continue
        holder = payload.get(spec.holder)
        if isinstance(holder, Mapping):
            return _timestamp(holder.get(spec.field))
        return None
    return None


def is_stale(event: str, payload: object, now: datetime | None = None) -> bool:
    """Whether a delivery's event happened longer ago than `MAX_DELIVERY_AGE`.

    A delivery with no readable event time is not stale: it is left to the delivery
    id and body digest claims.

    Args:
        event: The `X-GitHub-Event` name.
        payload: The parsed, signature verified body.
        now: The current time, defaulting to the clock.

    Returns:
        True when the event time is known and older than the window.
    """
    happened = event_time(event, payload)
    if happened is None:
        return False
    return (now or datetime.now(UTC)) - happened > MAX_DELIVERY_AGE

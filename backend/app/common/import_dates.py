"""The dates an imported issue brings with it, shared by every issue importer.

An importer writes an issue the way a person would, and the SLA stamping fills
in the moment of the write for a started, completed or cancelled issue that
carries no date. The source knows better, so each importer reads its dates into
a `SourceDates` and writes through `stamp_new_issue` or `stamp_reimport` instead
of calling `apply_sla` itself.

A later import of the same source corrects what an earlier one stamped, but
must not undo what happened in Standupless since. The issue's history tells the
two apart: an import records no status or archive row, and every other write of
either does. Where there is such a row the later move wins, the source's when its
own date is newer than the row and Standupless's otherwise.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any, Optional

from app.common.db.dynamo.base import utc_now

if TYPE_CHECKING:
    from app.common.db.dynamo.activity import Activity
    from app.common.db.dynamo.issues import Issue

ARCHIVE_KINDS: frozenset[str] = frozenset({"archived", "unarchived"})
"""The history rows that say an issue was archived or restored in Standupless."""

DATED_FIELDS: tuple[str, ...] = ("status_id", "started_at", "completed_at", "cancelled_at", "archived_at")
"""The issue fields a later import may correct only after reading the issue's history."""


@dataclass(frozen=True)
class SourceDates:
    """When the source says an issue was started, finished and archived, each `None` when it does not say.

    `finished_at` is the completion or the cancellation: which of the two it is
    follows from the status the issue lands in.
    """

    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None
    archived_at: Optional[datetime] = None

    def until(self, now: datetime) -> SourceDates:
        """These dates with none later than `now`, so a skewed source clock never dates an issue in the future."""
        return SourceDates(
            *(min(value, now) if value else None for value in (self.started_at, self.finished_at, self.archived_at))
        )

    def known_by(self, now: datetime) -> SourceDates:
        """These dates with any later than `now` left out, so a future date reads the same on every later import."""
        return SourceDates(
            *(
                value if value and value <= now else None
                for value in (self.started_at, self.finished_at, self.archived_at)
            )
        )

    def moved_after(self, moment: datetime) -> bool:
        """Whether the source started or finished the issue after `moment`."""
        return any(value is not None and value > moment for value in (self.started_at, self.finished_at))


def stamp_new_issue(repositories: Any, issue: Issue, dates: SourceDates) -> None:
    """Give a new imported issue the source's dates in place, then its SLA timer.

    A finished date the issue's status does not call for is dropped, and a
    started or finished issue the source has no date for is stamped with now.

    Args:
        repositories: The import's repository bundle.
        issue: The issue about to be created.
        dates: What the source says about it.
    """
    from app.common.sla import apply_sla

    now = utc_now()
    known = dates.until(now)
    issue.started_at = known.started_at
    issue.completed_at = known.finished_at
    issue.cancelled_at = known.finished_at
    issue.archived_at = known.archived_at
    apply_sla(repositories, None, issue, now)


def stamp_reimport(repositories: Any, existing: Issue, updated: Issue, dates: SourceDates) -> None:
    """Correct the dates of an issue imported before in place, keeping later changes made in Standupless.

    A source date still in the future says nothing yet, so the stored date stays
    and it never outranks a change made here. A future archive date still means
    archived: an archived issue keeps its date and a live one is archived now.

    Args:
        repositories: The import's repository bundle.
        existing: The stored issue.
        updated: The issue about to replace it, in the status the source has it in.
        dates: What the source says about it.
    """
    from app.common.sla import apply_sla, stamp_completion

    now = utc_now()
    known = dates.known_by(now)
    updated.started_at = known.started_at or existing.started_at
    updated.completed_at = known.finished_at or existing.completed_at
    updated.cancelled_at = known.finished_at or existing.cancelled_at
    updated.archived_at = known.archived_at or (existing.archived_at or now if dates.archived_at else None)
    status = repositories.team_config.get_status(updated.workspace_id, updated.team_id, updated.status_id)
    stamp_completion(updated, status.category if status is not None else "", now)
    if any(getattr(existing, name) != getattr(updated, name) for name in DATED_FIELDS):
        moved, archived = _changes_here(repositories, existing)
        if moved is not None and not known.moved_after(moved.created_at):
            updated.status_id = existing.status_id
            updated.started_at = existing.started_at
            updated.completed_at = existing.completed_at
            updated.cancelled_at = existing.cancelled_at
        if archived is not None and not _archived_later(known, archived):
            updated.archived_at = existing.archived_at
    apply_sla(repositories, existing, updated, now)


def _archived_later(dates: SourceDates, row: Activity) -> bool:
    """Whether the source's archive date replaces the one behind `row`.

    It does when it is the later of the two, or when `row` is the sweep that
    archives old finished issues, which is nobody's choice.
    """
    if dates.archived_at is None:
        return False
    return row.actor_kind == "system" or dates.archived_at > row.created_at


def _changes_here(repositories: Any, issue: Issue) -> tuple[Optional[Activity], Optional[Activity]]:
    """The latest status change and the latest archive or restore in an issue's history, `None` for none."""
    from app.common.db.dynamo.activity import as_activity

    moved: Optional[Activity] = None
    archived: Optional[Activity] = None
    start_key: Optional[dict[str, Any]] = None
    while moved is None or archived is None:
        page = repositories.activity.list_for_issue(issue.workspace_id, issue.issue_id, start_key=start_key)
        for row in map(as_activity, page.items):
            if moved is None and row.kind == "field_changed" and row.field == "status_id":
                moved = row
            elif archived is None and row.kind in ARCHIVE_KINDS:
                archived = row
        start_key = page.last_evaluated_key
        if not start_key:
            break
    return moved, archived

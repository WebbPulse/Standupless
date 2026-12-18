"""Maintained issue counts: what each issue contributes, and how a stream record moves them.

Every live issue counts once in its team's row and once in each of its team's
slices it belongs to: its assignee's, its creator's and its project's. Within a
row it adds one to `triage` while it awaits triage, and otherwise one to `total`
and one to its status. An archived or deleted issue counts nowhere, so archiving,
deleting, restoring and unarchiving are all moves like any other.

The issues table stream is the one place every writer passes, the API, imports,
GitHub sync and MCP tools alike, so the counts move there. `ADD` is not
idempotent, so each record moves its rows in one transaction that also claims the
record's `eventID`: a redelivery finds the claim taken and the whole transaction
is refused, never applied twice. A team whose count row has not been seeded is
left alone, and a reader falls back for it until the backfill seeds it.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from webbpulse.dynamodb import TransactionCanceled
from webbpulse.events import deserialize_image

from app.common.api.dependencies.repositories import Repositories
from app.common.db.dynamo.counters import (
    COUNT_PRIVATE_ATTRIBUTE,
    COUNT_TOTAL_ATTRIBUTE,
    COUNT_TRIAGE_ATTRIBUTE,
    IssueCountScope,
    scope_count_key,
    status_count_attribute,
    team_count_key,
)

_log = logging.getLogger(__name__)

IDEMPOTENCY_SCOPE = "issue-counts"
"""The idempotency scope each record's count move is claimed under."""

CLAIM_TTL_SECONDS = 2 * 24 * 60 * 60
"""How long a claim is held: past the stream's 24 hour retention, so no redelivery outlives it."""

RowKey = tuple[str, str]
"""One count row: the team it belongs to and its sort key."""


@dataclass(frozen=True)
class CountedIssue:
    """What one live issue contributes to the counts.

    `bucket` is the attribute it adds one to besides `total`: its status, or
    `triage` while it awaits triage, which adds nothing to `total`.
    """

    team_id: str
    bucket: str
    assignee_id: str
    creator_id: str
    project_id: str
    private: bool = False

    def rows(self) -> list[RowKey]:
        """Every count row this issue adds to: its team's, then each slice it falls in."""
        slices: list[tuple[IssueCountScope, str]] = [
            ("assignee", self.assignee_id),
            ("creator", self.creator_id),
            ("project", self.project_id),
        ]
        keys = [(self.team_id, team_count_key(self.team_id))]
        keys.extend(
            (self.team_id, scope_count_key(self.team_id, scope, subject)) for scope, subject in slices if subject
        )
        return keys

    def attributes(self) -> list[str]:
        """The attributes this issue adds one to in each of its rows."""
        if self.bucket == COUNT_TRIAGE_ATTRIBUTE:
            return [COUNT_TRIAGE_ATTRIBUTE]
        if self.private:
            return [COUNT_TOTAL_ATTRIBUTE, self.bucket, COUNT_PRIVATE_ATTRIBUTE]
        return [COUNT_TOTAL_ATTRIBUTE, self.bucket]


def _text(image: Mapping[str, Any], name: str) -> str:
    """One attribute of an image as a string, empty when it is absent or null."""
    value = image.get(name)
    return str(value).strip() if value is not None else ""


def counted_issue(image: Mapping[str, Any]) -> CountedIssue | None:
    """What one issue image contributes, or `None` when it counts nowhere.

    An empty image, an archived or deleted issue, and a row with no team or
    status count nowhere.
    """
    team_id = _text(image, "team_id")
    status_id = _text(image, "status_id")
    if not image or not team_id or not _text(image, "issue_id"):
        return None
    if _text(image, "archived_at") or _text(image, "deleted_at"):
        return None
    in_triage = image.get("in_triage") is True
    if not in_triage and not status_id:
        return None
    return CountedIssue(
        team_id=team_id,
        bucket=COUNT_TRIAGE_ATTRIBUTE if in_triage else status_count_attribute(status_id),
        assignee_id=_text(image, "assignee_id"),
        creator_id=_text(image, "created_by"),
        project_id=_text(image, "project_id"),
        private=image.get("private") is True,
    )


def count_deltas(old: CountedIssue | None, new: CountedIssue | None) -> dict[RowKey, dict[str, int]]:
    """The signed change to each count row that moving an issue from `old` to `new` makes.

    Rows and attributes whose change nets to zero are left out, so a write that
    touched nothing counted, such as a title edit, moves nothing.
    """
    deltas: dict[RowKey, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for issue, sign in ((old, -1), (new, 1)):
        if issue is None:
            continue
        for row in issue.rows():
            for attribute in issue.attributes():
                deltas[row][attribute] += sign
    moved: dict[RowKey, dict[str, int]] = {}
    for row, changes in deltas.items():
        kept = {attribute: amount for attribute, amount in changes.items() if amount}
        if kept:
            moved[row] = kept
    return moved


def record_deltas(record: Mapping[str, Any]) -> dict[RowKey, dict[str, int]]:
    """The count changes one live stream record makes, read from its two images."""
    return count_deltas(
        counted_issue(deserialize_image(record, "OldImage")),
        counted_issue(deserialize_image(record, "NewImage")),
    )


def _workspace_of(record: Mapping[str, Any]) -> str:
    """The workspace a record belongs to, from whichever image carries it."""
    for image in ("NewImage", "OldImage"):
        workspace_id = _text(deserialize_image(record, image), "workspace_id")
        if workspace_id:
            return workspace_id
    return ""


def _counted_teams(repositories: Repositories, workspace_id: str, teams: Iterable[str]) -> set[str]:
    """Which of the teams named have seeded count rows."""
    keys = {team_count_key(team_id): team_id for team_id in teams}
    found = repositories.counters.issue_counts(workspace_id, list(keys))
    return {keys[key] for key in found}


def move_counts(repositories: Repositories, record: Mapping[str, Any]) -> bool:
    """Move every count row one live stream record changed, at most once per record.

    The rows of teams whose counts are not seeded are skipped. The claim on the
    record's `eventID` rides in the same transaction as the moves, with a check
    that each team is still counted, so a redelivery, or a team purged since the
    read, refuses the whole write rather than double counting.

    Args:
        repositories: The consumer's repository bundle.
        record: One stream record, already passed through `live_view`.

    Returns:
        Whether any row moved.

    Raises:
        TransactionCanceled: When the write was cancelled for anything but a
            refused condition, such as contention, so the record is retried.
    """
    deltas = record_deltas(record)
    workspace_id = _workspace_of(record)
    event_id = str(record.get("eventID") or "")
    if not deltas or not workspace_id or not event_id:
        return False
    counted = _counted_teams(repositories, workspace_id, {team_id for team_id, _ in deltas})
    moving = {row: delta for row, delta in deltas.items() if row[0] in counted}
    if not moving:
        return False
    actions: list[Mapping[str, Any]] = [
        repositories.idempotency.claim_action(workspace_id, IDEMPOTENCY_SCOPE, event_id, ttl_seconds=CLAIM_TTL_SECONDS)
    ]
    for (team_id, counter_key), delta in sorted(moving.items()):
        actions.append(
            repositories.counters.move_issue_counts_action(
                workspace_id, counter_key, delta, require_existing=counter_key == team_count_key(team_id)
            )
        )
    team_rows = {counter_key for _, counter_key in moving}
    actions.extend(
        repositories.counters.counted_team_check(workspace_id, team_id)
        for team_id in sorted(counted)
        if team_count_key(team_id) not in team_rows
    )
    try:
        repositories.counters.transact_write(actions)
    except TransactionCanceled as exc:
        if exc.conditional_check_failed:
            return False
        raise
    _log.info(
        "Moved issue counts.",
        extra={"event": "issues.counts", "workspace_id": workspace_id, "rows": len(moving)},
    )
    return True

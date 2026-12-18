"""The maintained issue counts the rollup consumer moves from the issues stream.

Each transition an issue can make, create, a status, assignee, project or team
move, archive, restore, delete and undelete, has to leave every count row it
touches right, and a record delivered twice has to move them once.
"""

from __future__ import annotations

from typing import Any

import pytest
from boto3.dynamodb.types import TypeSerializer

from app.common.db.dynamo.counters import (
    EMPTY_ISSUE_COUNTS,
    IssueCounts,
    scope_count_key,
    team_count_key,
)
from app.common.issue_counts import count_deltas, counted_issue, move_counts
from app.common.trash_stream import live_view
from app.domains.issues.consumers.rollup import handle_record
from tests.domains.issues.conftest import OTHER_TEAM, TEAM

_SERIALIZER = TypeSerializer()

BASE: dict[str, Any] = {
    "issue_id": "I1",
    "team_id": TEAM,
    "status_id": "todo",
    "assignee_id": "alice",
    "created_by": "bob",
    "project_id": "P1",
    "in_triage": False,
}


def _image(attributes: dict[str, Any]) -> dict[str, Any]:
    """One stream image in DynamoDB's wire encoding, nulls left out."""
    return {name: _SERIALIZER.serialize(value) for name, value in attributes.items() if value is not None}


def _record(event_id: str, old: dict[str, Any] | None, new: dict[str, Any] | None) -> dict[str, Any]:
    """One issues stream record shaped the way Lambda delivers it."""
    dynamodb: dict[str, Any] = {"SequenceNumber": "1"}
    if old is not None:
        dynamodb["OldImage"] = _image(old)
    if new is not None:
        dynamodb["NewImage"] = _image(new)
    name = "MODIFY" if old is not None and new is not None else ("INSERT" if new is not None else "REMOVE")
    return {"eventName": name, "eventID": event_id, "dynamodb": dynamodb}


def _issue(workspace: str, **changes: Any) -> dict[str, Any]:
    """The base issue in `workspace` with `changes` applied."""
    return {**BASE, "workspace_id": workspace, **changes}


def _seed(repositories: Any, workspace: str, *teams: str) -> None:
    """Start the named teams' counts at zero, as team creation does."""
    repositories.counters.transact_write(
        [repositories.counters.seed_team_issue_counts_action(workspace, team) for team in teams]
    )


def _counts(repositories: Any, workspace: str, key: str) -> IssueCounts:
    """One count row as stored, the empty counts when it is absent."""
    return repositories.counters.issue_counts(workspace, [key]).get(key, EMPTY_ISSUE_COUNTS)


def _apply(repositories: Any, record: dict[str, Any]) -> bool:
    """Move the counts for one record the way the consumer sees it, after the trash rewrite."""
    seen = live_view(record)
    return seen is not None and move_counts(repositories, seen)


def test_a_status_move_shifts_one_status_and_keeps_the_total() -> None:
    """Moving status changes only the two status buckets of every row."""
    old = counted_issue(BASE)
    new = counted_issue({**BASE, "status_id": "done"})

    deltas = count_deltas(old, new)

    assert deltas[(TEAM, team_count_key(TEAM))] == {"status#todo": -1, "status#done": 1}
    assert deltas[(TEAM, scope_count_key(TEAM, "assignee", "alice"))] == {"status#todo": -1, "status#done": 1}


def test_a_title_edit_moves_nothing() -> None:
    """A write that changes nothing counted produces no delta at all."""
    assert count_deltas(counted_issue(BASE), counted_issue({**BASE, "title": "new"})) == {}


def test_an_archived_or_deleted_issue_counts_nowhere() -> None:
    """Archive and trash take an issue out of every count."""
    assert counted_issue({**BASE, "archived_at": "2026-12-17T00:00:00+00:00"}) is None
    assert counted_issue({**BASE, "deleted_at": "2026-12-17T00:00:00+00:00"}) is None


def test_a_triage_issue_counts_in_triage_not_the_total() -> None:
    """An issue awaiting triage adds to `triage` alone."""
    issue = counted_issue({**BASE, "in_triage": True})

    assert issue is not None
    assert issue.attributes() == ["triage"]


@pytest.fixture
def seeded(repositories: Any, workspace: str) -> str:
    """The issues tenant with both teams' counts seeded."""
    _seed(repositories, workspace, TEAM, OTHER_TEAM)
    return workspace


def test_create_counts_the_issue_in_every_row(repositories: Any, seeded: str) -> None:
    """A new issue adds one to its team, assignee, creator and project rows."""
    assert _apply(repositories, _record("e1", None, _issue(seeded)))

    for key in (
        team_count_key(TEAM),
        scope_count_key(TEAM, "assignee", "alice"),
        scope_count_key(TEAM, "creator", "bob"),
        scope_count_key(TEAM, "project", "P1"),
    ):
        counts = _counts(repositories, seeded, key)
        assert (counts.total, counts.statuses) == (1, {"todo": 1})


def test_update_moves_status_assignee_and_project(repositories: Any, seeded: str) -> None:
    """One update moving status, assignee and project leaves each old row empty and each new row holding it."""
    created = _issue(seeded)
    moved = _issue(seeded, status_id="done", assignee_id="carol", project_id="P2")
    _apply(repositories, _record("e1", None, created))

    _apply(repositories, _record("e2", created, moved))

    team = _counts(repositories, seeded, team_count_key(TEAM))
    assert (team.total, team.statuses) == (1, {"todo": 0, "done": 1})
    assert _counts(repositories, seeded, scope_count_key(TEAM, "assignee", "alice")).total == 0
    assert _counts(repositories, seeded, scope_count_key(TEAM, "assignee", "carol")).total == 1
    assert _counts(repositories, seeded, scope_count_key(TEAM, "project", "P1")).total == 0
    assert _counts(repositories, seeded, scope_count_key(TEAM, "project", "P2")).statuses == {"done": 1}


def test_a_team_move_leaves_one_team_and_joins_the_other(repositories: Any, seeded: str) -> None:
    """Moving an issue between teams moves it between both teams' rows."""
    created = _issue(seeded)
    _apply(repositories, _record("e1", None, created))

    _apply(repositories, _record("e2", created, _issue(seeded, team_id=OTHER_TEAM)))

    assert _counts(repositories, seeded, team_count_key(TEAM)).total == 0
    assert _counts(repositories, seeded, team_count_key(OTHER_TEAM)).total == 1
    assert _counts(repositories, seeded, scope_count_key(OTHER_TEAM, "creator", "bob")).total == 1


def test_archive_and_restore_take_the_issue_out_and_back(repositories: Any, seeded: str) -> None:
    """Archiving subtracts the issue and unarchiving adds it back."""
    created = _issue(seeded)
    archived = _issue(seeded, archived_at="2026-12-17T00:00:00+00:00")
    _apply(repositories, _record("e1", None, created))

    _apply(repositories, _record("e2", created, archived))
    assert _counts(repositories, seeded, team_count_key(TEAM)).total == 0

    _apply(repositories, _record("e3", archived, created))
    assert _counts(repositories, seeded, team_count_key(TEAM)).total == 1


def test_delete_and_undelete_take_the_issue_out_and_back(repositories: Any, seeded: str) -> None:
    """A move into the trash subtracts the issue, a restore adds it back, and a purge moves nothing."""
    created = _issue(seeded)
    trashed = _issue(seeded, deleted_at="2026-12-17T00:00:00+00:00")
    _apply(repositories, _record("e1", None, created))

    _apply(repositories, _record("e2", created, trashed))
    assert _counts(repositories, seeded, team_count_key(TEAM)).total == 0

    _apply(repositories, _record("e3", trashed, created))
    assert _counts(repositories, seeded, team_count_key(TEAM)).total == 1

    _apply(repositories, _record("e4", created, trashed))
    assert not _apply(repositories, _record("e5", trashed, None))
    assert _counts(repositories, seeded, team_count_key(TEAM)).total == 0


def test_triage_accept_moves_triage_into_the_total(repositories: Any, seeded: str) -> None:
    """Accepting an issue out of triage moves it from `triage` to its status."""
    waiting = _issue(seeded, in_triage=True)
    _apply(repositories, _record("e1", None, waiting))
    assert _counts(repositories, seeded, team_count_key(TEAM)).triage == 1

    _apply(repositories, _record("e2", waiting, _issue(seeded)))

    team = _counts(repositories, seeded, team_count_key(TEAM))
    assert (team.triage, team.total) == (0, 1)


def test_a_redelivered_record_moves_the_counts_once(repositories: Any, seeded: str) -> None:
    """The claim on the event id keeps a retried record from counting twice."""
    record = _record("e1", None, _issue(seeded))

    assert _apply(repositories, record)
    assert not _apply(repositories, record)

    assert _counts(repositories, seeded, team_count_key(TEAM)).total == 1


def test_an_unseeded_team_is_left_alone(repositories: Any, workspace: str) -> None:
    """Until a team's counts are seeded nothing is written for it, so a reader falls back."""
    assert not _apply(repositories, _record("e1", None, _issue(workspace)))

    assert repositories.counters.issue_counts(workspace, [team_count_key(TEAM)]) == {}


def test_the_consumer_moves_counts_for_each_record(repositories: Any, seeded: str) -> None:
    """The rollup consumer's record handler moves the counts."""
    handle_record(repositories, _record("e1", None, _issue(seeded)))

    assert _counts(repositories, seeded, team_count_key(TEAM)).total == 1


def test_a_team_purge_removes_its_counts(repositories: Any, seeded: str) -> None:
    """Deleting a team's counters drops its count rows with them."""
    _apply(repositories, _record("e1", None, _issue(seeded)))

    repositories.counters.delete_for_team(seeded, TEAM)

    assert repositories.counters.team_issue_counts(seeded, TEAM) == {}


def test_a_private_ask_is_counted_as_private_too(repositories: Any, seeded: str) -> None:
    """A private ask adds to `private` as well, and making it public takes it back out."""
    asked = _issue(seeded, private=True)
    _apply(repositories, _record("e1", None, asked))
    assert _counts(repositories, seeded, team_count_key(TEAM)).private == 1

    _apply(repositories, _record("e2", asked, _issue(seeded)))

    team = _counts(repositories, seeded, team_count_key(TEAM))
    assert (team.total, team.private) == (1, 0)

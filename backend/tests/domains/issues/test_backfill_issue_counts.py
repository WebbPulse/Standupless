"""The backfill that seeds and recounts every team's maintained issue counts.

It must land the same counts the issues stream would have kept, seed teams
created before the counts existed, zero rows nothing counts in any more, retry
when a move races its write, and write nothing on a dry run.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.common.db.dynamo.counters import (
    EMPTY_ISSUE_COUNTS,
    IssueCounts,
    scope_count_key,
    team_count_key,
)
from scripts.backfill_issue_counts import run
from tests.domains.helpers import OWNER, sign_in
from tests.domains.issues.conftest import OTHER_TEAM, TEAM, create_issue


def _counts(repositories: Any, workspace: str, key: str) -> IssueCounts:
    """One count row as stored, the empty counts when it is absent."""
    return repositories.counters.issue_counts(workspace, [key]).get(key, EMPTY_ISSUE_COUNTS)


@pytest.fixture
def issues(client: TestClient, workspace: str, statuses: Any) -> dict[str, str]:
    """Three issues in `TEAM`, two assigned to the owner and one started, and one in `OTHER_TEAM`."""
    sign_in(client, OWNER)
    create_issue(client, workspace, title="One", assignee_id=OWNER)
    create_issue(client, workspace, title="Two", assignee_id=OWNER)
    started = create_issue(client, workspace, title="Three", status_id=statuses["started"].status_id)
    create_issue(client, workspace, team_id=OTHER_TEAM, title="There")
    return {"started": started["id"]}


def test_the_backfill_seeds_and_counts_every_team(
    repositories: Any, workspace: str, statuses: Any, issues: dict[str, str]
) -> None:
    """Teams with no count row get one holding what their issues hold, per status and per assignee."""
    tally = run(repositories.counters, repositories.issues, [(workspace, TEAM), (workspace, OTHER_TEAM)], dry_run=False)

    team = _counts(repositories, workspace, team_count_key(TEAM))
    assert (team.total, team.triage) == (3, 0)
    assert team.statuses[statuses["started"].status_id] == 1
    assert sum(team.statuses.values()) == 3
    assert _counts(repositories, workspace, scope_count_key(TEAM, "assignee", OWNER)).total == 2
    assert _counts(repositories, workspace, team_count_key(OTHER_TEAM)).total == 1
    assert (tally.teams, tally.seeded, tally.failed) == (2, 2, 0)


def test_a_dry_run_writes_nothing(repositories: Any, workspace: str, issues: dict[str, str]) -> None:
    """A dry run counts the rows it would write and leaves the table untouched."""
    tally = run(repositories.counters, repositories.issues, [(workspace, TEAM)], dry_run=True)

    assert tally.rows > 0
    assert repositories.counters.team_issue_counts(workspace, TEAM) == {}


def test_a_row_nothing_counts_in_any_more_is_zeroed(
    client: TestClient, repositories: Any, workspace: str, issues: dict[str, str]
) -> None:
    """A stale scope row the recount no longer reaches is written back to zero rather than left wrong."""
    stale = scope_count_key(TEAM, "project", "gone")
    repositories.counters.replace_issue_counts(
        workspace, stale, total=4, triage=0, statuses={"todo": 4}, seen_version=None
    )

    run(repositories.counters, repositories.issues, [(workspace, TEAM)], dry_run=False)

    row = _counts(repositories, workspace, stale)
    assert (row.total, sum(row.statuses.values())) == (0, 0)


def test_a_second_run_lands_the_same_counts(repositories: Any, workspace: str, issues: dict[str, str]) -> None:
    """The recount is idempotent: running it again rewrites each row to the same value."""
    run(repositories.counters, repositories.issues, [(workspace, TEAM)], dry_run=False)
    first = _counts(repositories, workspace, team_count_key(TEAM))

    tally = run(repositories.counters, repositories.issues, [(workspace, TEAM)], dry_run=False)

    again = _counts(repositories, workspace, team_count_key(TEAM))
    assert (again.total, again.statuses) == (first.total, first.statuses)
    assert tally.seeded == 0


def test_a_move_racing_the_write_is_retried(
    repositories: Any, workspace: str, issues: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A write refused because a move changed the row since it was read is recounted and lands on the retry."""
    original = repositories.counters.replace_issue_counts
    refused: list[str] = []

    def racing(*args: Any, **kwargs: Any) -> bool:
        """Refuse the first write, as a version conflict would, then write normally."""
        if not refused:
            refused.append(str(args[1]))
            return False
        return original(*args, **kwargs)

    monkeypatch.setattr(repositories.counters, "replace_issue_counts", racing)

    tally = run(repositories.counters, repositories.issues, [(workspace, TEAM)], dry_run=False)

    assert tally.conflicts == 1
    assert tally.failed == 0
    assert _counts(repositories, workspace, team_count_key(TEAM)).total == 3


def test_the_team_row_is_written_last(
    repositories: Any, workspace: str, issues: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The team row turns the stream on for the team, so it lands only after every scope row."""
    original = repositories.counters.replace_issue_counts
    order: list[str] = []

    def recorded(*args: Any, **kwargs: Any) -> bool:
        """Record which row is written, then write it."""
        order.append(str(args[1]))
        return original(*args, **kwargs)

    monkeypatch.setattr(repositories.counters, "replace_issue_counts", recorded)

    run(repositories.counters, repositories.issues, [(workspace, TEAM)], dry_run=False)

    assert order[-1] == team_count_key(TEAM)
    assert order.count(team_count_key(TEAM)) == 2


def test_the_run_settles_between_its_passes(repositories: Any, workspace: str, issues: dict[str, str]) -> None:
    """The second pass runs only after the settle step, which waits for the stream to catch up."""
    settled: list[bool] = []

    run(
        repositories.counters,
        repositories.issues,
        [(workspace, TEAM)],
        dry_run=False,
        settle=lambda: settled.append(True),
    )

    assert settled == [True]

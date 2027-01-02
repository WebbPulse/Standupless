"""Deliveries racing to write one pull request's state row (STUP-1139).

A race is made deterministic by running the rival delivery at the exact point
another one is exposed: after it read the row and before it writes, or after it
saved the row and before it copies the summary onto the links.
"""

from __future__ import annotations

from typing import Any, Callable

import pytest

from app.common.db.dynamo.github import CheckEntry, GithubRepository, PullRequestState
from app.domains.integrations import pr_status
from tests.domains.integrations.conftest import REPOSITORY_ID, WORKSPACE
from tests.domains.integrations.test_pr_checks_after_merge import stored_link
from tests.domains.integrations.test_pr_stacks import check, check_delivery, deliver, pull_request_delivery

NUMBER = 10

SHA = "sha10"


@pytest.fixture(autouse=True)
def waits(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Every pause taken between tries, recorded instead of slept."""
    taken: list[float] = []
    monkeypatch.setattr("time.sleep", taken.append)
    return taken


@pytest.fixture
def tracked(repositories: Any, installed: str, issue: Any, enqueued: list[Any], github_env: None) -> Any:
    """The repositories, with pull request 10 linked and one finished check on its head commit."""
    deliver(repositories, pull_request_delivery(NUMBER, "part-10", "main"))
    deliver(repositories, check_delivery(NUMBER, 1, "completed", "success"))
    return repositories


def row(repositories: Any) -> PullRequestState:
    """The stored state row of pull request 10."""
    state = repositories.github.get_pr_state(WORKSPACE, REPOSITORY_ID, NUMBER)
    assert state is not None
    return state


def write_check(repositories: Any, run_id: int, name: str, status: str, conclusion: str | None = None) -> None:
    """Fold one check run into pull request 10's row through the public update."""
    pr_status.update_state(
        repositories,
        WORKSPACE,
        REPOSITORY_ID,
        NUMBER,
        lambda state: pr_status.apply_check_run(state, check(run_id, name, status, conclusion, sha=SHA)),
        create=False,
    )


def after_reads(monkeypatch: pytest.MonkeyPatch, times: int, rival: Callable[[int], None]) -> None:
    """Run `rival` right after each of the next `times` outer reads of the row, before its reader can write."""
    original = GithubRepository.get_pr_state
    done = 0
    nested = False

    def read(self: GithubRepository, workspace_id: str, repository_id: str, number: int) -> PullRequestState | None:
        """Answer the row as it was before the rival moved it."""
        nonlocal done, nested
        state = original(self, workspace_id, repository_id, number)
        if not nested and done < times:
            done += 1
            nested = True
            try:
                rival(done)
            finally:
                nested = False
        return state

    monkeypatch.setattr(GithubRepository, "get_pr_state", read)


def test_two_concurrent_checks_are_both_saved_on_the_first_try(
    tracked: Any, monkeypatch: pytest.MonkeyPatch, waits: list[float]
) -> None:
    """Checks of different names on a tracked commit do not conflict, so neither waits nor retries."""
    monkeypatch.setattr(pr_status, "SAVE_ATTEMPTS", 1)
    after_reads(monkeypatch, 1, lambda _: write_check(tracked, 20, "lint", "completed", "success"))

    write_check(tracked, 30, "build", "completed", "failure")

    checks = row(tracked).checks[SHA]
    assert checks["lint"] == CheckEntry(check_run_id=20, status="completed", conclusion="success")
    assert checks["build"] == CheckEntry(check_run_id=30, status="completed", conclusion="failure")
    assert waits == []


def test_a_pull_request_update_outlasts_more_than_five_competing_checks(
    tracked: Any, monkeypatch: pytest.MonkeyPatch, waits: list[float]
) -> None:
    """A whole-row write beaten by a burst backs off within its bound and keeps every check that beat it."""
    after_reads(monkeypatch, 7, lambda turn: write_check(tracked, 100 + turn, f"check-{turn}", "completed", "success"))

    def retitle(state: PullRequestState) -> None:
        """Change a field only a whole-row write carries."""
        state.title = "renamed"

    pr_status.update_state(tracked, WORKSPACE, REPOSITORY_ID, NUMBER, retitle, create=False)

    state = row(tracked)
    assert state.title == "renamed"
    assert {f"check-{turn}" for turn in range(1, 8)} <= set(state.checks[SHA])
    assert len(waits) == 7
    assert all(0 <= wait <= pr_status.SAVE_MAX_DELAY for wait in waits)


@pytest.mark.parametrize(
    ("newer", "older"),
    [
        ((40, "completed", "failure"), (39, "completed", "success")),
        ((40, "completed", "success"), (40, "in_progress", None)),
    ],
    ids=["an earlier run", "an earlier status of the same run"],
)
def test_an_older_event_that_read_the_row_first_never_overwrites_a_newer_one(
    tracked: Any,
    monkeypatch: pytest.MonkeyPatch,
    newer: tuple[int, str, str | None],
    older: tuple[int, str, str | None],
) -> None:
    """The older delivery's stale read does not let its write land on top of the newer state."""
    after_reads(monkeypatch, 1, lambda _: write_check(tracked, newer[0], "lint", newer[1], newer[2]))

    write_check(tracked, older[0], "lint", older[1], older[2])

    assert row(tracked).checks[SHA]["lint"] == CheckEntry(
        check_run_id=newer[0], status=newer[1], conclusion=newer[2] or ""
    )


def test_a_late_copy_of_an_older_row_does_not_leave_the_link_behind(
    tracked: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A delivery that saved first but copied last still leaves the link showing the newest row."""
    original = pr_status.propagate
    raced = False

    def copy(repositories: Any, workspace_id: str, state: PullRequestState) -> int:
        """Let a whole rival delivery run between this delivery's save and its copy."""
        nonlocal raced
        if not raced:
            raced = True
            deliver(tracked, check_delivery(NUMBER, 50, "completed", "success"))
        return original(repositories, workspace_id, state)

    monkeypatch.setattr(pr_status, "propagate", copy)

    deliver(tracked, check_delivery(NUMBER, 50, "in_progress", None))

    assert raced
    assert pr_status.ci_state(row(tracked)) == "success"
    assert stored_link(tracked, NUMBER).ci_state == "success"


def test_a_write_that_loses_every_try_raises_after_a_bounded_wait(
    tracked: Any, monkeypatch: pytest.MonkeyPatch, waits: list[float], caplog: pytest.LogCaptureFixture
) -> None:
    """Running out of tries surfaces the failure, so the queue still gets to redeliver the event."""
    tries: list[int] = []

    def lose(self: GithubRepository, state: PullRequestState, *, expected_version: int) -> bool:
        """Lose every race."""
        tries.append(expected_version)
        return False

    monkeypatch.setattr(GithubRepository, "save_pr_state", lose)

    with pytest.raises(RuntimeError, match="kept losing its race"):
        deliver(tracked, pull_request_delivery(NUMBER, "part-10", "main", updated_at="2026-10-01T11:00:00Z"))

    assert len(tries) == pr_status.SAVE_ATTEMPTS
    assert len(waits) == pr_status.SAVE_ATTEMPTS - 1
    assert sum(waits) < 3
    assert "integrations.pr_state_contended" in [getattr(record, "event", "") for record in caplog.records]


def test_a_storage_fault_is_raised_at_once(tracked: Any, monkeypatch: pytest.MonkeyPatch, waits: list[float]) -> None:
    """Only a lost race is retried; any other failure reaches the caller on the first try."""

    def fail(self: GithubRepository, state: PullRequestState, sha: str, name: str, entry: CheckEntry) -> None:
        """Fail the way an unavailable table does."""
        raise ConnectionError("table unavailable")

    monkeypatch.setattr(GithubRepository, "merge_pr_check", fail)

    with pytest.raises(ConnectionError, match="table unavailable"):
        write_check(tracked, 60, "lint", "completed", "success")

    assert waits == []

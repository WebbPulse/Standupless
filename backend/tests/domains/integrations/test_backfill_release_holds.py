"""The one-off backfill of the held open flag onto issues released before it existed, against moto."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from webbpulse.dynamodb import ReadOnlyTable

from app.common.db.dynamo.github import link_key
from scripts.backfill_release_holds import main, open_repositories, run
from tests.domains.integrations.conftest import REPOSITORY_FULL_NAME, WORKSPACE, PullRequestCommits
from tests.domains.integrations.test_events_consumer import (
    merge_into_staging,
    merge_promotion,
    preset,
    status_ids,
)
from tests.domains.integrations.test_pr_stacks import ISSUE_ID, link

__all__ = ["preset", "status_ids"]

BROKEN_ID = "00000000-broken-issue"
"""An issue whose stored row does not parse."""

START = datetime(2026, 12, 1, tzinfo=timezone.utc)
"""When the issue entered On Staging; each pull request merges some hours later."""


def store(repositories: Any, number: int, *, hour: int, **changes: Any) -> None:
    """Write one link straight to the table, by default a `Refs` merge into staging at `hour`."""
    fields: dict[str, Any] = {
        "pr_state": "merged",
        "base_ref": "staging",
        "holds_on_merge": True,
        "names_bare": False,
        "pr_updated_ms": int((START + timedelta(hours=hour)).timestamp() * 1000),
    }
    repositories.github.put_link(link(number, f"slice-{number}").model_copy(update=fields | changes))


def release(repositories: Any, number: int = 90, *, hour: int = 10, **changes: Any) -> None:
    """Write the link of a release from staging into main."""
    store(repositories, number, hour=hour, **({"base_ref": "main", "head_ref": "staging"} | changes))


def row(repositories: Any) -> Any:
    """The seeded issue as stored."""
    return repositories.issues.get(WORKSPACE, ISSUE_ID)


def enter(repositories: Any, status_id: str, at: datetime = START) -> None:
    """Put the seeded issue in a status it entered at `at`."""
    repositories.issues.replace(row(repositories).model_copy(update={"status_id": status_id, "status_changed_at": at}))


@pytest.fixture
def staged(repositories: Any, installed: str, issue: Any, preset: dict[str, str]) -> dict[str, str]:
    """The seeded issue On Staging, under rules that finish it on a merge into main."""
    enter(repositories, preset["On Staging"])
    return preset


def flags(repositories: Any) -> dict[str, int]:
    """Run for real over the seeded workspace, checking the stored flag agrees with the count."""
    counts = run(repositories, [WORKSPACE], write=True)
    assert (row(repositories).release_held_by is not None) == (counts["written"] == 1)
    return dict(counts)


def test_a_dry_run_lists_the_issue_and_its_release_and_writes_nothing(
    repositories: Any, staged: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    """The command line names the key and the release, and leaves the row as it was without `--write`."""
    from app.common.core.config import settings

    store(repositories, 10, hour=1)
    release(repositories)
    before = row(repositories)

    stage = settings.dynamodb_table_prefix.removeprefix("standupless-")
    assert main(["--stage", stage, "--workspace", WORKSPACE, "--list-keys", WORKSPACE]) == 0

    listed, total = capsys.readouterr().out.strip().splitlines()
    assert listed == (
        f"flag issue={before.key} release={REPOSITORY_FULL_NAME}#90 released_at=2026-12-01T10:00:00+00:00"
    )
    assert (
        total
        == "dry-run workspaces=1 to_flag=1 moved_since=0 unsure=0 written=0 unreadable_workspaces=0 unreadable_issues=0"
    )
    assert row(repositories) == before
    assert row(repositories).read_revision() == before.read_revision()


def test_a_workspace_nobody_asked_to_list_is_only_counted(
    repositories: Any, staged: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    """Without `--list-keys` the output names no issue, release or workspace."""
    from app.common.core.config import settings

    store(repositories, 10, hour=1)
    release(repositories)

    assert main(["--stage", settings.dynamodb_table_prefix.removeprefix("standupless-")]) == 0

    assert capsys.readouterr().out == (
        "dry-run workspaces=1 to_flag=1 moved_since=0 unsure=0 written=0 unreadable_workspaces=0 unreadable_issues=0\n"
    )


def test_an_unreadable_link_is_counted_and_never_printed(
    repositories: Any, staged: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    """A link that does not parse skips its own workspace only, and its title stays out of the output."""
    from app.common.core.config import settings

    store(repositories, 10, hour=1)
    release(repositories)
    rows = repositories.github._repository
    stored = rows.get({"workspace_id": WORKSPACE, "github_key": link_key(f"PR_10#{ISSUE_ID}")})
    other = {"workspace_id": "other-workspace", "ws_issue": f"other-workspace#{ISSUE_ID}"}
    rows.put({**stored, **other, "pr_title": ["Secret pull request"]})

    stage = settings.dynamodb_table_prefix.removeprefix("standupless-")
    assert main(["--stage", stage, "--workspace", "other-workspace", "--workspace", WORKSPACE]) == 1

    printed = capsys.readouterr()
    assert printed.out == (
        "dry-run workspaces=2 to_flag=1 moved_since=0 unsure=0 written=0 unreadable_workspaces=1 unreadable_issues=0\n"
    )
    assert "Secret" not in printed.err


def test_an_unreadable_issue_is_counted_and_never_printed(
    repositories: Any, staged: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    """An issue that does not parse is passed over, the next one is judged, and its title is not printed."""
    from app.common.core.config import settings

    store(repositories, 10, hour=1)
    release(repositories)
    broken = f"PR_1#{BROKEN_ID}"
    store(
        repositories,
        1,
        hour=1,
        issue_id=BROKEN_ID,
        link_id=broken,
        github_key=link_key(broken),
        ws_issue=f"{WORKSPACE}#{BROKEN_ID}",
    )
    rows = repositories.issues._repository
    stored = rows.get({"workspace_id": WORKSPACE, "issue_id": ISSUE_ID})
    rows.put({**stored, "issue_id": BROKEN_ID, "title": ["Secret issue"]})

    stage = settings.dynamodb_table_prefix.removeprefix("standupless-")
    assert main(["--stage", stage, "--workspace", WORKSPACE]) == 1

    printed = capsys.readouterr()
    assert printed.out == (
        "dry-run workspaces=1 to_flag=1 moved_since=0 unsure=0 written=0 unreadable_workspaces=0 unreadable_issues=1\n"
    )
    assert "Secret" not in printed.err


def test_a_dry_run_holds_no_repository_that_can_write(repositories: Any, staged: dict[str, str]) -> None:
    """Even told to write, a dry run's repositories refuse, so no path through it can change a row."""
    store(repositories, 10, hour=1)
    release(repositories)

    with pytest.raises(ReadOnlyTable):
        run(open_repositories(write=False), [WORKSPACE], write=True)

    assert row(repositories).release_held_by is None


def test_a_real_run_can_write_issues_and_nothing_else(repositories: Any, staged: dict[str, str]) -> None:
    """The flag is written through the real run's repositories, whose links stay read only."""
    store(repositories, 10, hour=1)
    release(repositories)
    opened = open_repositories(write=True)

    assert run(opened, [WORKSPACE], write=True)["written"] == 1
    with pytest.raises(ReadOnlyTable):
        opened.github.put_link(link(12, "slice-12"))


def test_a_real_run_flags_once_and_moves_no_status(repositories: Any, staged: dict[str, str]) -> None:
    """The flag takes the release's own time, and a second run finds nothing to write."""
    store(repositories, 10, hour=1)
    release(repositories)
    before = row(repositories)

    assert flags(repositories) == {"flag": 1, "written": 1}
    after = row(repositories)
    assert after.release_held_by == f"{REPOSITORY_FULL_NAME}#90"
    assert after.release_held_at == START + timedelta(hours=10)
    assert (after.status_id, after.updated_at) == (before.status_id, before.updated_at)

    assert dict(run(repositories, [WORKSPACE], write=True)) == {}
    assert row(repositories).read_revision() == after.read_revision()


def test_the_newest_release_that_holds_the_issue_is_recorded(repositories: Any, staged: dict[str, str]) -> None:
    """Of two releases that each left the issue open, the later one is named, as the webhook leaves it."""
    store(repositories, 10, hour=1)
    release(repositories, 90, hour=2)
    store(repositories, 11, hour=3)
    release(repositories, 91, hour=4)

    flags(repositories)

    assert row(repositories).release_held_by == f"{REPOSITORY_FULL_NAME}#91"


def test_a_refs_merge_straight_into_main_is_a_release(repositories: Any, staged: dict[str, str]) -> None:
    """A team that releases from the feature pull request needs no second link."""
    store(repositories, 10, hour=1, base_ref="main")

    assert flags(repositories) == {"flag": 1, "written": 1}


@pytest.mark.parametrize(
    "changes",
    [
        {"pr_state": "open"},
        {"pr_state": "draft"},
        {"hour": 20},
    ],
    ids=["open", "draft", "merged-after-the-release"],
)
def test_an_unreleased_link_keeps_the_issue_unflagged(
    repositories: Any, staged: dict[str, str], changes: dict[str, Any]
) -> None:
    """Work that is open, or reached staging after the release, is still to ship."""
    store(repositories, 10, hour=1)
    release(repositories)
    store(repositories, 11, **({"hour": 1} | changes))

    assert flags(repositories) == {}


@pytest.mark.parametrize(
    "changes",
    [{"detached": True}, {"moves_status": False, "holds_on_merge": False}],
    ids=["detached", "bare-mention"],
)
def test_links_that_carry_no_work_flag_nothing(
    repositories: Any, staged: dict[str, str], changes: dict[str, Any]
) -> None:
    """Detached links and bare mentions alone never say the issue was released."""
    store(repositories, 10, hour=1, **changes)
    release(repositories, **changes)

    assert flags(repositories) == {}


def test_a_release_needs_a_refs_link_among_the_work_it_shipped(repositories: Any, staged: dict[str, str]) -> None:
    """A release whose shipped pull request never said `Refs` holds nothing."""
    store(repositories, 10, hour=1, holds_on_merge=None)
    release(repositories)

    assert flags(repositories) == {}


def test_a_waiting_close_the_release_ships_is_not_a_hold(repositories: Any, staged: dict[str, str]) -> None:
    """A `Fixes` whose close waited on this release finishes the issue, so `Refs` did not hold it."""
    store(repositories, 10, hour=1)
    store(repositories, 11, hour=2, holds_on_merge=False, magic_word="fixes", close_deferred=True)
    release(repositories)

    assert flags(repositories) == {}


def test_a_merge_into_a_branch_that_finishes_nothing_is_no_release(repositories: Any, staged: dict[str, str]) -> None:
    """A `Refs` merge into staging alone leaves the issue waiting for its release."""
    store(repositories, 10, hour=1)

    assert flags(repositories) == {}


def test_a_finished_issue_is_not_flagged(repositories: Any, staged: dict[str, str]) -> None:
    """An issue somebody already closed needs no flag."""
    store(repositories, 10, hour=1)
    release(repositories)
    enter(repositories, staged["Done"])

    assert flags(repositories) == {}


def test_an_issue_moved_since_its_release_is_listed_and_left_alone(repositories: Any, staged: dict[str, str]) -> None:
    """A status change clears the flag, so an issue moved after the release gets none."""
    store(repositories, 10, hour=1)
    release(repositories)
    enter(repositories, staged["In Review"], START + timedelta(hours=11))

    assert flags(repositories) == {"moved": 1}


def test_a_release_branch_nothing_noted_is_unsure_and_never_written(repositories: Any, staged: dict[str, str]) -> None:
    """The stored links cannot say what a release branch carried, so the issue is only listed."""
    store(repositories, 10, hour=1)
    release(repositories, head_ref="release/2026-12-01-abc1234")

    assert flags(repositories) == {"unsure": 1}


def test_a_release_branch_the_webhook_noted_is_trusted(repositories: Any, staged: dict[str, str]) -> None:
    """The mark on the release's link says it shipped everything, so the issue is flagged."""
    store(repositories, 10, hour=1)
    release(repositories, head_ref="release/2026-12-01-abc1234", release_noted=True)

    assert flags(repositories) == {"flag": 1, "written": 1}


def test_a_noted_release_does_not_vouch_for_later_work(repositories: Any, staged: dict[str, str]) -> None:
    """A pull request merged into staging after the noted release is still unreleased."""
    store(repositories, 10, hour=1)
    release(repositories, head_ref="release/2026-12-01-abc1234", release_noted=True)
    store(repositories, 11, hour=20)

    assert flags(repositories) == {}


@pytest.mark.parametrize("branch", ["staging", "release/2026-12-01-abc1234"])
def test_it_restores_the_flag_the_webhook_set(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
    branch: str,
) -> None:
    """Over links real deliveries wrote, the backfill names the release the webhook named."""
    merge_into_staging(repositories, number=10, title="First slice", body="Refs ABC-1", branch="slice-10")
    merge_promotion(repositories, pr_commits, ["First slice (#10)\n\nRefs ABC-1"], branch=branch)
    flagged = row(repositories).release_held_by
    assert flagged == f"{REPOSITORY_FULL_NAME}#90"
    repositories.issues.clear_release_hold(row(repositories))
    for stored in repositories.github.iter_links(WORKSPACE):
        later = stored.pr_updated_ms + 60_000 * stored.pr_number
        repositories.github.put_link(stored.model_copy(update={"pr_updated_ms": later}))
    enter(repositories, preset["On Staging"])

    assert flags(repositories) == {"flag": 1, "written": 1}
    assert row(repositories).release_held_by == flagged

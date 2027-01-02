"""The github-events consumer, against real tables.

Driven through `handle_record` rather than through the consumer route, because the
route is the platform's own envelope handling and what is worth pinning here is
what one delivery does to the database.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from webbpulse.dynamodb import Page
from webbpulse.identity.oauth import OAuthLinkRecord

from app.common.db.dynamo.base import utc_now
from app.common.db.dynamo.issues import IssueWriteConflict
from app.common.db.dynamo.team_config import (
    Status,
    Transition,
    default_triage_settings,
    new_config_id,
    status_key,
    transition_key,
)
from app.domains.integrations.consumers import events
from app.domains.integrations.deployments import referenced_only
from tests.domains.helpers import MEMBER, add_team_member
from tests.domains.integrations.conftest import (
    INSTALLATION_ID,
    OTHER_TEAM,
    REPOSITORY_FULL_NAME,
    REPOSITORY_ID,
    TEAM,
    WORKSPACE,
    PullRequestCommits,
    seed_issue,
    sqs_record,
)

FORK_REPOSITORY_ID = 9090


def pull_request_event(
    *,
    action: str = "opened",
    title: str = "ABC-1 a change",
    body: str = "",
    branch: str = "work",
    merged: bool = False,
    draft: bool = False,
    state: str = "open",
    updated_at: str | None = None,
    base: str = "main",
    author_association: str = "MEMBER",
    author_id: int = 4242,
    author_type: str = "User",
    head_repository: str = REPOSITORY_FULL_NAME,
    number: int = 7,
    node_id: str = "PR_node",
) -> dict[str, Any]:
    """One `pull_request` delivery, in the shape the receiver enqueues it.

    The author is an organization member unless a test says otherwise, because
    only a trusted author's pull request links anything.
    """
    pull_request: dict[str, Any] = {
        "number": number,
        "node_id": node_id,
        "title": title,
        "body": body,
        "state": state,
        "merged": merged,
        "draft": draft,
        "html_url": "https://github.com/WebbPulse/standupless/pull/7",
        "head": {
            "ref": branch,
            "sha": "deadbeef",
            "repo": {
                "id": int(REPOSITORY_ID) if head_repository == REPOSITORY_FULL_NAME else FORK_REPOSITORY_ID,
                "full_name": head_repository,
            },
        },
        "base": {"ref": base, "sha": "cafebabe"},
        "user": {"login": "someone", "id": author_id, "type": author_type},
        "author_association": author_association,
    }
    if updated_at is not None:
        pull_request["updated_at"] = updated_at
    return {
        "event": "pull_request",
        "delivery": "d1",
        "body": {
            "action": action,
            "installation": {"id": int(INSTALLATION_ID)},
            "repository": {"id": int(REPOSITORY_ID), "full_name": REPOSITORY_FULL_NAME},
            "pull_request": pull_request,
        },
    }


@pytest.fixture
def status_ids(repositories: Any, workspace: str) -> dict[str, str]:
    """The seeded team's statuses, by category, for asserting on a transition."""
    statuses = repositories.team_config.list_statuses(workspace, TEAM)
    return {status.category: status.status_id for status in statuses}


def test_an_opened_pull_request_links_the_issue_it_names(
    repositories: Any,
    installed: str,
    issue: Any,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A key in the title produces a link row carrying the pull request's state."""
    events.handle_record(repositories, sqs_record(pull_request_event()))

    links = repositories.github.list_links_for_issue(WORKSPACE, issue.issue_id).items
    assert len(links) == 1
    assert links[0]["issue_key"] == "ABC-1"
    assert links[0]["pr_number"] == 7
    assert links[0]["pr_state"] == "open"


def test_an_opened_pull_request_moves_the_issue_to_the_default_started_status(
    repositories: Any,
    installed: str,
    issue: Any,
    status_ids: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """With no configured rules, `pr_opened` uses the design section 4 default."""
    events.handle_record(repositories, sqs_record(pull_request_event()))

    moved = repositories.issues.get(WORKSPACE, issue.issue_id)
    assert moved is not None
    assert moved.status_id == status_ids["started"]


def test_a_merge_without_a_magic_word_does_not_close_by_default(
    repositories: Any,
    installed: str,
    issue: Any,
    status_ids: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A default team closes on merge only when the title or body says so."""
    events.handle_record(
        repositories,
        sqs_record(pull_request_event(action="closed", merged=True, state="closed", title="ABC-1 a change")),
    )

    moved = repositories.issues.get(WORKSPACE, issue.issue_id)
    assert moved is not None
    assert moved.status_id != status_ids["completed"]


def test_a_merge_with_a_magic_word_closes_the_issue(
    repositories: Any,
    installed: str,
    issue: Any,
    status_ids: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """`Fixes ABC-1` plus a merge is what the default rule acts on."""
    events.handle_record(
        repositories,
        sqs_record(pull_request_event(action="closed", merged=True, state="closed", title="Fixes ABC-1")),
    )

    moved = repositories.issues.get(WORKSPACE, issue.issue_id)
    assert moved is not None
    assert moved.status_id == status_ids["completed"]


def test_a_merge_that_closes_the_issue_drops_its_sla_timer(
    repositories: Any,
    installed: str,
    issue: Any,
    status_ids: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A merge that moves the issue to Done leaves no running SLA timer behind."""
    row = repositories.issues.get(WORKSPACE, issue.issue_id)
    assert row is not None
    started = utc_now() - timedelta(hours=1)
    repositories.issues.replace(
        row.model_copy(update={"sla_started_at": started, "sla_breaches_at": started + timedelta(hours=24)})
    )

    events.handle_record(
        repositories,
        sqs_record(pull_request_event(action="closed", merged=True, state="closed", title="Fixes ABC-1")),
    )

    moved = repositories.issues.get(WORKSPACE, issue.issue_id)
    assert moved is not None
    assert moved.status_id == status_ids["completed"]
    assert moved.sla_started_at is None
    assert moved.sla_breaches_at is None


def test_a_configured_rule_replaces_the_defaults(
    repositories: Any,
    installed: str,
    issue: Any,
    status_ids: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A team with its own rules uses them alone, defaults included.

    A team that configured `pr_merged` and nothing else has deliberately said
    `pr_opened` moves nothing, so falling back per trigger would override a choice.
    """
    transition_id = new_config_id()
    repositories.team_config.create_transition(
        Transition(
            workspace_id=WORKSPACE,
            config_key=transition_key(TEAM, transition_id),
            team_id=TEAM,
            transition_id=transition_id,
            trigger="pr_merged",
            status_id=status_ids["completed"],
        )
    )

    events.handle_record(repositories, sqs_record(pull_request_event()))
    after_open = repositories.issues.get(WORKSPACE, issue.issue_id)
    assert after_open is not None
    assert after_open.status_id == status_ids["backlog"]

    events.handle_record(
        repositories,
        sqs_record(pull_request_event(action="closed", merged=True, state="closed", title="Fixes ABC-1")),
    )
    after_merge = repositories.issues.get(WORKSPACE, issue.issue_id)
    assert after_merge is not None
    assert after_merge.status_id == status_ids["completed"]


def test_a_manual_status_change_after_the_event_is_not_overridden(
    repositories: Any,
    installed: str,
    issue: Any,
    status_ids: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """The guard that makes a late delivery a no-op rather than a regression.

    The issue is touched after the event was raised, so the queued transition must
    leave it where the person put it.
    """
    repositories.issues.replace(
        issue.model_copy(update={"status_id": status_ids["backlog"], "updated_at": utc_now() + timedelta(hours=1)})
    )

    events.handle_record(
        repositories,
        sqs_record(pull_request_event(), occurred_at=utc_now().isoformat()),
    )

    unchanged = repositories.issues.get(WORKSPACE, issue.issue_id)
    assert unchanged is not None
    assert unchanged.status_id == status_ids["backlog"]


def test_a_pinned_repository_still_links_another_teams_key(
    repositories: Any,
    installed: str,
    issue: Any,
    hidden_issue: Any,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A pin only chooses whose releases a repository feeds, so every team key still links."""
    repositories.github.set_repository_team(WORKSPACE, REPOSITORY_ID, TEAM)

    events.handle_record(repositories, sqs_record(pull_request_event(title="XYZ-1 and ABC-1")))

    assert len(repositories.github.list_links_for_issue(WORKSPACE, hidden_issue.issue_id).items) == 1
    assert len(repositories.github.list_links_for_issue(WORKSPACE, issue.issue_id).items) == 1


def test_a_pinned_repository_does_not_reach_a_private_team_its_author_is_outside(
    repositories: Any,
    installed: str,
    issue: Any,
    hidden_issue: Any,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """Pinning never widens reach: a private team still needs an author who can see it."""
    repositories.github.set_repository_team(WORKSPACE, REPOSITORY_ID, TEAM)
    repositories.memberships.set_team_private(WORKSPACE, OTHER_TEAM, True)

    events.handle_record(repositories, sqs_record(pull_request_event(title="XYZ-1 and ABC-1")))

    assert repositories.github.list_links_for_issue(WORKSPACE, hidden_issue.issue_id).items == []
    assert len(repositories.github.list_links_for_issue(WORKSPACE, issue.issue_id).items) == 1


def test_a_delivery_for_an_unknown_installation_is_dropped(
    repositories: Any,
    workspace: str,
    issue: Any,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """No installation row means no workspace, and a delivery with no tenant does nothing.

    This is the fail-closed case: the consumer resolves the tenant from the
    installation id, so an id nothing owns must not fall back to any workspace.
    """
    events.handle_record(repositories, sqs_record(pull_request_event()))

    assert repositories.github.list_links_for_issue(WORKSPACE, issue.issue_id).items == []
    assert enqueued == []


def test_a_key_whose_issue_does_not_exist_links_nothing(
    repositories: Any,
    installed: str,
    workspace: str,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A branch naming a deleted or never created issue is simply not linked."""
    events.handle_record(repositories, sqs_record(pull_request_event(title="ABC-999 a change")))

    assert enqueued == []


def test_a_replayed_delivery_leaves_one_link(
    repositories: Any,
    installed: str,
    issue: Any,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """Handling the same delivery twice is the state one delivery would have left.

    The receiver drops replays, but the queue can still deliver twice, so the
    consumer has to be idempotent on its own.
    """
    record = sqs_record(pull_request_event())
    events.handle_record(repositories, record)
    events.handle_record(repositories, record)

    assert len(repositories.github.list_links_for_issue(WORKSPACE, issue.issue_id).items) == 1


def test_a_write_back_job_is_enqueued_with_the_link_ids(
    repositories: Any,
    installed: str,
    issue: Any,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """The dispatch job names the exact link rows it will mark, so the skip is exact."""
    events.handle_record(repositories, sqs_record(pull_request_event()))

    kinds = [envelope.payload["kind"] for _url, envelope in enqueued]
    assert kinds == ["github.writeback", "github.pr_labels"]
    payload = enqueued[0][1].payload
    assert payload["keys"] == ["ABC-1"]
    assert payload["link_ids"] == [f"PR_node#{issue.issue_id}"]


def test_a_key_in_the_title_alone_links_and_writes_back(
    repositories: Any,
    installed: str,
    issue: Any,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A branch and body that name nothing still link through the title."""
    events.handle_record(
        repositories,
        sqs_record(pull_request_event(title="ABC-1 Update README.md", branch="asdf", body="")),
    )

    assert len(repositories.github.list_links_for_issue(WORKSPACE, issue.issue_id).items) == 1
    assert [envelope.payload["keys"] for _url, envelope in enqueued if "keys" in envelope.payload] == [["ABC-1"]]


def test_a_key_in_the_branch_alone_links(
    repositories: Any,
    installed: str,
    issue: Any,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """Linear's other source: a branch cut from the issue links without any text."""
    events.handle_record(
        repositories,
        sqs_record(pull_request_event(title="Update README.md", branch="someone/abc-1-readme")),
    )

    assert len(repositories.github.list_links_for_issue(WORKSPACE, issue.issue_id).items) == 1


def test_a_key_in_the_title_and_body_links_and_writes_back_once(
    repositories: Any,
    installed: str,
    issue: Any,
    status_ids: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """One issue named in the title, the body and the branch is one link and one key."""
    events.handle_record(
        repositories,
        sqs_record(
            pull_request_event(
                action="closed",
                merged=True,
                state="closed",
                title="ABC-1 a change",
                body="Fixes ABC-1",
                branch="abc-1-change",
            )
        ),
    )

    links = repositories.github.list_links_for_issue(WORKSPACE, issue.issue_id).items
    assert len(links) == 1
    assert links[0]["magic_word"] == "fixes"
    assert len(enqueued) == 1
    assert enqueued[0][1].payload["keys"] == ["ABC-1"]
    moved = repositories.issues.get(WORKSPACE, issue.issue_id)
    assert moved is not None
    assert moved.status_id == status_ids["completed"]


def test_a_key_added_to_the_title_of_an_open_pull_request_links_and_starts_the_issue(
    repositories: Any,
    installed: str,
    issue: Any,
    status_ids: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """An `edited` title is how a late key arrives, and it counts as the pull request opening."""
    events.handle_record(repositories, sqs_record(pull_request_event(title="Update README.md")))
    assert repositories.github.list_links_for_issue(WORKSPACE, issue.issue_id).items == []

    events.handle_record(repositories, sqs_record(pull_request_event(action="edited", title="ABC-1 Update README.md")))

    assert len(repositories.github.list_links_for_issue(WORKSPACE, issue.issue_id).items) == 1
    moved = repositories.issues.get(WORKSPACE, issue.issue_id)
    assert moved is not None
    assert moved.status_id == status_ids["started"]
    assert [envelope.payload["keys"] for _url, envelope in enqueued if "keys" in envelope.payload] == [["ABC-1"]]


def test_an_edit_of_an_already_linked_pull_request_does_not_move_the_issue_again(
    repositories: Any,
    installed: str,
    issue: Any,
    status_ids: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """Retitling a linked pull request refreshes the link and leaves the status alone."""
    events.handle_record(repositories, sqs_record(pull_request_event()))
    current = repositories.issues.get(WORKSPACE, issue.issue_id)
    assert current is not None
    repositories.issues.replace(current.model_copy(update={"status_id": status_ids["backlog"]}))

    events.handle_record(repositories, sqs_record(pull_request_event(action="edited", title="ABC-1 renamed")))

    links = repositories.github.list_links_for_issue(WORKSPACE, issue.issue_id).items
    assert len(links) == 1
    assert links[0]["pr_title"] == "ABC-1 renamed"
    unchanged = repositories.issues.get(WORKSPACE, issue.issue_id)
    assert unchanged is not None
    assert unchanged.status_id == status_ids["backlog"]


def test_a_key_added_to_the_title_of_a_draft_links_without_moving(
    repositories: Any,
    installed: str,
    issue: Any,
    status_ids: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A draft stays put on edit exactly as it does on open."""
    before = repositories.issues.get(WORKSPACE, issue.issue_id)
    assert before is not None

    events.handle_record(repositories, sqs_record(pull_request_event(action="edited", draft=True)))

    assert len(repositories.github.list_links_for_issue(WORKSPACE, issue.issue_id).items) == 1
    after = repositories.issues.get(WORKSPACE, issue.issue_id)
    assert after is not None
    assert after.status_id == before.status_id


@pytest.mark.parametrize("digits", ["1" * 10, "1" * 39, "1" * 4301])
def test_a_push_with_an_oversized_key_still_records_its_real_keys(
    repositories: Any,
    installed: str,
    issue: Any,
    enqueued: list[tuple[str, Any]],
    github_env: None,
    digits: str,
) -> None:
    """A key too long to be one is ignored rather than failing the message to the dead letter queue."""
    events.handle_record(
        repositories,
        sqs_record(
            {
                "event": "push",
                "delivery": "d2",
                "body": {
                    "installation": {"id": int(INSTALLATION_ID)},
                    "repository": {"id": int(REPOSITORY_ID), "full_name": REPOSITORY_FULL_NAME},
                    "commits": [
                        {"id": "ffff0000", "message": f"ABC-{digits}: work (#{digits})"},
                        {"id": "abc1234def5678", "message": "ABC-1: work"},
                    ],
                },
            }
        ),
    )

    activity = repositories.activity.list_for_issue(WORKSPACE, issue.issue_id).items
    assert [row["to_value"]["sha"] for row in activity if row["field"] == "github_commit"] == ["abc1234def5678"]


def test_a_push_records_activity_and_moves_nothing(
    repositories: Any,
    installed: str,
    issue: Any,
    status_ids: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """Commit messages contribute a mention, never a transition."""
    events.handle_record(
        repositories,
        sqs_record(
            {
                "event": "push",
                "delivery": "d2",
                "body": {
                    "installation": {"id": int(INSTALLATION_ID)},
                    "repository": {"id": int(REPOSITORY_ID), "full_name": REPOSITORY_FULL_NAME},
                    "commits": [
                        {
                            "id": "abc1234def5678",
                            "url": "https://github.com/acme/app/commit/abc1234def5678",
                            "message": "fixes ABC-1\n\nlonger body",
                        },
                        {"id": "ffff0000", "message": "chore: unrelated"},
                    ],
                },
            }
        ),
    )

    unchanged = repositories.issues.get(WORKSPACE, issue.issue_id)
    assert unchanged is not None
    assert unchanged.status_id == status_ids["backlog"]

    activity = repositories.activity.list_for_issue(WORKSPACE, issue.issue_id).items
    commits = [row for row in activity if row["field"] == "github_commit"]
    assert len(commits) == 1
    assert commits[0]["to_value"]["sha"] == "abc1234def5678"
    assert commits[0]["to_value"]["message"] == "fixes ABC-1"
    assert commits[0]["to_value"]["url"] == "https://github.com/acme/app/commit/abc1234def5678"


def test_an_uninstall_removes_the_installation(
    repositories: Any,
    installed: str,
    workspace: str,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """Uninstalling the App in GitHub drops the rows that let deliveries resolve."""
    events.handle_record(
        repositories,
        sqs_record(
            {
                "event": "installation",
                "delivery": "d3",
                "body": {"action": "deleted", "installation": {"id": int(INSTALLATION_ID)}},
            }
        ),
    )

    assert repositories.github.get_installation(WORKSPACE) is None


def _installation_event(action: str, **extra: Any) -> dict[str, Any]:
    """One queued `installation` delivery for the bound installation."""
    return sqs_record(
        {
            "event": "installation",
            "delivery": f"d-{action}",
            "body": {"action": action, "installation": {"id": int(INSTALLATION_ID)}, **extra},
        }
    )


def test_a_suspension_is_recorded_and_lifted(
    repositories: Any,
    installed: str,
    workspace: str,
    github_env: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A suspended installation reads as suspended until GitHub says it is not."""
    from app.domains.integrations import github_api
    from tests.domains.integrations.conftest import FakeInstallationClient

    fake = FakeInstallationClient({"app_id": 123456, "account": {"login": "WebbPulse", "type": "Organization"}}, [])
    monkeypatch.setattr(github_api, "app_client", fake.open)

    events.handle_record(repositories, _installation_event("suspend"))
    suspended = repositories.github.get_installation(WORKSPACE)
    assert suspended is not None
    assert suspended.suspended_at is not None

    events.handle_record(repositories, _installation_event("unsuspend"))
    lifted = repositories.github.get_installation(WORKSPACE)
    assert lifted is not None
    assert lifted.suspended_at is None


def test_a_repository_selection_change_is_recorded(
    repositories: Any,
    installed: str,
    workspace: str,
    github_env: None,
) -> None:
    """Switching the installation to every repository shows on the settings page."""
    events.handle_record(
        repositories,
        sqs_record(
            {
                "event": "installation_repositories",
                "delivery": "d-selection",
                "body": {
                    "action": "added",
                    "installation": {"id": int(INSTALLATION_ID)},
                    "repository_selection": "all",
                    "repositories_added": [{"id": 9002, "full_name": "WebbPulse/other", "name": "other"}],
                    "repositories_removed": [],
                },
            }
        ),
    )

    installation = repositories.github.get_installation(WORKSPACE)
    assert installation is not None
    assert installation.repository_selection == "all"
    assert repositories.github.get_repository(WORKSPACE, "9002") is not None


def test_a_retired_key_links_the_issue_under_its_current_key(
    repositories: Any,
    installed: str,
    issue: Any,
    status_ids: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A branch naming the old prefix links and closes the renamed team's issue.

    The link row and the write-back job carry the key the issue has today, so the
    GitHub comment shows the key a reader can find.
    """
    repositories.teams.change_key_prefix(WORKSPACE, issue.team_id, "NEW")

    events.handle_record(
        repositories,
        sqs_record(
            pull_request_event(action="closed", merged=True, state="closed", title="Fixes ABC-1", branch="abc-1-fix")
        ),
    )

    links = repositories.github.list_links_for_issue(WORKSPACE, issue.issue_id).items
    assert [link["issue_key"] for link in links] == ["NEW-1"]
    assert enqueued[0][1].payload["keys"] == ["NEW-1"]
    moved = repositories.issues.get(WORKSPACE, issue.issue_id)
    assert moved is not None
    assert moved.status_id == status_ids["completed"]


def github_time(minutes: int) -> str:
    """A GitHub `updated_at` `minutes` from now, at GitHub's one second resolution."""
    return (utc_now() + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")


def stored_link(repositories: Any, issue: Any) -> dict[str, Any]:
    """The one link row of the seeded issue."""
    links = repositories.github.list_links_for_issue(WORKSPACE, issue.issue_id).items
    assert len(links) == 1
    return dict(links[0])


def writebacks(enqueued: list[tuple[str, Any]]) -> int:
    """How many write-back jobs were queued."""
    return sum(1 for _url, envelope in enqueued if envelope.payload.get("kind") == "github.writeback")


@pytest.mark.parametrize("title", ["Tidy up", "ABC-999 never existed"])
def test_removing_the_last_issue_queues_a_write_back_with_no_keys(
    repositories: Any,
    installed: str,
    issue: Any,
    enqueued: list[tuple[str, Any]],
    github_env: None,
    title: str,
) -> None:
    """The comment still lists the issue, so a job follows the detach that says there are none."""
    events.handle_record(repositories, sqs_record(pull_request_event(updated_at=github_time(-2))))
    edit = pull_request_event(action="edited", title=title, branch="tidy", updated_at=github_time(-1))

    events.handle_record(repositories, sqs_record(edit))

    jobs = [envelope.payload for _url, envelope in enqueued if envelope.payload.get("kind") == "github.writeback"]
    assert [job["keys"] for job in jobs] == [["ABC-1"], []]
    assert stored_link(repositories, issue)["detached"] is True


def test_a_pull_request_that_never_named_an_issue_queues_no_write_back(
    repositories: Any,
    installed: str,
    issue: Any,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """There is no comment to correct."""
    events.handle_record(repositories, sqs_record(pull_request_event(title="Tidy up", branch="tidy")))

    assert writebacks(enqueued) == 0


def test_a_redriven_open_after_the_merge_leaves_the_link_merged(
    repositories: Any,
    installed: str,
    issue: Any,
    status_ids: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """The DLQ redrive case: an old `opened` replayed after the merge changes nothing.

    The merge has no magic word, so it moves nothing, and the replay carries no
    `occurred_at`, so only the link's ordering guard stands between it and a move
    to the started status.
    """
    events.handle_record(
        repositories,
        sqs_record(pull_request_event(action="closed", merged=True, state="closed", updated_at=github_time(-1))),
    )
    assert writebacks(enqueued) == 1

    events.handle_record(repositories, sqs_record(pull_request_event(updated_at=github_time(-30))))

    assert stored_link(repositories, issue)["pr_state"] == "merged"
    moved = repositories.issues.get(WORKSPACE, issue.issue_id)
    assert moved is not None
    assert moved.status_id == status_ids["backlog"]
    assert writebacks(enqueued) == 1


def test_an_older_close_arriving_after_a_reopen_is_ignored(
    repositories: Any,
    installed: str,
    issue: Any,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """Out of order: the reopen is newer, so the close delivered after it loses."""
    events.handle_record(repositories, sqs_record(pull_request_event(action="reopened", updated_at=github_time(-1))))
    events.handle_record(
        repositories,
        sqs_record(pull_request_event(action="closed", state="closed", updated_at=github_time(-2))),
    )

    assert stored_link(repositories, issue)["pr_state"] == "open"


def test_a_newer_reopen_moves_a_closed_link_back_to_open(
    repositories: Any,
    installed: str,
    issue: Any,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A close is terminal only against older deliveries, since GitHub can reopen one."""
    events.handle_record(
        repositories,
        sqs_record(pull_request_event(action="closed", state="closed", updated_at=github_time(-2))),
    )
    events.handle_record(repositories, sqs_record(pull_request_event(action="reopened", updated_at=github_time(-1))))

    assert stored_link(repositories, issue)["pr_state"] == "open"


def test_draft_conversions_keep_the_stored_state_in_step(
    repositories: Any,
    installed: str,
    issue: Any,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """`converted_to_draft` stores a draft and `ready_for_review` stores it open again."""
    events.handle_record(repositories, sqs_record(pull_request_event(updated_at=github_time(-3))))
    assert stored_link(repositories, issue)["pr_state"] == "open"

    events.handle_record(
        repositories,
        sqs_record(pull_request_event(action="converted_to_draft", draft=True, updated_at=github_time(-2))),
    )
    assert stored_link(repositories, issue)["pr_state"] == "draft"

    events.handle_record(
        repositories,
        sqs_record(pull_request_event(action="ready_for_review", updated_at=github_time(-1))),
    )
    assert stored_link(repositories, issue)["pr_state"] == "open"


def test_a_same_second_delivery_may_move_forward_but_not_back(
    repositories: Any,
    installed: str,
    issue: Any,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """On a tie the further state wins, whichever order the two arrive in."""
    stamp = github_time(-1)
    events.handle_record(repositories, sqs_record(pull_request_event(action="edited", updated_at=stamp)))
    events.handle_record(
        repositories,
        sqs_record(pull_request_event(action="closed", merged=True, state="closed", updated_at=stamp)),
    )
    assert stored_link(repositories, issue)["pr_state"] == "merged"

    events.handle_record(repositories, sqs_record(pull_request_event(action="edited", updated_at=stamp)))
    assert stored_link(repositories, issue)["pr_state"] == "merged"


def test_a_merge_is_terminal_on_a_link_written_before_the_stamp(
    repositories: Any,
    installed: str,
    issue: Any,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A row from before the ordering stamp orders behind any delivery, but keeps its merge."""
    events.handle_record(
        repositories,
        sqs_record(pull_request_event(action="closed", merged=True, state="closed", updated_at=github_time(-5))),
    )
    link = stored_link(repositories, issue)
    repositories.github._repository.put({key: value for key, value in link.items() if key != "pr_updated_ms"})

    events.handle_record(repositories, sqs_record(pull_request_event(updated_at=github_time(-1))))
    assert stored_link(repositories, issue)["pr_state"] == "merged"


def add_rule(repositories: Any, trigger: str, status_id: str, branch_pattern: str = "") -> None:
    """Store one transition rule on the seeded team."""
    transition_id = new_config_id()
    repositories.team_config.create_transition(
        Transition(
            workspace_id=WORKSPACE,
            config_key=transition_key(TEAM, transition_id),
            team_id=TEAM,
            transition_id=transition_id,
            trigger=trigger,
            status_id=status_id,
            branch_pattern=branch_pattern,
        )
    )


@pytest.fixture
def preset(repositories: Any, workspace: str, status_ids: dict[str, str]) -> dict[str, str]:
    """The recommended preset on the seeded team, with an In Review and an On Staging status."""
    named: dict[str, str] = {}
    for position, name in ((30, "In Review"), (31, "On Staging")):
        status_id = new_config_id()
        repositories.team_config.create_status(
            Status(
                workspace_id=workspace,
                config_key=status_key(TEAM, status_id),
                team_id=TEAM,
                status_id=status_id,
                name=name,
                category="started",
                position=position,
            )
        )
        named[name] = status_id
    named["Done"] = status_ids["completed"]
    add_rule(repositories, "pr_opened", named["In Review"])
    add_rule(repositories, "pr_ready_for_review", named["In Review"])
    add_rule(repositories, "pr_merged", named["On Staging"], "staging")
    add_rule(repositories, "pr_merged", named["Done"], "main")
    return named


def merged_event(title: str, *, base: str, body: str = "") -> dict[str, Any]:
    """A merge delivery into `base`."""
    return pull_request_event(action="closed", merged=True, state="closed", title=title, body=body, base=base)


def status_of(repositories: Any, issue_id: str) -> str:
    """One issue's current status id."""
    row = repositories.issues.get(WORKSPACE, issue_id)
    assert row is not None
    return str(row.status_id)


def test_an_opened_pull_request_moves_the_issue_to_in_review(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """The branch-agnostic `pr_opened` rule holds whatever the target branch."""
    events.handle_record(repositories, sqs_record(pull_request_event(base="staging")))

    assert status_of(repositories, issue.issue_id) == preset["In Review"]


def test_a_merge_into_staging_moves_the_issue_to_on_staging(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A rule for `staging` picks the status for a merge into that branch."""
    events.handle_record(repositories, sqs_record(merged_event("ABC-1 a change", base="staging")))

    assert status_of(repositories, issue.issue_id) == preset["On Staging"]


def test_a_fixes_merge_into_staging_does_not_close_the_issue(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A magic word into a non-final branch lands in that branch's status."""
    events.handle_record(repositories, sqs_record(merged_event("Fixes ABC-1", base="staging")))

    assert status_of(repositories, issue.issue_id) == preset["On Staging"]


def test_a_merge_into_main_moves_the_issue_to_done(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A rule for `main` closes a merge into it that says `Fixes`."""
    events.handle_record(repositories, sqs_record(merged_event("ABC-1 a change", base="main", body="Fixes ABC-1")))

    assert status_of(repositories, issue.issue_id) == preset["Done"]
    assert stored_link(repositories, issue)["applied_status_id"] == preset["Done"]


def test_a_bare_key_merge_into_main_completes_the_issue(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """STUP-1224: `ABC-1: a change` with no other word finishes the issue through the main rule, as in Linear."""
    place(repositories, issue, preset["In Review"])

    events.handle_record(repositories, sqs_record(merged_event("ABC-1: a change", base="main")))

    assert status_of(repositories, issue.issue_id) == preset["Done"]
    link = stored_link(repositories, issue)
    assert link["pr_state"] == "merged"
    assert link.get("magic_word") is None
    assert link["applied_status_id"] == preset["Done"]


def test_a_branch_only_key_merge_into_main_completes_the_issue(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """STUP-1224: a key only in the branch name finishes the issue on a merge into main."""
    place(repositories, issue, preset["In Review"])

    events.handle_record(
        repositories,
        sqs_record(
            pull_request_event(
                action="closed", merged=True, state="closed", title="A change", branch="abc-1-change", base="main"
            )
        ),
    )

    assert status_of(repositories, issue.issue_id) == preset["Done"]


def test_a_bare_key_merge_never_takes_the_default_rule_into_done(
    repositories: Any,
    installed: str,
    issue: Any,
    status_ids: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A team with no stored rules finishes an issue on merge only with a closing word, as before."""
    events.handle_record(repositories, sqs_record(merged_event("ABC-1: a change", base="main")))

    assert status_of(repositories, issue.issue_id) != status_ids["completed"]


def test_a_title_key_with_refs_in_the_body_holds_a_merge_into_main_and_says_so(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A key in the title and after `Refs` keeps today's hold, and the issue records why it did not close."""
    place(repositories, issue, preset["In Review"])

    events.handle_record(repositories, sqs_record(merged_event("ABC-1: a change", base="main", body="Refs ABC-1")))

    assert status_of(repositories, issue.issue_id) == preset["In Review"]
    assert release_holds(repositories, issue) == [f"{REPOSITORY_FULL_NAME}#7"]


def test_a_refs_merge_into_staging_records_no_release_hold(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A `Refs` merge into a branch whose rule does not finish the issue has nothing to report."""
    merge_into_staging(repositories, number=10, title="ABC-1 partial", body="Refs ABC-1", branch="abc-1-partial")

    assert status_of(repositories, issue.issue_id) == preset["On Staging"]
    assert release_holds(repositories, issue) == []


def test_a_bare_key_merge_into_main_waits_for_another_open_pull_request(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """An issue with another linked pull request still open stays put on a merge that would finish it."""
    place(repositories, issue, preset["In Review"])
    open_pull_request(repositories, number=11, title="ABC-1: second slice")

    events.handle_record(repositories, sqs_record(merged_event("ABC-1: first slice", base="main")))

    assert status_of(repositories, issue.issue_id) == preset["In Review"]


def test_a_fixes_merge_into_main_waits_for_another_open_pull_request(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A closing word waits for the other linked pull requests too, as Linear does."""
    place(repositories, issue, preset["In Review"])
    open_pull_request(repositories, number=11, title="ABC-1: second slice")

    events.handle_record(repositories, sqs_record(merged_event("A change", base="main", body="Fixes ABC-1")))

    assert status_of(repositories, issue.issue_id) == preset["In Review"]


def test_a_merge_waits_for_nothing_from_an_abandoned_or_related_pull_request(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A closed pull request and one that only relates to the issue carry none of its work."""
    place(repositories, issue, preset["In Review"])
    open_pull_request(repositories, number=11, title="ABC-1: abandoned")
    events.handle_record(
        repositories,
        sqs_record(
            pull_request_event(
                action="closed", merged=False, state="closed", title="ABC-1: abandoned", number=11, node_id="PR_node_11"
            )
        ),
    )
    open_pull_request(repositories, number=12, title="A side change", body="Relates to ABC-1")

    events.handle_record(repositories, sqs_record(merged_event("ABC-1: the change", base="main")))

    assert status_of(repositories, issue.issue_id) == preset["Done"]


def test_a_bare_key_merge_still_takes_a_rule_into_a_started_status(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A rule for any branch into a started status still moves a bare key forward on merge."""
    add_rule(repositories, "pr_merged", preset["On Staging"], "release/*")
    place(repositories, issue, preset["In Review"])

    events.handle_record(repositories, sqs_record(merged_event("ABC-1 a change", base="release/1")))

    assert status_of(repositories, issue.issue_id) == preset["On Staging"]


def test_a_merge_into_an_unnamed_branch_moves_nothing(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """With only branch rules for a trigger, a branch none of them name keeps the status."""
    before = status_of(repositories, issue.issue_id)

    events.handle_record(repositories, sqs_record(merged_event("Fixes ABC-1", base="feature/x")))

    assert status_of(repositories, issue.issue_id) == before


def test_a_branch_rule_beats_a_rule_for_any_branch(
    repositories: Any,
    installed: str,
    issue: Any,
    status_ids: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """The specific rule wins whatever order the rules were stored in."""
    add_rule(repositories, "pr_merged", status_ids["completed"])
    add_rule(repositories, "pr_merged", status_ids["started"], "release/*")

    events.handle_record(repositories, sqs_record(merged_event("ABC-1 a change", base="release/1.2")))

    assert status_of(repositories, issue.issue_id) == status_ids["started"]


def test_a_promotion_moves_every_issue_its_commits_name_to_done(
    repositories: Any,
    workspace: str,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """Keys only in the commit messages, well past one page of them, still move on a merge into main."""
    second = seed_issue(repositories, workspace, TEAM, "01JB0000000000000000000IS7", "ABC", 2)
    pr_commits.messages = [f"chore: routine change {index}" for index in range(260)]
    pr_commits.messages[3] = "ABC-1 First change (#10)\n\nFixes ABC-1"
    pr_commits.messages[255] = "Fix the thing\n\nFixes ABC-2"

    events.handle_record(
        repositories,
        sqs_record(merged_event("Promote staging to main", base="main", body="Release of the week.")),
    )

    assert status_of(repositories, issue.issue_id) == preset["Done"]
    assert status_of(repositories, second.issue_id) == preset["Done"]
    assert pr_commits.calls == [
        {
            "installation_id": INSTALLATION_ID,
            "repository_id": REPOSITORY_ID,
            "number": "7",
            "base_sha": "cafebabe",
            "head_sha": "deadbeef",
        }
    ]


def test_an_unreadable_commit_list_still_applies_the_title(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A repository GitHub no longer shows reads as no commits rather than failing the delivery."""
    from webbpulse.integrations.github import GitHubNotFound

    pr_commits.error = GitHubNotFound("gone")

    events.handle_record(repositories, sqs_record(merged_event("ABC-1 a change", base="staging")))

    assert status_of(repositories, issue.issue_id) == preset["On Staging"]


def test_a_rate_limited_commit_list_retries_the_record(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A rate limit raises before any write, so the queue redelivers the whole record."""
    from webbpulse.integrations.github import GitHubRateLimited

    pr_commits.error = GitHubRateLimited("slow down")
    before = status_of(repositories, issue.issue_id)

    with pytest.raises(GitHubRateLimited):
        events.handle_record(repositories, sqs_record(merged_event("ABC-1 a change", base="main")))

    assert status_of(repositories, issue.issue_id) == before
    assert repositories.github.list_links_for_issue(WORKSPACE, issue.issue_id).items == []


def _received_record(payload: Any) -> tuple[Any, str, dict[str, Any]]:
    """Send one delivery to a moto queue and receive it, as the event source mapping hands it over."""
    import boto3

    sqs = boto3.client("sqs", region_name="us-west-2")
    url = sqs.create_queue(QueueName="standupless-test-github-events")["QueueUrl"]
    arn = sqs.get_queue_attributes(QueueUrl=url, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
    record = sqs_record(payload)
    sqs.send_message(QueueUrl=url, MessageBody=record["body"])
    [message] = sqs.receive_message(QueueUrl=url, VisibilityTimeout=0)["Messages"]
    record.update({"messageId": message["MessageId"], "receiptHandle": message["ReceiptHandle"], "eventSourceARN": arn})
    return sqs, url, record


@pytest.mark.parametrize(("retry_after", "seconds"), [(1800.0, 1800), (None, 60)])
def test_a_rate_limited_record_is_hidden_for_as_long_as_github_asked(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
    monkeypatch: pytest.MonkeyPatch,
    retry_after: float | None,
    seconds: int,
) -> None:
    """The record still fails, but its message stays out of sight rather than retrying into the limit."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from webbpulse.events import events_path
    from webbpulse.integrations.github import GitHubRateLimited

    pr_commits.error = GitHubRateLimited("GET commits answered 403", retry_after=retry_after)
    sqs, url, record = _received_record(merged_event("ABC-1 a change", base="main"))
    changed: list[int] = []
    real = events.rate_limits.defer

    def spy(received: Any, delay: float, *, client: Any | None = None) -> bool:
        """Record the hold asked for, then make it on the moto queue."""
        changed.append(events.rate_limits.visibility_seconds(delay))
        return real(received, delay, client=sqs)

    monkeypatch.setattr(events.rate_limits, "defer", spy)
    app = FastAPI()
    app.include_router(events.build_router(repositories))

    response = TestClient(app).post(events_path(), json={"Records": [record]})

    assert response.json()["batchItemFailures"] == [{"itemIdentifier": record["messageId"]}]
    assert changed == [seconds]
    assert sqs.receive_message(QueueUrl=url).get("Messages", []) == []


def test_a_failure_that_is_not_a_rate_limit_keeps_the_queue_timeout(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """Only a rate limit holds a message back; any other failure is the queue's to retry as before."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from webbpulse.events import events_path

    pr_commits.error = RuntimeError("boom")
    sqs, url, record = _received_record(merged_event("ABC-1 a change", base="main"))
    app = FastAPI()
    app.include_router(events.build_router(repositories))

    response = TestClient(app).post(events_path(), json={"Records": [record]})

    assert response.json()["batchItemFailures"] == [{"itemIdentifier": record["messageId"]}]
    assert len(sqs.receive_message(QueueUrl=url).get("Messages", [])) == 1


def test_a_team_on_the_defaults_never_reads_the_commits(
    repositories: Any,
    installed: str,
    issue: Any,
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A commit key carries no magic word, so a default team has no use for the list."""
    events.handle_record(repositories, sqs_record(merged_event("Fixes ABC-1", base="main")))

    assert pr_commits.calls == []


def test_an_opened_promotion_does_not_read_the_commits(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """Only a merge reads the commit list, so opening a promotion moves no shipped issue back to review."""
    pr_commits.messages = ["ABC-1 First change"]

    events.handle_record(repositories, sqs_record(pull_request_event(title="Promote staging", base="main")))

    assert pr_commits.calls == []
    assert status_of(repositories, issue.issue_id) != preset["In Review"]


def place(repositories: Any, issue: Any, status_id: str) -> None:
    """Put one issue in a status before the delivery under test was raised."""
    row = repositories.issues.get(WORKSPACE, issue.issue_id)
    assert row is not None
    repositories.issues.replace(
        row.model_copy(update={"status_id": status_id, "updated_at": utc_now() - timedelta(hours=1)})
    )


def test_an_opened_promotion_carrying_fixes_keys_leaves_staged_issues_on_staging(
    repositories: Any,
    workspace: str,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A promotion naming shipped work moves none of it back to In Review, Done included."""
    second = seed_issue(repositories, workspace, TEAM, "01JB0000000000000000000IS7", "ABC", 2)
    place(repositories, issue, preset["On Staging"])
    place(repositories, second, preset["Done"])

    events.handle_record(
        repositories,
        sqs_record(
            pull_request_event(
                title="Promote staging to main", body="Fixes ABC-1\nFixes ABC-2", branch="promote/2026-09-28-a"
            )
        ),
    )

    assert status_of(repositories, issue.issue_id) == preset["On Staging"]
    assert status_of(repositories, second.issue_id) == preset["Done"]
    assert len(repositories.github.list_links_for_issue(WORKSPACE, issue.issue_id).items) == 1


def test_a_promotion_ready_for_review_or_edited_leaves_staged_issues(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """Readying a draft or typing a key into an open pull request is held to the same rule."""
    place(repositories, issue, preset["On Staging"])

    events.handle_record(
        repositories, sqs_record(pull_request_event(action="edited", title="Promote", body="Fixes ABC-1"))
    )
    events.handle_record(
        repositories, sqs_record(pull_request_event(action="ready_for_review", title="Promote", body="Fixes ABC-1"))
    )

    assert status_of(repositories, issue.issue_id) == preset["On Staging"]


def test_a_merged_promotion_carrying_fixes_keys_moves_staged_issues_to_done(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """The merge into main is a forward move, so it still lands."""
    place(repositories, issue, preset["On Staging"])

    events.handle_record(repositories, sqs_record(merged_event("Promote", base="main", body="Fixes ABC-1")))

    assert status_of(repositories, issue.issue_id) == preset["Done"]


def test_a_late_merge_into_staging_leaves_a_done_issue_done(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A merge moves forward only, so a staging merge never reopens a shipped issue."""
    place(repositories, issue, preset["Done"])

    events.handle_record(repositories, sqs_record(merged_event("Fixes ABC-1", base="staging")))

    assert status_of(repositories, issue.issue_id) == preset["Done"]


def test_an_opened_pull_request_still_moves_an_issue_forward_within_its_category(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    status_ids: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """In Progress to In Review is a later position in the same category, so it moves."""
    place(repositories, issue, status_ids["started"])

    events.handle_record(repositories, sqs_record(pull_request_event(base="staging")))

    assert status_of(repositories, issue.issue_id) == preset["In Review"]


def test_a_closed_pull_request_rule_may_still_move_an_issue_back(
    repositories: Any,
    installed: str,
    issue: Any,
    status_ids: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """An abandoned pull request is not held to the forward-only rule."""
    add_rule(repositories, "pr_closed", status_ids["unstarted"])
    place(repositories, issue, status_ids["started"])

    events.handle_record(repositories, sqs_record(pull_request_event(action="closed", state="closed")))

    assert status_of(repositories, issue.issue_id) == status_ids["unstarted"]


def test_a_referencing_pull_request_leaves_an_issue_its_merged_fix_put_on_staging(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A `Refs` pull request opened and readied after the `Fixes` merge never moves the issue back to In Review."""
    place(repositories, issue, preset["In Review"])
    events.handle_record(
        repositories,
        sqs_record(
            pull_request_event(
                action="closed", merged=True, state="closed", title="A change", body="Fixes ABC-1", base="staging"
            )
        ),
    )
    assert status_of(repositories, issue.issue_id) == preset["On Staging"]

    for action in ("opened", "ready_for_review"):
        events.handle_record(
            repositories,
            sqs_record(
                pull_request_event(
                    action=action, title="Other work", body="Refs ABC-1", base="staging", number=8, node_id="PR_refs"
                )
            ),
        )

    assert status_of(repositories, issue.issue_id) == preset["On Staging"]
    assert len(repositories.github.list_links_for_issue(WORKSPACE, issue.issue_id).items) == 2


def test_an_abandoned_referencing_pull_request_leaves_an_issue_its_merged_fix_moved(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    status_ids: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """Once a closing pull request has merged, a `pr_closed` rule is held to forward only as well."""
    add_rule(repositories, "pr_closed", status_ids["unstarted"])
    place(repositories, issue, preset["In Review"])
    events.handle_record(
        repositories,
        sqs_record(
            pull_request_event(
                action="closed", merged=True, state="closed", title="A change", body="Fixes ABC-1", base="staging"
            )
        ),
    )

    events.handle_record(
        repositories,
        sqs_record(
            pull_request_event(
                action="closed", state="closed", title="Other work", body="Refs ABC-1", number=8, node_id="PR_refs"
            )
        ),
    )

    assert status_of(repositories, issue.issue_id) == preset["On Staging"]


def test_a_merged_promotion_still_moves_an_issue_forward_after_its_fix_merged(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """Forward moves still land once a closing pull request merged, so the promotion takes the issue to Done."""
    place(repositories, issue, preset["In Review"])
    events.handle_record(
        repositories,
        sqs_record(
            pull_request_event(
                action="closed", merged=True, state="closed", title="A change", body="Fixes ABC-1", base="staging"
            )
        ),
    )

    events.handle_record(
        repositories,
        sqs_record(
            pull_request_event(
                action="closed",
                merged=True,
                state="closed",
                title="Promote staging to main",
                body="Fixes ABC-1",
                branch="staging",
                base="main",
                number=9,
                node_id="PR_promote",
            )
        ),
    )

    assert status_of(repositories, issue.issue_id) == preset["Done"]


FORK_AUTHOR_ID = 7070

BOT_AUTHOR_ID = 8080

MEMBER_GITHUB_ID = 5151


def link_github_account(repositories: Any, github_id: int, user_id: str) -> None:
    """Record that a workspace member linked one GitHub account."""
    repositories.oauth_links.put(
        OAuthLinkRecord(
            provider_subject=f"github#{github_id}",
            provider="github",
            subject=str(github_id),
            user_id=user_id,
            linked_at=utc_now().isoformat(),
        )
    )


def links_of(repositories: Any, issue: Any) -> list[Any]:
    """The pull request links one issue has."""
    return list(repositories.github.list_links_for_issue(WORKSPACE, issue.issue_id).items)


def test_a_fork_pull_request_from_an_outsider_links_nothing_and_posts_nothing(
    repositories: Any,
    installed: str,
    issue: Any,
    hidden_issue: Any,
    status_ids: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """An unlinked author with no standing in the repository cannot move or echo any issue."""
    repositories.memberships.set_team_private(WORKSPACE, OTHER_TEAM, True)
    before = repositories.issues.get(WORKSPACE, issue.issue_id).status_id

    events.handle_record(
        repositories,
        sqs_record(
            pull_request_event(
                title="Fixes ABC-1 and XYZ-1",
                branch="abc-1-xyz-1",
                author_association="NONE",
                author_id=FORK_AUTHOR_ID,
                head_repository="outsider/standupless",
            )
        ),
    )

    assert links_of(repositories, issue) == []
    assert links_of(repositories, hidden_issue) == []
    assert repositories.issues.get(WORKSPACE, issue.issue_id).status_id == before
    assert status_ids["started"] != before
    assert enqueued == []


@pytest.mark.parametrize("association", ["CONTRIBUTOR", "FIRST_TIME_CONTRIBUTOR", "FIRST_TIMER", "NONE", ""])
def test_no_untrusted_association_links_anything(
    repositories: Any,
    installed: str,
    issue: Any,
    enqueued: list[tuple[str, Any]],
    github_env: None,
    association: str,
) -> None:
    """Only owners, organization members and collaborators are trusted without a linked account."""
    events.handle_record(
        repositories,
        sqs_record(
            pull_request_event(
                author_association=association, author_id=FORK_AUTHOR_ID, head_repository="outsider/standupless"
            )
        ),
    )

    assert links_of(repositories, issue) == []
    assert enqueued == []


def test_a_bot_pull_request_from_a_same_repository_branch_links_and_moves_its_issue(
    repositories: Any,
    installed: str,
    issue: Any,
    hidden_issue: Any,
    status_ids: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A GitHub App bot has no association, but its branch in the base repository vouches for it."""
    repositories.memberships.set_team_private(WORKSPACE, OTHER_TEAM, True)

    events.handle_record(
        repositories,
        sqs_record(
            pull_request_event(
                title="ABC-1 and XYZ-1",
                author_association="NONE",
                author_id=BOT_AUTHOR_ID,
                author_type="Bot",
            )
        ),
    )

    assert len(links_of(repositories, issue)) == 1
    assert links_of(repositories, hidden_issue) == []
    assert repositories.issues.get(WORKSPACE, issue.issue_id).status_id == status_ids["started"]


def test_a_bot_pull_request_from_a_fork_links_nothing(
    repositories: Any,
    installed: str,
    issue: Any,
    status_ids: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A bot author earns nothing from a fork's branch, so the fork protection still holds."""
    before = repositories.issues.get(WORKSPACE, issue.issue_id).status_id

    events.handle_record(
        repositories,
        sqs_record(
            pull_request_event(
                author_association="NONE",
                author_id=BOT_AUTHOR_ID,
                author_type="Bot",
                head_repository="outsider/standupless",
            )
        ),
    )

    assert links_of(repositories, issue) == []
    assert repositories.issues.get(WORKSPACE, issue.issue_id).status_id == before
    assert enqueued == []


def test_a_fork_whose_head_repository_was_deleted_links_nothing(
    repositories: Any,
    installed: str,
    issue: Any,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """GitHub reports a deleted fork's head repository as null, which is never the base repository."""
    record = pull_request_event(author_association="NONE", author_id=BOT_AUTHOR_ID, author_type="Bot")
    record["body"]["pull_request"]["head"]["repo"] = None

    events.handle_record(repositories, sqs_record(record))

    assert links_of(repositories, issue) == []
    assert enqueued == []


def test_a_linked_member_links_issues_in_an_unpinned_repository(
    repositories: Any,
    installed: str,
    issue: Any,
    hidden_issue: Any,
    status_ids: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A workspace member's pull request still links across teams, whatever GitHub calls them."""
    link_github_account(repositories, MEMBER_GITHUB_ID, MEMBER)

    events.handle_record(
        repositories,
        sqs_record(
            pull_request_event(
                title="ABC-1 and XYZ-1",
                author_association="CONTRIBUTOR",
                author_id=MEMBER_GITHUB_ID,
                head_repository="mel/standupless",
            )
        ),
    )

    assert len(links_of(repositories, issue)) == 1
    assert len(links_of(repositories, hidden_issue)) == 1
    assert repositories.issues.get(WORKSPACE, issue.issue_id).status_id == status_ids["started"]
    assert [envelope.payload["keys"] for _url, envelope in enqueued if "keys" in envelope.payload] == [
        ["ABC-1", "XYZ-1"]
    ]


def test_a_linked_member_does_not_reach_a_private_team_they_are_outside(
    repositories: Any,
    installed: str,
    issue: Any,
    hidden_issue: Any,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """An unpinned repository reaches a private team only for an author who can see it."""
    repositories.memberships.set_team_private(WORKSPACE, OTHER_TEAM, True)
    link_github_account(repositories, MEMBER_GITHUB_ID, MEMBER)

    events.handle_record(
        repositories,
        sqs_record(pull_request_event(title="ABC-1 and XYZ-1", author_id=MEMBER_GITHUB_ID)),
    )

    assert len(links_of(repositories, issue)) == 1
    assert links_of(repositories, hidden_issue) == []
    assert [envelope.payload["keys"] for _url, envelope in enqueued if "keys" in envelope.payload] == [["ABC-1"]]


def test_a_linked_member_of_a_private_team_reaches_it(
    repositories: Any,
    installed: str,
    hidden_issue: Any,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """Membership of the private team is what lets an author's pull request name it."""
    repositories.memberships.set_team_private(WORKSPACE, OTHER_TEAM, True)
    add_team_member(repositories, WORKSPACE, OTHER_TEAM, MEMBER, "member")
    link_github_account(repositories, MEMBER_GITHUB_ID, MEMBER)

    events.handle_record(
        repositories,
        sqs_record(pull_request_event(title="XYZ-1 a change", author_id=MEMBER_GITHUB_ID)),
    )

    assert len(links_of(repositories, hidden_issue)) == 1


def test_an_unlinked_collaborator_reaches_open_teams_but_not_private_ones(
    repositories: Any,
    installed: str,
    issue: Any,
    hidden_issue: Any,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """Standing in the repository alone is enough for an open team and never for a private one."""
    repositories.memberships.set_team_private(WORKSPACE, OTHER_TEAM, True)

    events.handle_record(
        repositories,
        sqs_record(
            pull_request_event(title="ABC-1 and XYZ-1", author_association="COLLABORATOR", author_id=FORK_AUTHOR_ID)
        ),
    )

    assert len(links_of(repositories, issue)) == 1
    assert links_of(repositories, hidden_issue) == []


def test_the_write_back_job_carries_the_repository_visibility(
    repositories: Any,
    installed: str,
    issue: Any,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """The delivery's own word on visibility rides with the job, so a public repository gets no titles."""
    record = pull_request_event()
    record["body"]["repository"]["private"] = False

    events.handle_record(repositories, sqs_record(record))

    jobs = [envelope.payload for _url, envelope in enqueued if envelope.payload.get("kind") == "github.writeback"]
    assert [job["repository_private"] for job in jobs] == [False]


def test_a_bare_mention_in_the_body_links_the_issue_without_moving_it(
    repositories: Any,
    installed: str,
    issue: Any,
    status_ids: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A key the body names in passing links the pull request and leaves the status alone."""
    events.handle_record(
        repositories,
        sqs_record(pull_request_event(title="A change", branch="work", body="The writer lives in ABC-1.")),
    )

    links = repositories.github.list_links_for_issue(WORKSPACE, issue.issue_id).items
    assert [link["issue_key"] for link in links] == ["ABC-1"]
    moved = repositories.issues.get(WORKSPACE, issue.issue_id)
    assert moved is not None
    assert moved.status_id == issue.status_id


@pytest.mark.parametrize(
    ("title", "branch", "body"),
    [
        ("ABC-1 a change", "work", ""),
        ("A change", "abc-1-a-change", ""),
        ("A change", "work", "Fixes ABC-1"),
        ("A change", "work", "Refs ABC-1"),
        ("A change", "work", "Part of ABC-1"),
    ],
)
def test_the_branch_the_title_or_a_magic_word_moves_the_issue(
    repositories: Any,
    installed: str,
    issue: Any,
    status_ids: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
    title: str,
    branch: str,
    body: str,
) -> None:
    """Each of the sources Linear reads moves the issue to started on open."""
    events.handle_record(repositories, sqs_record(pull_request_event(title=title, branch=branch, body=body)))

    moved = repositories.issues.get(WORKSPACE, issue.issue_id)
    assert moved is not None
    assert moved.status_id == status_ids["started"]


@pytest.mark.parametrize(
    ("action", "merged", "state"),
    [("opened", False, "open"), ("ready_for_review", False, "open"), ("closed", True, "closed")],
)
@pytest.mark.parametrize("word", ["Relates to", "Related to"])
def test_a_related_word_links_the_issue_and_moves_nothing(
    repositories: Any,
    installed: str,
    issue: Any,
    enqueued: list[tuple[str, Any]],
    github_env: None,
    action: str,
    merged: bool,
    state: str,
    word: str,
) -> None:
    """A pull request that only relates to an issue links it, and no open, ready or merge moves it."""
    events.handle_record(
        repositories,
        sqs_record(
            pull_request_event(
                action=action,
                merged=merged,
                state=state,
                title="ABC-1 Side change",
                branch="abc-1-side",
                body=f"{word} ABC-1",
            )
        ),
    )

    links = repositories.github.list_links_for_issue(WORKSPACE, issue.issue_id).items
    assert [(link["issue_key"], link["moves_status"]) for link in links] == [("ABC-1", False)]
    assert status_of(repositories, issue.issue_id) == issue.status_id


def test_an_updates_word_moves_the_issue_on_open(
    repositories: Any,
    installed: str,
    issue: Any,
    status_ids: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """`Updates` is a contributing word, so the issue starts as the pull request opens."""
    events.handle_record(repositories, sqs_record(pull_request_event(title="A change", body="Updates ABC-1")))

    assert status_of(repositories, issue.issue_id) == status_ids["started"]


def test_a_bare_mention_edited_into_a_magic_word_moves_the_issue(
    repositories: Any,
    installed: str,
    issue: Any,
    status_ids: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """An edit that turns a passing mention into `Refs` starts the issue, as a new link does."""
    events.handle_record(
        repositories,
        sqs_record(pull_request_event(title="A change", body="See ABC-1.", updated_at="2026-10-01T00:00:00Z")),
    )
    events.handle_record(
        repositories,
        sqs_record(
            pull_request_event(action="edited", title="A change", body="Refs ABC-1", updated_at="2026-10-01T00:05:00Z")
        ),
    )

    moved = repositories.issues.get(WORKSPACE, issue.issue_id)
    assert moved is not None
    assert moved.status_id == status_ids["started"]


def test_a_merge_does_not_move_an_issue_the_body_only_mentions(
    repositories: Any,
    installed: str,
    issue: Any,
    status_ids: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A merged pull request moves nothing for a key its body names in passing."""
    events.handle_record(
        repositories,
        sqs_record(
            pull_request_event(
                action="closed", merged=True, state="closed", title="A change", body="Unrelated to ABC-1."
            )
        ),
    )

    moved = repositories.issues.get(WORKSPACE, issue.issue_id)
    assert moved is not None
    assert moved.status_id == issue.status_id


@pytest.mark.parametrize("body", ["Fixes ABC-1. Refs ABC-2.", "Fixes ABC-1, refs ABC-2"])
def test_a_merge_into_main_closes_the_fixed_key_and_holds_the_referenced_one(
    repositories: Any,
    workspace: str,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
    body: str,
) -> None:
    """A `Refs` key after a `Fixes` key links the pull request and keeps its status on merge."""
    second = seed_issue(repositories, workspace, TEAM, "01JB0000000000000000000IS7", "ABC", 2)
    before = status_of(repositories, second.issue_id)

    events.handle_record(repositories, sqs_record(merged_event("A change", base="main", body=body)))

    assert status_of(repositories, issue.issue_id) == preset["Done"]
    assert status_of(repositories, second.issue_id) == before
    assert len(repositories.github.list_links_for_issue(WORKSPACE, second.issue_id).items) == 1


def test_a_merge_closes_every_key_in_a_fixes_list(
    repositories: Any,
    workspace: str,
    installed: str,
    issue: Any,
    status_ids: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """`Fixes ABC-1, ABC-2` closes both issues under the default rules."""
    second = seed_issue(repositories, workspace, TEAM, "01JB0000000000000000000IS7", "ABC", 2)

    events.handle_record(repositories, sqs_record(merged_event("A change", base="main", body="Fixes ABC-1, ABC-2")))

    assert status_of(repositories, issue.issue_id) == status_ids["completed"]
    assert status_of(repositories, second.issue_id) == status_ids["completed"]


def test_a_refs_merge_into_staging_reaches_on_staging_even_when_the_title_and_branch_name_the_key(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """Partial work merged into staging takes the staging rule, since that status does not finish the issue."""
    place(repositories, issue, preset["In Review"])

    events.handle_record(
        repositories,
        sqs_record(
            pull_request_event(
                action="closed",
                merged=True,
                state="closed",
                title="ABC-1 First slice",
                body="Refs ABC-1",
                branch="abc-1-first-slice",
                base="staging",
            )
        ),
    )

    assert status_of(repositories, issue.issue_id) == preset["On Staging"]


def test_a_refs_merge_into_a_branch_whose_rule_finishes_the_issue_holds_it(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A `Refs` merge into main never takes the main rule into Done, branch scoped or not."""
    place(repositories, issue, preset["In Review"])

    events.handle_record(repositories, sqs_record(merged_event("A change", base="main", body="Refs ABC-1")))

    assert status_of(repositories, issue.issue_id) == preset["In Review"]


def test_a_refs_merge_holds_the_issue_where_only_a_rule_for_any_branch_applies(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A rule for any branch is the team's closing rule, so a merge that only references the issue skips it."""
    place(repositories, issue, preset["In Review"])
    add_rule(repositories, "pr_merged", preset["On Staging"])

    events.handle_record(repositories, sqs_record(merged_event("A change", base="release", body="Refs ABC-1")))

    assert status_of(repositories, issue.issue_id) == preset["In Review"]


def test_a_refs_merge_holds_the_issue_when_a_commit_says_fixes(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """The webbpulse-python #222 case: a commit's `Fixes` does not outvote the body's `Refs` on a merge."""
    place(repositories, issue, preset["In Review"])
    pr_commits.messages = ["ABC-1 a change\n\nFixes ABC-1", "ABC-1 a follow up"]

    events.handle_record(
        repositories,
        sqs_record(merged_event("ABC-1 a change", base="main", body="Refs ABC-1")),
    )

    assert status_of(repositories, issue.issue_id) == preset["In Review"]
    link = stored_link(repositories, issue)
    assert link["holds_on_merge"] is True
    assert link.get("magic_word") is None
    assert link.get("applied_status_id") is None


def test_a_refs_merge_stays_held_when_the_edit_arrives_after_the_merge(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """The merge decides from the body it carries, and the edit delivered behind it changes nothing."""
    place(repositories, issue, preset["In Review"])
    pr_commits.messages = ["ABC-1 a change\n\nFixes ABC-1"]

    merge = pull_request_event(
        action="closed",
        merged=True,
        state="closed",
        title="ABC-1 a change",
        body="Refs ABC-1",
        updated_at=github_time(-1),
    )
    events.handle_record(repositories, sqs_record(merge))
    events.handle_record(
        repositories,
        sqs_record(
            pull_request_event(action="edited", title="ABC-1 a change", body="Refs ABC-1", updated_at=github_time(-2))
        ),
    )

    assert status_of(repositories, issue.issue_id) == preset["In Review"]
    link = stored_link(repositories, issue)
    assert link["pr_state"] == "merged"
    assert link["holds_on_merge"] is True


def test_a_fixes_merge_still_closes_when_a_stale_edit_arrives_after_it(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A merge carrying `Fixes` closes, and an older edit saying `Refs` neither reopens it nor rewrites the link."""
    place(repositories, issue, preset["In Review"])

    merge = pull_request_event(
        action="closed",
        merged=True,
        state="closed",
        title="ABC-1 a change",
        body="Fixes ABC-1",
        updated_at=github_time(-1),
    )
    events.handle_record(repositories, sqs_record(merge))
    events.handle_record(
        repositories,
        sqs_record(
            pull_request_event(action="edited", title="ABC-1 a change", body="Refs ABC-1", updated_at=github_time(-2))
        ),
    )

    assert status_of(repositories, issue.issue_id) == preset["Done"]
    link = stored_link(repositories, issue)
    assert link["magic_word"] == "fixes"
    assert link["holds_on_merge"] is False


def test_a_refs_merge_holds_when_the_edit_arrives_before_the_merge(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """The in-order delivery of the same edit lands on the same answer as the edit arriving late."""
    place(repositories, issue, preset["In Review"])
    pr_commits.messages = ["ABC-1 a change\n\nFixes ABC-1"]

    events.handle_record(
        repositories,
        sqs_record(
            pull_request_event(action="edited", title="ABC-1 a change", body="Refs ABC-1", updated_at=github_time(-2))
        ),
    )
    merge = pull_request_event(
        action="closed",
        merged=True,
        state="closed",
        title="ABC-1 a change",
        body="Refs ABC-1",
        updated_at=github_time(-1),
    )
    events.handle_record(repositories, sqs_record(merge))

    assert status_of(repositories, issue.issue_id) == preset["In Review"]
    assert stored_link(repositories, issue)["holds_on_merge"] is True


def test_an_opened_refs_pull_request_still_starts_the_issue(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """Holding on merge leaves the opening move a `Refs` key makes as it was."""
    events.handle_record(
        repositories, sqs_record(pull_request_event(title="A change", body="Fixes ABC-2. Refs ABC-1."))
    )

    assert status_of(repositories, issue.issue_id) == preset["In Review"]


def merge_into_staging(repositories: Any, *, number: int, title: str, body: str, branch: str) -> None:
    """Merge one feature pull request into staging, as its own pull request with its own node."""
    events.handle_record(
        repositories,
        sqs_record(
            pull_request_event(
                action="closed",
                merged=True,
                state="closed",
                title=title,
                body=body,
                branch=branch,
                base="staging",
                number=number,
                node_id=f"PR_node_{number}",
            )
        ),
    )


def merge_promotion(
    repositories: Any,
    pr_commits: PullRequestCommits,
    messages: list[str],
    *,
    title: str = "Promote staging to main",
    body: str = "Release of the day.",
    number: int = 90,
    branch: str = "promote/2026-10-23-release",
) -> None:
    """Merge a promotion into main whose commits are the given squash commit messages."""
    pr_commits.messages = messages
    events.handle_record(
        repositories,
        sqs_record(
            pull_request_event(
                action="closed",
                merged=True,
                state="closed",
                title=title,
                body=body,
                branch=branch,
                base="main",
                number=number,
                node_id=f"PR_node_promotion_{number}",
            )
        ),
    )


def open_pull_request(repositories: Any, *, number: int, title: str, body: str = "") -> None:
    """Open one pull request into staging, as its own pull request with its own node."""
    events.handle_record(
        repositories,
        sqs_record(
            pull_request_event(
                action="opened",
                title=title,
                body=body,
                branch=f"slice-{number}",
                base="staging",
                number=number,
                node_id=f"PR_node_{number}",
            )
        ),
    )


def release_holds(repositories: Any, issue: Any) -> list[Any]:
    """The pull requests each `release_held` activity entry on the issue names, oldest first."""
    rows = repositories.activity.list_for_issue(WORKSPACE, issue.issue_id).items
    return [row["to_value"] for row in reversed(rows) if row.get("field") == "release_held"]


@pytest.mark.parametrize("message", ["ABC-1 side change (#10)", "ABC-1 side change (#10)\n\nRelates to ABC-1"])
def test_a_promotion_leaves_an_issue_its_shipped_pull_request_only_related_to(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
    message: str,
) -> None:
    """A `Relates to` merge moves nothing, and the promotion naming it in a squash title moves nothing either."""
    place(repositories, issue, preset["In Review"])
    merge_into_staging(repositories, number=10, title="ABC-1 side change", body="Relates to ABC-1", branch="abc-1-side")
    assert status_of(repositories, issue.issue_id) == preset["In Review"]

    merge_promotion(repositories, pr_commits, [message])

    assert status_of(repositories, issue.issue_id) == preset["In Review"]
    links = repositories.github.list_links_for_issue(WORKSPACE, issue.issue_id).items
    assert {link["pr_number"]: link["moves_status"] for link in links} == {10: False, 90: False}


def test_a_promotion_leaves_open_an_issue_its_shipped_pull_request_only_referenced(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A `Refs` merge moves the issue to On Staging, and the promotion naming it in a squash title leaves it there."""
    place(repositories, issue, preset["In Review"])
    merge_into_staging(repositories, number=10, title="ABC-1 partial", body="Refs ABC-1", branch="abc-1-partial")
    assert status_of(repositories, issue.issue_id) == preset["On Staging"]

    merge_promotion(repositories, pr_commits, ["ABC-1 partial (#10)"])

    assert status_of(repositories, issue.issue_id) == preset["On Staging"]
    links = repositories.github.list_links_for_issue(WORKSPACE, issue.issue_id).items
    assert {link["pr_number"]: link["holds_on_merge"] for link in links} == {10: True, 90: True}


def test_a_promotion_closes_an_issue_its_shipped_pull_request_fixed(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A staging pull request that said `Fixes` is what lets the promotion finish the issue."""
    merge_into_staging(repositories, number=10, title="ABC-1 whole thing", body="Fixes ABC-1", branch="abc-1-whole")
    assert status_of(repositories, issue.issue_id) == preset["On Staging"]

    merge_promotion(repositories, pr_commits, ["ABC-1 whole thing (#10)"])

    assert status_of(repositories, issue.issue_id) == preset["Done"]


def test_a_promotion_closes_an_issue_its_shipped_pull_request_named_bare(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """STUP-1224: a title key with no other word reaches On Staging, and the release shipping it finishes it."""
    merge_into_staging(repositories, number=10, title="ABC-1 a change", body="", branch="abc-1-change")
    assert status_of(repositories, issue.issue_id) == preset["On Staging"]

    merge_promotion(repositories, pr_commits, ["ABC-1 a change (#10)"])

    assert status_of(repositories, issue.issue_id) == preset["Done"]
    links = repositories.github.list_links_for_issue(WORKSPACE, issue.issue_id).items
    assert {link["pr_number"]: link["holds_on_merge"] for link in links} == {10: False, 90: False}


def test_a_promotion_closes_an_issue_its_shipped_pull_request_named_only_in_the_branch(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A key only in the staging pull request's branch name finishes the issue when the release ships it."""
    merge_into_staging(repositories, number=10, title="A change", body="", branch="abc-1-change")

    merge_promotion(repositories, pr_commits, ["A change (#10)"])

    assert status_of(repositories, issue.issue_id) == preset["Done"]


def test_a_promotion_waits_for_a_linked_pull_request_still_open(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """FLAG-113: a release shipping one slice leaves the issue while another is open, and the next release closes it."""
    merge_into_staging(repositories, number=10, title="ABC-1: first slice", body="", branch="abc-1-first")
    open_pull_request(repositories, number=11, title="ABC-1: second slice")

    merge_promotion(repositories, pr_commits, ["ABC-1: first slice (#10)"], branch="staging")
    assert status_of(repositories, issue.issue_id) == preset["On Staging"]

    merge_into_staging(repositories, number=11, title="ABC-1: second slice", body="", branch="abc-1-second")
    merge_promotion(repositories, pr_commits, ["ABC-1: second slice (#11)"], number=91, branch="staging")

    assert status_of(repositories, issue.issue_id) == preset["Done"]


def test_a_promotion_waits_for_a_linked_pull_request_merged_but_not_in_the_release(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A pull request merged into staging that the release's commits do not carry keeps the issue open."""
    merge_into_staging(repositories, number=10, title="ABC-1: first slice", body="", branch="abc-1-first")
    merge_into_staging(repositories, number=11, title="ABC-1: second slice", body="", branch="abc-1-second")

    merge_promotion(repositories, pr_commits, ["ABC-1: first slice (#10)"])

    assert status_of(repositories, issue.issue_id) == preset["On Staging"]
    assert release_holds(repositories, issue) == []


def test_a_release_from_staging_ships_what_staging_held_when_it_merged(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """With no commit to cite, a merge from staging carries every pull request that merged into staging before it."""
    merge_into_staging(repositories, number=10, title="ABC-1: first slice", body="", branch="abc-1-first")
    merge_into_staging(repositories, number=11, title="ABC-1: second slice", body="", branch="abc-1-second")

    events.handle_record(
        repositories,
        sqs_record(
            pull_request_event(
                action="closed",
                merged=True,
                state="closed",
                title="Release 2026-12-26: ABC-1",
                branch="staging",
                base="main",
                number=92,
                node_id="PR_node_release",
            )
        ),
    )

    assert status_of(repositories, issue.issue_id) == preset["Done"]


def test_a_promotion_of_a_refs_pull_request_records_that_refs_held_it(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """STUP-331 still holds through a promotion, and the issue says every linked pull request shipped."""
    merge_into_staging(repositories, number=10, title="ABC-1 partial", body="Refs ABC-1", branch="abc-1-partial")

    merge_promotion(repositories, pr_commits, ["ABC-1 partial (#10)"])

    assert status_of(repositories, issue.issue_id) == preset["On Staging"]
    assert release_holds(repositories, issue) == [f"{REPOSITORY_FULL_NAME}#90"]


def test_a_held_promotion_with_unshipped_work_records_no_release_hold(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A `Refs` issue whose other pull request is still open has not shipped, so nothing is recorded."""
    merge_into_staging(repositories, number=10, title="ABC-1 partial", body="Refs ABC-1", branch="abc-1-partial")
    open_pull_request(repositories, number=11, title="ABC-1: the rest")

    merge_promotion(repositories, pr_commits, ["ABC-1 partial (#10)"])

    assert release_holds(repositories, issue) == []


def test_a_release_naming_the_key_bare_does_not_complete_a_partly_shipped_issue(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """STUP-787 (b): `ABC-1 1/n` into staging with 2/n open, then a release titled after ABC-1, leaves it On Staging."""
    place(repositories, issue, preset["In Review"])
    merge_into_staging(repositories, number=10, title="ABC-1 1/n: first slice", body="", branch="abc-1-first")
    open_pull_request(repositories, number=11, title="ABC-1 2/n: second slice")
    assert status_of(repositories, issue.issue_id) == preset["On Staging"]

    merge_promotion(
        repositories,
        pr_commits,
        ["ABC-1: Grant the deploy role (#10)"],
        title="Promote staging to main: ABC-1 deploy role grants",
        body="Release: #10 (ABC-1 1/n)",
    )

    assert status_of(repositories, issue.issue_id) == preset["On Staging"]
    links = repositories.github.list_links_for_issue(WORKSPACE, issue.issue_id).items
    assert {link["pr_number"]: link.get("magic_word") for link in links} == {10: None, 11: None, 90: None}


def test_a_release_naming_the_key_completes_an_issue_its_shipped_pull_request_fixed(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """STUP-787 (c): `Fixes ABC-1` in a staging pull request, then a release, moves the issue to Done."""
    place(repositories, issue, preset["In Review"])
    merge_into_staging(repositories, number=10, title="ABC-1: last slice", body="Fixes ABC-1", branch="abc-1-last")
    assert status_of(repositories, issue.issue_id) == preset["On Staging"]

    merge_promotion(
        repositories,
        pr_commits,
        ["ABC-1: last slice (#10)"],
        title="Promote staging to main: ABC-1 last slice",
        body="Release: #10",
    )

    assert status_of(repositories, issue.issue_id) == preset["Done"]
    links = repositories.github.list_links_for_issue(WORKSPACE, issue.issue_id).items
    assert {link["pr_number"]: link["magic_word"] for link in links} == {10: "fixes", 90: "fixes"}


def test_a_release_whose_refs_footer_lists_its_keys_completes_the_issues_its_staging_pull_requests_fixed(
    repositories: Any,
    workspace: str,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """STUP-934, the #975 shape: a release body ending in `Refs` with every key still finishes the fixed ones."""
    second = seed_issue(repositories, workspace, TEAM, "01JB0000000000000000000IS7", "ABC", 2)
    place(repositories, issue, preset["In Review"])
    place(repositories, second, preset["In Review"])
    merge_into_staging(repositories, number=10, title="ABC-1: first fix", body="Fixes ABC-1", branch="abc-1")
    merge_into_staging(repositories, number=11, title="ABC-2: second fix", body="Fixes ABC-2", branch="abc-2")
    assert status_of(repositories, issue.issue_id) == preset["On Staging"]
    assert status_of(repositories, second.issue_id) == preset["On Staging"]

    merge_promotion(
        repositories,
        pr_commits,
        ["ABC-1: first fix (#10)", "ABC-2: second fix (#11)"],
        title="Release 2026-12-09: two fixes",
        body="Ships #10 and #11.\n\nRefs ABC-1, ABC-2",
    )

    assert status_of(repositories, issue.issue_id) == preset["Done"]
    assert status_of(repositories, second.issue_id) == preset["Done"]
    for target in (issue, second):
        links = repositories.github.list_links_for_issue(WORKSPACE, target.issue_id).items
        release = next(link for link in links if link["pr_number"] == 90)
        assert release["magic_word"] == "fixes"
        assert release["holds_on_merge"] is False
        assert release["applied_status_id"] == preset["Done"]


def test_a_release_whose_refs_footer_lists_a_key_its_staging_pull_request_only_referenced_leaves_it(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A `Refs` release footer over a staging pull request that also said `Refs` keeps the issue On Staging."""
    place(repositories, issue, preset["In Review"])
    merge_into_staging(repositories, number=10, title="ABC-1: a slice", body="Refs ABC-1", branch="abc-1")

    merge_promotion(
        repositories,
        pr_commits,
        ["ABC-1: a slice (#10)"],
        title="Release 2026-12-09: a slice",
        body="Refs ABC-1",
    )

    assert status_of(repositories, issue.issue_id) == preset["On Staging"]
    links = repositories.github.list_links_for_issue(WORKSPACE, issue.issue_id).items
    assert {link["pr_number"]: link.get("magic_word") for link in links} == {10: None, 90: None}
    assert {link["pr_number"]: link["holds_on_merge"] for link in links} == {10: True, 90: True}


def test_a_release_whose_refs_footer_lists_a_key_keeps_it_held_against_an_uncited_fixes_commit(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A commit citing no shipped pull request cannot close a key the release body holds with `Refs`."""
    place(repositories, issue, preset["In Review"])

    merge_promotion(
        repositories,
        pr_commits,
        ["ABC-1 a direct change\n\nFixes ABC-1"],
        title="Release 2026-12-09: a direct change",
        body="Refs ABC-1",
    )

    assert status_of(repositories, issue.issue_id) == preset["In Review"]
    link = stored_link(repositories, issue)
    assert link.get("magic_word") is None
    assert link["holds_on_merge"] is True


def test_a_promotion_closes_an_issue_when_any_shipped_pull_request_fixed_it(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A `Refs` slice and the `Fixes` pull request that finished the work ship together, so the issue closes."""
    merge_into_staging(repositories, number=10, title="ABC-1 first slice", body="Refs ABC-1", branch="abc-1-first")
    merge_into_staging(repositories, number=11, title="ABC-1 last slice", body="Fixes ABC-1", branch="abc-1-last")

    merge_promotion(repositories, pr_commits, ["ABC-1 first slice (#10)", "ABC-1 last slice (#11)"])

    assert status_of(repositories, issue.issue_id) == preset["Done"]


@pytest.mark.parametrize(
    ("message", "expected"),
    [("ABC-1 pushed before the App (#3)", "On Staging"), ("ABC-1 pushed before the App (#3)\n\nFixes ABC-1", "Done")],
)
def test_a_promotion_reads_a_commit_no_pull_request_links_for_a_closing_word(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
    message: str,
    expected: str,
) -> None:
    """A commit citing a pull request the App never linked falls back to its text, which closes only with `Fixes`."""
    place(repositories, issue, preset["On Staging"])

    merge_promotion(repositories, pr_commits, [message])

    assert status_of(repositories, issue.issue_id) == preset[expected]


def test_a_merge_into_main_leaves_an_issue_the_pull_request_only_mentions(
    repositories: Any,
    workspace: str,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A key named only in prose, in the body and in a commit body, links without moving, as TF-120 should have."""
    fixed = seed_issue(repositories, workspace, TEAM, "01JB0000000000000000000IS7", "ABC", 2)
    place(repositories, issue, preset["On Staging"])
    pr_commits.messages = [
        "ABC-2: Cap entries at 120 characters\n\nThe API lowered the cap to 120 in ABC-1 so the policy fits.",
        "ABC-2: Note the cap in the README",
    ]

    events.handle_record(
        repositories,
        sqs_record(
            merged_event(
                "ABC-2: Cap entries at 120 characters",
                base="main",
                body="Matches the API, which ABC-1 (Other #312) changed.\n\nFixes ABC-2",
            )
        ),
    )

    assert status_of(repositories, issue.issue_id) == preset["On Staging"]
    assert status_of(repositories, fixed.issue_id) == preset["Done"]
    links = repositories.github.list_links_for_issue(WORKSPACE, issue.issue_id).items
    assert len(links) == 1
    assert links[0]["moves_status"] is False
    assert links[0].get("magic_word") is None


def test_a_promotion_leaves_an_issue_a_squash_body_only_mentions(
    repositories: Any,
    workspace: str,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A shipped pull request that fixed one issue and mentioned another finishes only the one it fixed."""
    fixed = seed_issue(repositories, workspace, TEAM, "01JB0000000000000000000IS7", "ABC", 2)
    place(repositories, issue, preset["On Staging"])
    merge_into_staging(
        repositories,
        number=10,
        title="ABC-2 cap entries",
        body="Matches the API, which ABC-1 changed.\n\nFixes ABC-2",
        branch="abc-2-cap",
    )

    merge_promotion(
        repositories,
        pr_commits,
        ["ABC-2 cap entries (#10)\n\n* ABC-2 cap entries\n\nThe API lowered the cap in ABC-1."],
    )

    assert status_of(repositories, issue.issue_id) == preset["On Staging"]
    assert status_of(repositories, fixed.issue_id) == preset["Done"]


def test_a_merge_into_main_still_closes_a_key_a_commit_body_fixes(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A closing word in a commit body still moves its key, since that is not a bare mention."""
    place(repositories, issue, preset["On Staging"])
    pr_commits.messages = ["Tidy the cap\n\nFixes ABC-1"]

    events.handle_record(repositories, sqs_record(merged_event("Tidy the cap", base="main")))

    assert status_of(repositories, issue.issue_id) == preset["Done"]


def edit_after_merge(repositories: Any, *, number: int, title: str, body: str, minutes: int = 5) -> None:
    """Edit a merged pull request: GitHub's `edited` delivery still says merged, with a newer `updated_at`."""
    events.handle_record(
        repositories,
        sqs_record(
            pull_request_event(
                action="edited",
                merged=True,
                state="closed",
                title=title,
                body=body,
                base="staging",
                number=number,
                node_id=f"PR_node_{number}",
                updated_at=github_time(minutes),
            )
        ),
    )


def referenced_in_a_release(repositories: Any, issue: Any) -> list[str]:
    """What a release reading the links would leave alone, of the seeded issue."""
    return referenced_only(repositories, WORKSPACE, REPOSITORY_ID, REPOSITORY_FULL_NAME, [issue.issue_id])


def test_an_edit_after_a_refs_merge_does_not_let_a_release_close_the_issue(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A `Refs` merge edited to `Fixes` stays a reference; only the title and stamp follow the edit."""
    place(repositories, issue, preset["In Review"])
    merge_into_staging(repositories, number=10, title="A change", body="Refs ABC-1", branch="work")
    assert referenced_in_a_release(repositories, issue) == [issue.issue_id]

    edit_after_merge(repositories, number=10, title="A retitled change", body="Fixes ABC-1")

    link = stored_link(repositories, issue)
    assert link["pr_title"] == "A retitled change"
    assert link["magic_word"] is None
    assert link["holds_on_merge"] is True
    assert referenced_in_a_release(repositories, issue) == [issue.issue_id]
    assert status_of(repositories, issue.issue_id) == preset["On Staging"]


def test_an_edit_after_a_fixes_merge_does_not_keep_the_issue_out_of_a_release(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A `Fixes` merge edited to `Refs`, or to drop the word, still closes when the release reaches its stage."""
    place(repositories, issue, preset["In Review"])
    merge_into_staging(repositories, number=10, title="A change", body="Fixes ABC-1", branch="work")

    edit_after_merge(repositories, number=10, title="A change", body="Refs ABC-1")
    edit_after_merge(repositories, number=10, title="ABC-1 a change", body="", minutes=6)

    link = stored_link(repositories, issue)
    assert link["magic_word"] == "fixes"
    assert not link["holds_on_merge"]
    assert referenced_in_a_release(repositories, issue) == []


def test_a_promotion_ignores_an_edit_made_after_its_shipped_pull_request_merged(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A squash title citing a `Refs` merge leaves the issue open even after that pull request says `Fixes`."""
    place(repositories, issue, preset["In Review"])
    merge_into_staging(repositories, number=10, title="ABC-1 partial", body="Refs ABC-1", branch="abc-1-partial")

    edit_after_merge(repositories, number=10, title="ABC-1 partial", body="Fixes ABC-1")
    merge_promotion(repositories, pr_commits, ["ABC-1 partial (#10)"])

    assert status_of(repositories, issue.issue_id) == preset["On Staging"]


def test_an_edit_that_overtakes_its_merge_leaves_the_merge_to_decide(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """The later edit arriving first neither stamps the row nor refuses the older merge delivery as stale."""
    place(repositories, issue, preset["In Review"])
    events.handle_record(
        repositories,
        sqs_record(
            pull_request_event(title="A change", body="Refs ABC-1", base="staging", updated_at=github_time(-30))
        ),
    )

    events.handle_record(
        repositories,
        sqs_record(
            pull_request_event(
                action="edited",
                merged=True,
                state="closed",
                title="A change",
                body="Fixes ABC-1",
                base="staging",
                updated_at=github_time(-1),
            )
        ),
    )
    assert stored_link(repositories, issue)["pr_state"] == "open"

    events.handle_record(
        repositories,
        sqs_record(
            pull_request_event(
                action="closed",
                merged=True,
                state="closed",
                title="A change",
                body="Refs ABC-1",
                base="staging",
                updated_at=github_time(-5),
            )
        ),
    )

    link = stored_link(repositories, issue)
    assert link["pr_state"] == "merged"
    assert link["magic_word"] is None
    assert link["holds_on_merge"] is True
    assert status_of(repositories, issue.issue_id) == preset["On Staging"]


def deliver_to_main(repositories: Any, *, number: int, title: str, body: str = "", merged: bool) -> None:
    """Open or merge one pull request into main, as its own pull request with its own node."""
    events.handle_record(
        repositories,
        sqs_record(
            pull_request_event(
                action="closed" if merged else "opened",
                merged=merged,
                state="closed" if merged else "open",
                title=title,
                body=body,
                branch=f"slice-{number}",
                base="main",
                number=number,
                node_id=f"PR_node_{number}",
            )
        ),
    )


def test_a_promotion_never_closes_an_issue_a_shipped_pull_request_named_only_in_a_commit(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A key only a commit's subject carried moves the issue to staging, and its release leaves it there."""
    pr_commits.messages = ["ABC-1: tweak"]
    merge_into_staging(repositories, number=50, title="Tidy logging", body="", branch="tw/logging")
    assert status_of(repositories, issue.issue_id) == preset["On Staging"]

    merge_promotion(repositories, pr_commits, ["Tidy logging (#50)"])

    assert status_of(repositories, issue.issue_id) == preset["On Staging"]
    assert release_holds(repositories, issue) == []


def test_a_release_shipping_the_last_refs_pull_request_closes_what_an_earlier_fixes_held(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A `Fixes` held back by an open pull request closes the issue once a later release ships that pull request."""
    merge_into_staging(repositories, number=10, title="Fix the thing", body="Fixes ABC-1", branch="fix-thing")
    open_pull_request(repositories, number=11, title="Part two", body="Refs ABC-1")
    merge_promotion(repositories, pr_commits, ["Fix the thing (#10)"], branch="staging")
    assert status_of(repositories, issue.issue_id) == preset["On Staging"]

    pr_commits.messages = []
    merge_into_staging(repositories, number=11, title="Part two", body="Refs ABC-1", branch="slice-11")
    second = repositories.github.get_link(WORKSPACE, f"PR_node_11#{issue.issue_id}")
    assert second is not None
    assert second.magic_word is None
    merge_promotion(repositories, pr_commits, ["Part two (#11)"], number=91, branch="staging")

    assert status_of(repositories, issue.issue_id) == preset["Done"]
    assert release_holds(repositories, issue) == []


def test_a_refs_merge_into_main_closes_what_an_earlier_fixes_merge_held(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """The last linked pull request to merge finishes the issue a closing word named, even when it only says `Refs`."""
    place(repositories, issue, preset["In Review"])
    deliver_to_main(repositories, number=11, title="Part two", body="Refs ABC-1", merged=False)
    deliver_to_main(repositories, number=10, title="Fix the thing", body="Fixes ABC-1", merged=True)
    assert status_of(repositories, issue.issue_id) == preset["In Review"]

    deliver_to_main(repositories, number=11, title="Part two", body="Refs ABC-1", merged=True)

    assert status_of(repositories, issue.issue_id) == preset["Done"]


def test_two_fixes_pull_requests_merged_together_close_the_issue_through_a_stale_index(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A native stack's merges each see the other merged once the links are read again, though the index lags."""
    place(repositories, issue, preset["In Review"])
    deliver_to_main(repositories, number=10, title="First", body="Fixes ABC-1", merged=False)
    deliver_to_main(repositories, number=11, title="Second", body="Fixes ABC-1", merged=False)
    deliver_to_main(repositories, number=10, title="First", body="Fixes ABC-1", merged=True)
    assert status_of(repositories, issue.issue_id) == preset["In Review"]

    listed = repositories.github.list_links_for_issue

    def lagging(*args: Any, **kwargs: Any) -> Page:
        """The index as it reads before the first merge reached it: every link still open."""
        page = listed(*args, **kwargs)
        items = [{**item, "pr_state": "open"} for item in page.items]
        return Page(items, page.last_evaluated_key, page.count, page.scanned_count)

    monkeypatch.setattr(repositories.github, "list_links_for_issue", lagging)
    deliver_to_main(repositories, number=11, title="Second", body="Fixes ABC-1", merged=True)

    assert status_of(repositories, issue.issue_id) == preset["Done"]


def test_a_shipped_refs_release_never_recloses_an_issue_reopened_after_its_fix_closed_it(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """Once a fix has closed the issue, a later `Refs` merge leaves a reopened issue open."""
    place(repositories, issue, preset["In Review"])
    deliver_to_main(repositories, number=10, title="Fix the thing", body="Fixes ABC-1", merged=True)
    assert status_of(repositories, issue.issue_id) == preset["Done"]
    place(repositories, issue, preset["In Review"])

    deliver_to_main(repositories, number=11, title="More work", body="Refs ABC-1", merged=True)

    assert status_of(repositories, issue.issue_id) == preset["In Review"]


def test_a_redelivered_refs_merge_records_its_release_hold_once(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """GitHub redelivering the same merge leaves one `release_held` entry on the issue."""
    place(repositories, issue, preset["In Review"])
    delivery = sqs_record(merged_event("ABC-1: a change", base="main", body="Refs ABC-1"))

    events.handle_record(repositories, delivery)
    events.handle_record(repositories, delivery)

    assert release_holds(repositories, issue) == [f"{REPOSITORY_FULL_NAME}#7"]


def test_a_promotion_carries_no_key_its_shipped_pull_request_only_mentioned_in_the_body(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A body mention links only its own pull request, so the release that ships it links nothing to the issue."""
    merge_into_staging(repositories, number=10, title="Tidy logging", body="Background in ABC-1.", branch="tidy")
    before = status_of(repositories, issue.issue_id)

    merge_promotion(repositories, pr_commits, ["Tidy logging (#10)"])

    assert repositories.github.list_links_for_pr(WORKSPACE, "PR_node_promotion_90") == []
    assert status_of(repositories, issue.issue_id) == before


def test_a_refs_release_leaves_open_an_issue_reopened_after_its_fix_shipped_with_nothing_waiting(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A `Fixes` whose merge waited on nothing never finishes an issue somebody closed by hand and reopened."""
    merge_into_staging(repositories, number=10, title="Fix the thing", body="Fixes ABC-1", branch="fix-thing")
    assert status_of(repositories, issue.issue_id) == preset["On Staging"]
    place(repositories, issue, preset["Done"])
    place(repositories, issue, preset["In Review"])

    pr_commits.messages = []
    merge_into_staging(repositories, number=11, title="More work", body="Refs ABC-1", branch="more-work")
    merge_promotion(repositories, pr_commits, ["More work (#11)"], branch="staging")

    assert status_of(repositories, issue.issue_id) != preset["Done"]


def test_a_duplicate_delivery_racing_the_first_records_its_release_hold_once(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A copy that read the link before the first copy marked it still leaves one `release_held` entry."""
    place(repositories, issue, preset["In Review"])
    delivery = sqs_record(merged_event("ABC-1: a change", base="main", body="Refs ABC-1"))
    events.handle_record(repositories, delivery)
    read = repositories.github.get_link

    def before_the_mark(workspace_id: str, link_id: str) -> Any:
        """The link as the racing copy read it, before the first copy set its mark."""
        link = read(workspace_id, link_id)
        return link.model_copy(update={"release_noted": False}) if link is not None else None

    monkeypatch.setattr(repositories.github, "get_link", before_the_mark)
    events.handle_record(repositories, delivery)

    assert release_holds(repositories, issue) == [f"{REPOSITORY_FULL_NAME}#7"]


def release_hold(repositories: Any, issue: Any) -> str | None:
    """The release the issue is flagged as held open after, or `None` when it is not flagged."""
    row = repositories.issues.get(WORKSPACE, issue.issue_id)
    assert row is not None
    assert (row.release_held_at is None) == (row.release_held_by is None)
    return row.release_held_by


def release_refs_work(repositories: Any, pr_commits: PullRequestCommits) -> None:
    """Merge one `Refs ABC-1` pull request into staging and release it to main."""
    merge_into_staging(repositories, number=10, title="First slice", body="Refs ABC-1", branch="slice-10")
    merge_promotion(repositories, pr_commits, ["First slice (#10)\n\nRefs ABC-1"])


def test_a_release_flags_the_issue_its_refs_pull_requests_leave_open(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """The issue names the release and its time, and neither its status nor `updated_at` moves."""
    merge_into_staging(repositories, number=10, title="First slice", body="Refs ABC-1", branch="slice-10")
    assert release_hold(repositories, issue) is None
    before = repositories.issues.get(WORKSPACE, issue.issue_id)

    merge_promotion(repositories, pr_commits, ["First slice (#10)\n\nRefs ABC-1"])

    after = repositories.issues.get(WORKSPACE, issue.issue_id)
    assert after.release_held_by == f"{REPOSITORY_FULL_NAME}#90"
    assert after.release_held_at is not None
    assert after.status_id == before.status_id == preset["On Staging"]
    assert after.updated_at == before.updated_at


def test_a_merge_straight_to_the_default_branch_flags_a_refs_issue_and_a_redelivery_changes_nothing(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A team that releases from the feature pull request gets the same flag, written once."""
    place(repositories, issue, preset["In Review"])
    delivery = sqs_record(merged_event("ABC-1: a change", base="main", body="Refs ABC-1"))

    events.handle_record(repositories, delivery)
    first = repositories.issues.get(WORKSPACE, issue.issue_id)
    events.handle_record(repositories, delivery)

    second = repositories.issues.get(WORKSPACE, issue.issue_id)
    assert first.release_held_by == f"{REPOSITORY_FULL_NAME}#7"
    assert second == first
    assert second.read_revision() == first.read_revision()


def test_a_release_does_not_flag_an_issue_with_unreleased_work(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """Another linked pull request still open keeps the issue unflagged."""
    merge_into_staging(repositories, number=10, title="First slice", body="Refs ABC-1", branch="slice-10")
    open_pull_request(repositories, number=11, title="Second slice", body="Refs ABC-1")

    merge_promotion(repositories, pr_commits, ["First slice (#10)\n\nRefs ABC-1"])

    assert release_hold(repositories, issue) is None


def test_a_release_does_not_flag_an_issue_it_closes(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """`Fixes` in the same release finishes the issue, so nothing is held."""
    merge_into_staging(repositories, number=10, title="First slice", body="Refs ABC-1", branch="slice-10")
    merge_into_staging(repositories, number=11, title="Last slice", body="Fixes ABC-1", branch="slice-11")

    merge_promotion(repositories, pr_commits, ["First slice (#10)\n\nRefs ABC-1", "Last slice (#11)\n\nFixes ABC-1"])

    assert status_of(repositories, issue.issue_id) == preset["Done"]
    assert release_hold(repositories, issue) is None


def test_a_release_does_not_flag_an_issue_only_mentioned(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A key named in passing carries no work, so its release says nothing about the issue."""
    place(repositories, issue, preset["On Staging"])
    merge_into_staging(repositories, number=10, title="Tidy logging", body="Background in ABC-1.", branch="tidy")

    merge_promotion(repositories, pr_commits, ["Tidy logging (#10)"])

    assert status_of(repositories, issue.issue_id) == preset["On Staging"]
    assert release_hold(repositories, issue) is None


def test_a_new_pull_request_clears_the_release_flag_even_when_the_status_stays(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """Unreleased work linked again means the issue is no longer waiting on a decision."""
    release_refs_work(repositories, pr_commits)
    place(repositories, issue, preset["In Review"])
    row = repositories.issues.get(WORKSPACE, issue.issue_id)
    repositories.issues.hold_release(row, f"{REPOSITORY_FULL_NAME}#91", row.updated_at)
    assert release_hold(repositories, issue) == f"{REPOSITORY_FULL_NAME}#91"

    open_pull_request(repositories, number=12, title="Next slice", body="Refs ABC-1")

    assert status_of(repositories, issue.issue_id) == preset["In Review"]
    assert release_hold(repositories, issue) is None


def test_a_pull_request_that_only_mentions_the_issue_keeps_the_release_flag(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A bare mention links no work, so the hold still stands."""
    release_refs_work(repositories, pr_commits)

    open_pull_request(repositories, number=12, title="Tidy logging", body="Background in ABC-1.")

    assert release_hold(repositories, issue) == f"{REPOSITORY_FULL_NAME}#90"


def test_new_work_merged_after_the_release_clears_the_flag_when_its_opening_was_missed(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A merge into staging that is the first word of its pull request still counts as unreleased work."""
    release_refs_work(repositories, pr_commits)
    row = repositories.issues.get(WORKSPACE, issue.issue_id)
    repositories.issues.clear_release_hold(row)
    repositories.issues.hold_release(row, f"{REPOSITORY_FULL_NAME}#90", utc_now() - timedelta(days=1))

    merge_into_staging(repositories, number=12, title="Next slice", body="Refs ABC-1", branch="slice-12")

    assert release_hold(repositories, issue) is None


def status_moves(repositories: Any, issue: Any) -> list[tuple[Any, Any]]:
    """Each status change recorded on the issue as its old and new status ids, oldest first."""
    rows = repositories.activity.list_for_issue(WORKSPACE, issue.issue_id).items
    return [(row["from_value"], row["to_value"]) for row in reversed(rows) if row.get("field") == "status_id"]


def test_a_release_moves_a_held_issue_to_the_status_its_team_chose(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    status_ids: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """The issue goes back from On Staging, the entry still names the release, and the flag is answered."""
    add_rule(repositories, "release_held", status_ids["unstarted"])

    release_refs_work(repositories, pr_commits)

    assert status_of(repositories, issue.issue_id) == status_ids["unstarted"]
    assert status_moves(repositories, issue)[-1] == (preset["On Staging"], status_ids["unstarted"])
    assert release_holds(repositories, issue) == [f"{REPOSITORY_FULL_NAME}#90"]
    assert release_hold(repositories, issue) is None
    link = repositories.github.get_link(WORKSPACE, f"PR_node_promotion_90#{issue.issue_id}")
    assert link.applied_status_id == status_ids["unstarted"]


def test_a_release_held_rule_alone_moves_the_issue_of_a_team_on_the_default_rules(
    repositories: Any,
    installed: str,
    issue: Any,
    status_ids: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """The optional rule sits beside the defaults, whose merge rule is what makes the merge a release."""
    add_rule(repositories, "release_held", status_ids["unstarted"])
    place(repositories, issue, status_ids["started"])

    events.handle_record(repositories, sqs_record(merged_event("ABC-1: a change", base="main", body="Refs ABC-1")))

    assert status_of(repositories, issue.issue_id) == status_ids["unstarted"]


def test_a_held_issue_moves_only_for_a_release_into_the_branch_its_rule_names(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    status_ids: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A rule for another branch leaves the issue flagged and where it was."""
    add_rule(repositories, "release_held", status_ids["unstarted"], "release/*")

    release_refs_work(repositories, pr_commits)

    assert status_of(repositories, issue.issue_id) == preset["On Staging"]
    assert release_hold(repositories, issue) == f"{REPOSITORY_FULL_NAME}#90"


def test_a_held_issue_waits_for_its_other_linked_pull_request_before_it_moves(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    status_ids: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """Work still open on another pull request means nothing was held, so nothing moves."""
    add_rule(repositories, "release_held", status_ids["unstarted"])
    merge_into_staging(repositories, number=10, title="First slice", body="Refs ABC-1", branch="slice-10")
    open_pull_request(repositories, number=11, title="Second slice", body="Refs ABC-1")

    merge_promotion(repositories, pr_commits, ["First slice (#10)\n\nRefs ABC-1"])

    assert status_of(repositories, issue.issue_id) == preset["On Staging"]


def test_a_release_that_closes_an_issue_ignores_the_release_held_rule(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    status_ids: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """`Fixes` in the same release takes the issue to Done."""
    add_rule(repositories, "release_held", status_ids["unstarted"])
    merge_into_staging(repositories, number=10, title="First slice", body="Refs ABC-1", branch="slice-10")
    merge_into_staging(repositories, number=11, title="Last slice", body="Fixes ABC-1", branch="slice-11")

    merge_promotion(repositories, pr_commits, ["First slice (#10)\n\nRefs ABC-1", "Last slice (#11)\n\nFixes ABC-1"])

    assert status_of(repositories, issue.issue_id) == preset["Done"]


def test_a_release_never_moves_an_issue_it_only_mentions_to_the_held_status(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    status_ids: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A key named in passing carries no work to hold."""
    add_rule(repositories, "release_held", status_ids["unstarted"])
    place(repositories, issue, preset["On Staging"])
    merge_into_staging(repositories, number=10, title="Tidy logging", body="Background in ABC-1.", branch="tidy")

    merge_promotion(repositories, pr_commits, ["Tidy logging (#10)"], body="Also see ABC-1.")

    assert status_of(repositories, issue.issue_id) == preset["On Staging"]


def test_a_redelivered_release_never_moves_a_held_issue_twice(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    status_ids: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A person who moves the issue back keeps it, even where the edit's stamp would let the event through."""
    add_rule(repositories, "release_held", status_ids["unstarted"])
    place(repositories, issue, preset["In Review"])
    delivery = sqs_record(merged_event("ABC-1: a change", base="main", body="Refs ABC-1"))
    events.handle_record(repositories, delivery)
    assert status_of(repositories, issue.issue_id) == status_ids["unstarted"]
    place(repositories, issue, preset["In Review"])

    events.handle_record(repositories, delivery)

    assert status_of(repositories, issue.issue_id) == preset["In Review"]
    assert release_holds(repositories, issue) == [f"{REPOSITORY_FULL_NAME}#7"]


def test_a_held_issue_reopened_after_an_earlier_fix_still_moves_back(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    status_ids: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """An earlier closing merge holds other triggers to forward moves, but not the one that sends work back."""
    add_rule(repositories, "release_held", status_ids["unstarted"])
    place(repositories, issue, preset["In Review"])
    deliver_to_main(repositories, number=10, title="Fix the thing", body="Fixes ABC-1", merged=True)
    place(repositories, issue, preset["In Review"])

    deliver_to_main(repositories, number=11, title="More work", body="Refs ABC-1", merged=True)

    assert status_of(repositories, issue.issue_id) == status_ids["unstarted"]


def test_a_release_held_rule_whose_status_became_cancelled_moves_nothing(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    status_ids: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A status recategorized after the rule was saved never finishes an issue the release left open."""
    add_rule(repositories, "release_held", status_ids["cancelled"])

    release_refs_work(repositories, pr_commits)

    assert status_of(repositories, issue.issue_id) == preset["On Staging"]
    assert release_hold(repositories, issue) == f"{REPOSITORY_FULL_NAME}#90"


@pytest.mark.parametrize(("conflicts", "moves"), [(1, True), (events.HELD_MOVE_ATTEMPTS, False)])
def test_a_held_move_that_loses_a_write_race_is_tried_again(
    repositories: Any,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    status_ids: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
    monkeypatch: pytest.MonkeyPatch,
    conflicts: int,
    moves: bool,
) -> None:
    """One conflicting write delays the move; an issue that stays contended keeps its status and its flag."""
    add_rule(repositories, "release_held", status_ids["unstarted"])
    place(repositories, issue, preset["In Review"])
    replace = repositories.issues.replace
    remaining = [conflicts]

    def contended(row: Any, **kwargs: Any) -> Any:
        """Refuse the first writes as a concurrent edit would."""
        if remaining[0]:
            remaining[0] -= 1
            raise IssueWriteConflict("The issue changed.")
        return replace(row, **kwargs)

    monkeypatch.setattr(repositories.issues, "replace", contended)
    events.handle_record(repositories, sqs_record(merged_event("ABC-1: a change", base="main", body="Refs ABC-1")))

    assert (status_of(repositories, issue.issue_id) == status_ids["unstarted"]) is moves
    assert (release_hold(repositories, issue) is None) is moves


def wait_in_triage(repositories: Any, issue: Any) -> None:
    """Put one issue in its team's triage inbox before the delivery under test was raised."""
    row = repositories.issues.get(WORKSPACE, issue.issue_id)
    assert row is not None
    waiting = {"in_triage": True, "updated_at": utc_now() - timedelta(hours=1)}
    repositories.issues.replace(row.model_copy(update=waiting))


def triage_outcomes(repositories: Any, issue: Any) -> list[Any]:
    """The outcome each `triage` activity entry on the issue records, oldest first."""
    rows = repositories.activity.list_for_issue(WORKSPACE, issue.issue_id).items
    return [row["to_value"] for row in reversed(rows) if row.get("field") == "triage"]


def test_an_opened_pull_request_accepts_a_triage_issue_into_the_rule_status(
    repositories: Any,
    installed: str,
    issue: Any,
    status_ids: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """The TF-276 shape: a pull request naming a waiting issue starts it and takes it out of triage."""
    wait_in_triage(repositories, issue)

    events.handle_record(repositories, sqs_record(pull_request_event(branch="tw/abc-1-work")))

    moved = repositories.issues.get(WORKSPACE, issue.issue_id)
    assert moved is not None
    assert moved.status_id == status_ids["started"]
    assert moved.in_triage is False
    assert triage_outcomes(repositories, issue) == ["accepted"]


def test_a_rule_naming_the_hidden_status_still_accepts_a_triage_issue(
    repositories: Any,
    installed: str,
    issue: Any,
    status_ids: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A waiting issue whose hidden status is the rule's target leaves triage without a status change."""
    add_rule(repositories, "pr_opened", status_ids["backlog"])
    wait_in_triage(repositories, issue)

    events.handle_record(repositories, sqs_record(pull_request_event()))

    moved = repositories.issues.get(WORKSPACE, issue.issue_id)
    assert moved is not None
    assert moved.status_id == status_ids["backlog"]
    assert moved.in_triage is False
    assert triage_outcomes(repositories, issue) == ["accepted"]


def test_a_triage_issue_with_no_matching_rule_stays_in_triage(
    repositories: Any,
    installed: str,
    issue: Any,
    status_ids: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A pull request that fires no rule leaves a waiting issue untouched, in triage."""
    add_rule(repositories, "pr_merged", status_ids["completed"])
    wait_in_triage(repositories, issue)
    before = repositories.issues.get(WORKSPACE, issue.issue_id)
    assert before is not None

    events.handle_record(repositories, sqs_record(pull_request_event()))

    after = repositories.issues.get(WORKSPACE, issue.issue_id)
    assert after is not None
    assert after.in_triage is True
    assert after.status_id == before.status_id
    assert after.updated_at == before.updated_at
    assert triage_outcomes(repositories, issue) == []


def test_a_triage_issue_its_team_would_refuse_takes_the_status_but_stays_in_triage(
    repositories: Any,
    installed: str,
    issue: Any,
    status_ids: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A team that requires a priority keeps an unprioritised waiting issue in triage, as its accept would."""
    repositories.team_config.put_triage_settings(
        default_triage_settings(WORKSPACE, TEAM).model_copy(update={"enabled": True, "require_priority": True})
    )
    wait_in_triage(repositories, issue)

    events.handle_record(repositories, sqs_record(pull_request_event()))

    moved = repositories.issues.get(WORKSPACE, issue.issue_id)
    assert moved is not None
    assert moved.status_id == status_ids["started"]
    assert moved.in_triage is True
    assert triage_outcomes(repositories, issue) == []


def test_a_merge_that_completes_a_triage_issue_takes_it_out_of_triage_without_its_required_fields(
    repositories: Any,
    installed: str,
    issue: Any,
    status_ids: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """STUP-1467: an issue started in triage for want of a priority leaves it once a merge finishes it."""
    repositories.team_config.put_triage_settings(
        default_triage_settings(WORKSPACE, TEAM).model_copy(update={"enabled": True, "require_priority": True})
    )
    wait_in_triage(repositories, issue)
    events.handle_record(repositories, sqs_record(pull_request_event(title="Fixes ABC-1")))
    started = repositories.issues.get(WORKSPACE, issue.issue_id)
    assert started is not None
    assert started.in_triage is True

    events.handle_record(
        repositories,
        sqs_record(pull_request_event(action="closed", merged=True, state="closed", title="Fixes ABC-1")),
    )

    moved = repositories.issues.get(WORKSPACE, issue.issue_id)
    assert moved is not None
    assert moved.status_id == status_ids["completed"]
    assert moved.in_triage is False
    rows = repositories.activity.list_for_issue(WORKSPACE, issue.issue_id).items
    [accepted] = [row for row in rows if row.get("field") == "triage"]
    assert accepted["to_value"] == "accepted"
    assert accepted["actor_kind"] == "github"


@pytest.mark.parametrize(("body", "expected"), [("", None), ("Fixes ABC-1", "On Staging")])
def test_a_merge_moves_a_key_its_title_only_mentions_only_when_a_closing_word_names_it(
    repositories: Any,
    workspace: str,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
    body: str,
    expected: str | None,
) -> None:
    """FLAG-112: `ABC-2: Allowlist a rule until ABC-1` moves ABC-2, and ABC-1 only with `Fixes`."""
    own = seed_issue(repositories, workspace, TEAM, "01JB0000000000000000000IS7", "ABC", 2)
    before = status_of(repositories, issue.issue_id)

    merge_into_staging(
        repositories, number=103, title="ABC-2: Allowlist a rule until ABC-1", body=body, branch="tw/allowlist-rule"
    )

    assert status_of(repositories, own.issue_id) == preset["On Staging"]
    assert status_of(repositories, issue.issue_id) == (preset[expected] if expected else before)
    assert len(links_of(repositories, issue)) == 1


def test_a_pull_request_leaves_another_teams_issue_its_title_only_mentions(
    repositories: Any,
    installed: str,
    issue: Any,
    hidden_issue: Any,
    status_ids: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """A key of another team later in the title links that issue and leaves its status alone."""
    before = status_of(repositories, hidden_issue.issue_id)

    events.handle_record(repositories, sqs_record(pull_request_event(title="ABC-1: Fix login after XYZ-1")))

    assert status_of(repositories, issue.issue_id) == status_ids["started"]
    assert status_of(repositories, hidden_issue.issue_id) == before
    assert len(links_of(repositories, hidden_issue)) == 1


def release_event(*, action: str, merged: bool, number: int, branch: str, base: str, title: str) -> dict[str, Any]:
    """A release or back-merge pull request delivery between long-lived branches."""
    return pull_request_event(
        action=action,
        merged=merged,
        state="closed" if merged else "open",
        title=title,
        branch=branch,
        base=base,
        number=number,
        node_id=f"PR_node_release_{number}",
    )


def test_a_release_and_its_back_merge_leave_the_tracking_ticket_its_title_names(
    repositories: Any,
    workspace: str,
    installed: str,
    issue: Any,
    preset: dict[str, str],
    pr_commits: PullRequestCommits,
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> None:
    """UPTM-51 and FLAG-44: a never-close ticket a release title opens with stays put through release and back-merge.

    The work the release carries still ships to Done.
    """
    work = seed_issue(repositories, workspace, TEAM, "01JB0000000000000000000IS7", "ABC", 2)
    before = status_of(repositories, issue.issue_id)
    merge_into_staging(repositories, number=10, title="ABC-2: Ship the export", body="", branch="tw/export")
    release = {
        "number": 88,
        "branch": "release/2026-12-17-e24b778",
        "base": "main",
        "title": "ABC-1: Release 2026-12-17",
    }

    events.handle_record(repositories, sqs_record(release_event(action="opened", merged=False, **release)))
    assert status_of(repositories, issue.issue_id) == before

    pr_commits.messages = ["ABC-2: Ship the export (#10)"]
    events.handle_record(repositories, sqs_record(release_event(action="closed", merged=True, **release)))
    assert status_of(repositories, issue.issue_id) == before
    assert status_of(repositories, work.issue_id) == preset["Done"]

    pr_commits.messages = [
        "Merge pull request #88 from acme/release/2026-12-17-e24b778\n\nABC-1: Release 2026-12-17",
        "ABC-2: Ship the export (#10)",
    ]
    events.handle_record(
        repositories,
        sqs_record(
            release_event(
                action="closed",
                merged=True,
                number=104,
                branch="main",
                base="staging",
                title="PLAT-862: Back-merge main into staging",
            )
        ),
    )
    assert status_of(repositories, issue.issue_id) == before
    assert status_of(repositories, work.issue_id) == preset["Done"]

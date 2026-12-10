"""Unlinking a mislinked pull request from an issue, and keeping it unlinked (STUP-911).

Driven through the REST route and the MCP tool against real tables, with the
events consumer delivering the pull request before and after, because what is
worth pinning is that the tombstone outlives every later delivery.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.common.db.dynamo.activity import as_activity, build_activity
from app.common.db.dynamo.planning import Cycle, cycle_key
from app.domains.integrations import pr_resync
from app.domains.integrations.consumers import events
from tests.domains.helpers import GUEST, MEMBER, OWNER, sign_in
from tests.domains.integrations.conftest import (
    INSTALLATION_ID,
    REPOSITORY_ID,
    TEAM,
    WORKSPACE,
    seed_issue,
    sqs_record,
)
from tests.domains.integrations.test_events_consumer import pull_request_event, status_ids
from tests.domains.integrations.test_mcp import tool
from tests.domains.integrations.test_mcp_tools import answer, mint_for, refusal
from tests.domains.integrations.test_pr_resync import github_pull, github_says

__all__ = ["github_pull", "status_ids"]

LINK_ID = "PR_node#01JB0000000000000000000IS1"

SECOND_ISSUE = "01JB0000000000000000000IS3"


def unlink(client: TestClient, issue_id: str, link_id: str = LINK_ID, *, revert_status: bool = False) -> Any:
    """Post one unlink through the REST route.

    Args:
        client: The signed in client.
        issue_id: The issue the pull request is linked to.
        link_id: The link to remove.
        revert_status: Whether to put back the status the link moved the issue from.

    Returns:
        The response.
    """
    return client.post(
        f"/api/workspaces/{WORKSPACE}/issues/{issue_id}/github-links/unlink",
        json={"link_id": link_id, "revert_status": revert_status},
    )


def linked_ids(repositories: Any, issue_id: str) -> list[str]:
    """The link ids an issue lists, which is what `pull_requests` reads.

    Args:
        repositories: The repositories.
        issue_id: The issue.

    Returns:
        The link ids.
    """
    return [row["link_id"] for row in repositories.github.list_links_for_issue(WORKSPACE, issue_id).items]


def status_of(repositories: Any, issue_id: str) -> str:
    """The issue's stored status.

    Args:
        repositories: The repositories.
        issue_id: The issue.

    Returns:
        Its status id.
    """
    row = repositories.issues.get(WORKSPACE, issue_id)
    assert row is not None
    return row.status_id


def history(repositories: Any, issue_id: str, field: str) -> list[Any]:
    """The issue's activity rows for one field, newest first.

    Args:
        repositories: The repositories.
        issue_id: The issue.
        field: The field to keep.

    Returns:
        The matching rows.
    """
    page = repositories.activity.list_for_issue(WORKSPACE, issue_id, limit=100)
    return [row for row in (as_activity(item) for item in page.items) if row.field == field]


@pytest.fixture
def opened(
    repositories: Any,
    installed: str,
    issue: Any,
    status_ids: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
) -> Any:
    """ABC-1 linked by an opened pull request that moved it to started.

    Returns:
        The issue as it was before the pull request moved it.
    """
    events.handle_record(repositories, sqs_record(pull_request_event(updated_at="2026-10-01T10:00:00Z")))
    assert status_of(repositories, issue.issue_id) == status_ids["started"]
    assert linked_ids(repositories, issue.issue_id) == [LINK_ID]
    return issue


def test_unlinking_removes_the_pull_request_and_records_it(
    client: TestClient, repositories: Any, opened: Any, status_ids: dict[str, str]
) -> None:
    """The link is gone from the issue and the history keeps what it was and what it moved."""
    sign_in(client, MEMBER)

    response = unlink(client, opened.issue_id)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["link"]["link_id"] == LINK_ID
    assert body["link"]["issue_key"] == "ABC-1"
    assert body["revert"] == "not_requested"
    assert body["status_id"] == status_ids["started"]
    assert linked_ids(repositories, opened.issue_id) == []
    [recorded] = history(repositories, opened.issue_id, "github_pull_request")
    assert recorded.actor_id == MEMBER
    assert recorded.to_value is None
    assert recorded.from_value["number"] == 7
    assert recorded.from_value["applied_status_id"] == status_ids["started"]


def test_a_later_edit_does_not_relink_the_issue(
    client: TestClient, repositories: Any, opened: Any, status_ids: dict[str, str]
) -> None:
    """The tombstone keeps a newer delivery of the same pull request from linking it again."""
    sign_in(client, MEMBER)
    assert unlink(client, opened.issue_id, revert_status=True).status_code == 200

    events.handle_record(
        repositories,
        sqs_record(pull_request_event(action="edited", updated_at="2026-10-01T11:00:00Z")),
    )

    assert linked_ids(repositories, opened.issue_id) == []
    assert status_of(repositories, opened.issue_id) == opened.status_id


def test_a_later_merge_neither_relinks_nor_moves_the_issue(
    client: TestClient, repositories: Any, opened: Any, status_ids: dict[str, str]
) -> None:
    """A closing merge of the mislinked pull request leaves the unlinked issue where it is."""
    sign_in(client, MEMBER)
    assert unlink(client, opened.issue_id).status_code == 200

    events.handle_record(
        repositories,
        sqs_record(
            pull_request_event(
                action="closed",
                merged=True,
                state="closed",
                title="Fixes ABC-1",
                updated_at="2026-10-01T12:00:00Z",
            )
        ),
    )

    assert linked_ids(repositories, opened.issue_id) == []
    assert status_of(repositories, opened.issue_id) == status_ids["started"]


def test_a_resync_of_the_pull_request_does_not_relink_the_unlinked_issue(
    client: TestClient,
    repositories: Any,
    installed: str,
    issue: Any,
    status_ids: dict[str, str],
    enqueued: list[tuple[str, Any]],
    github_env: None,
    github_pull: dict[str, Any],
) -> None:
    """A read back that folds a missed merge links the issue still named, never the unlinked one."""
    other = seed_issue(repositories, WORKSPACE, TEAM, SECOND_ISSUE, "ABC", 2)
    events.handle_record(
        repositories,
        sqs_record(pull_request_event(title="Fixes ABC-1 and ABC-2", updated_at="2026-10-01T10:00:00Z")),
    )
    sign_in(client, MEMBER)
    assert unlink(client, issue.issue_id).status_code == 200
    merged = github_says()
    merged["title"] = "Fixes ABC-1 and ABC-2"
    github_pull["answer"] = merged

    folded = pr_resync.handle_resync(
        repositories,
        WORKSPACE,
        {
            "installation": {"id": int(INSTALLATION_ID)},
            "repository": {"id": int(REPOSITORY_ID)},
            "number": 7,
            "node_id": "PR_node",
        },
    )

    assert folded is True
    assert linked_ids(repositories, issue.issue_id) == []
    assert status_of(repositories, issue.issue_id) == status_ids["started"]
    assert linked_ids(repositories, other.issue_id) == [f"PR_node#{SECOND_ISSUE}"]
    assert status_of(repositories, other.issue_id) == status_ids["completed"]


def test_revert_status_restores_the_status_the_link_moved_the_issue_from(
    client: TestClient, repositories: Any, opened: Any, status_ids: dict[str, str]
) -> None:
    """The prior status comes back, recorded as the caller's change."""
    sign_in(client, MEMBER)

    response = unlink(client, opened.issue_id, revert_status=True)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["revert"] == "reverted"
    assert body["restored_status_id"] == opened.status_id
    assert body["status_id"] == opened.status_id
    assert status_of(repositories, opened.issue_id) == opened.status_id
    reverted = history(repositories, opened.issue_id, "status_id")[0]
    assert reverted.actor_id == MEMBER
    assert reverted.from_value == status_ids["started"]
    assert reverted.to_value == opened.status_id


def test_revert_reads_the_prior_status_from_the_history_for_an_older_link(
    client: TestClient, repositories: Any, opened: Any
) -> None:
    """A link that moved the issue before the prior status was stored still reverts from its activity row."""
    repositories.github.update_link(WORKSPACE, LINK_ID, prior_status_id=None)
    sign_in(client, MEMBER)

    response = unlink(client, opened.issue_id, revert_status=True)

    assert response.json()["revert"] == "reverted"
    assert status_of(repositories, opened.issue_id) == opened.status_id


def test_revert_takes_the_issue_out_of_the_cycle_the_move_added_it_to(
    client: TestClient, repositories: Any, opened: Any
) -> None:
    """An automatic cycle add that followed the link's move is undone with it."""
    cycle = Cycle(
        workspace_id=WORKSPACE,
        planning_key="",
        team_id=TEAM,
        name="Now",
        start_date="2026-01-01",
        end_date="2099-12-31",
        created_by=OWNER,
    )
    cycle.planning_key = cycle_key(TEAM, cycle.cycle_id)
    repositories.planning.create_cycle(cycle)
    assert repositories.issues.add_to_cycle(WORKSPACE, opened.issue_id, cycle.cycle_id) is not None
    repositories.activity.record(
        build_activity(
            WORKSPACE,
            TEAM,
            opened.issue_id,
            "system",
            "field_changed",
            actor_kind="system",
            field="cycle_id",
            from_value=None,
            to_value=cycle.cycle_id,
        )
    )
    sign_in(client, MEMBER)

    response = unlink(client, opened.issue_id, revert_status=True)

    assert response.json()["removed_cycle_id"] == cycle.cycle_id
    row = repositories.issues.get(WORKSPACE, opened.issue_id)
    assert row is not None
    assert row.cycle_id is None


def test_revert_keeps_a_status_someone_set_after_the_link(
    client: TestClient, repositories: Any, opened: Any, status_ids: dict[str, str]
) -> None:
    """A person's later move wins over the revert, and the answer says so."""
    row = repositories.issues.get(WORKSPACE, opened.issue_id)
    assert row is not None
    repositories.issues.replace(row.model_copy(update={"status_id": status_ids["unstarted"]}))
    sign_in(client, MEMBER)

    response = unlink(client, opened.issue_id, revert_status=True)

    assert response.json()["revert"] == "status_changed_since"
    assert status_of(repositories, opened.issue_id) == status_ids["unstarted"]


def test_a_link_of_another_issue_is_a_404(client: TestClient, repositories: Any, opened: Any) -> None:
    """Naming the right link under the wrong issue removes nothing."""
    other = seed_issue(repositories, WORKSPACE, TEAM, SECOND_ISSUE, "ABC", 2)
    sign_in(client, MEMBER)

    response = unlink(client, other.issue_id)

    assert response.status_code == 404
    assert linked_ids(repositories, opened.issue_id) == [LINK_ID]


def test_a_guest_outside_the_team_cannot_unlink(
    client: TestClient, repositories: Any, opened: Any, hidden_issue: Any
) -> None:
    """An issue the caller cannot see answers 404."""
    sign_in(client, GUEST)

    response = unlink(client, hidden_issue.issue_id, f"PR_node#{hidden_issue.issue_id}")

    assert response.status_code == 404


def test_the_mcp_tool_unlinks_and_reverts(client: TestClient, repositories: Any, opened: Any) -> None:
    """The tool runs the route's path: the link goes and the prior status comes back."""
    secret = mint_for(repositories, MEMBER, ("issues:read", "issues:write"))

    result = answer(
        tool(client, secret, "unlink_pull_request", {"issue_id": "ABC-1", "link_id": LINK_ID, "revert_status": True})
    )

    assert result["revert"] == "reverted"
    assert result["link"]["link_id"] == LINK_ID
    assert linked_ids(repositories, opened.issue_id) == []
    assert status_of(repositories, opened.issue_id) == opened.status_id


def test_the_mcp_tool_refuses_an_unknown_link(client: TestClient, repositories: Any, opened: Any) -> None:
    """A link the issue does not have is refused and nothing changes."""
    secret = mint_for(repositories, MEMBER, ("issues:read", "issues:write"))

    refusal(tool(client, secret, "unlink_pull_request", {"issue_id": "ABC-1", "link_id": "PR_other#nope"}))

    assert linked_ids(repositories, opened.issue_id) == [LINK_ID]

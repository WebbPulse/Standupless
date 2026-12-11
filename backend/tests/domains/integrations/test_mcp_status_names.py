"""Status references every MCP tool that takes an issue status resolves leniently.

A status name matches in any case and under the US or UK spelling, so `Canceled`
lands on a team's Cancelled. A category name such as `completed` stands for the
team's one visible status in it. A reference that names two statuses is still
refused, and an exact name always wins over a respelling or a category.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.common.db.dynamo.team_config import Status, new_config_id, status_key
from tests.domains.helpers import MEMBER, OWNER, add_team_member
from tests.domains.integrations.conftest import TEAM, WORKSPACE
from tests.domains.integrations.test_mcp import tool
from tests.domains.integrations.test_mcp_tools import answer, mint_for, refusal

SCOPES = ("issues:read", "issues:write", "teams:read", "teams:write")


def _add_status(repositories: Any, name: str, category: str) -> Status:
    """Store one more status on `TEAM`, after the seeded ones."""
    status_id = new_config_id()
    return repositories.team_config.create_status(
        Status(
            workspace_id=WORKSPACE,
            config_key=status_key(TEAM, status_id),
            team_id=TEAM,
            status_id=status_id,
            name=name,
            category=category,
            position=10,
        )
    )


def _file(client: TestClient, secret: str, title: str, **fields: Any) -> dict[str, Any]:
    """File one issue on `TEAM` through the create tool."""
    return answer(tool(client, secret, "create_issue", {"team_id": "ABC", "title": title, **fields}))


@pytest.mark.parametrize("spelling", ["Canceled", "canceled", "CANCELLED"])
def test_update_issue_takes_canceled_for_cancelled(
    client: TestClient, repositories: Any, workspace: str, spelling: str
) -> None:
    """The US spelling, in any case, moves the issue to the team's Cancelled."""
    secret = mint_for(repositories, MEMBER, SCOPES)
    filed = _file(client, secret, "Drop it", status_id="Backlog")

    updated = answer(tool(client, secret, "update_issue", {"issue_id": filed["issue_id"], "status_id": spelling}))

    assert updated["status"] == "Cancelled"


def test_create_and_bulk_update_take_canceled(client: TestClient, repositories: Any, workspace: str) -> None:
    """Creating in, and bulk moving to, `Canceled` both land on Cancelled."""
    secret = mint_for(repositories, MEMBER, SCOPES)
    created = _file(client, secret, "Born closed", status_id="Canceled")
    first = _file(client, secret, "One", status_id="Backlog")
    second = _file(client, secret, "Two", status_id="Backlog")

    answer(
        tool(
            client,
            secret,
            "bulk_update_issues",
            {"issue_ids": [first["issue_key"], second["issue_key"]], "status_id": "Canceled"},
        )
    )

    cancelled = next(row for row in repositories.team_config.list_statuses(WORKSPACE, TEAM) if row.name == "Cancelled")
    assert created["status"] == "Cancelled"
    for row in (first, second):
        assert repositories.issues.get(WORKSPACE, row["issue_id"]).status_id == cancelled.status_id


def test_triage_issue_accept_takes_canceled(client: TestClient, repositories: Any, workspace: str) -> None:
    """Accepting a triaged issue into `Canceled` lands it on Cancelled."""
    repositories.workspaces.set_billing(WORKSPACE, plan="standard")
    add_team_member(repositories, WORKSPACE, TEAM, OWNER, "admin")
    owner = mint_for(repositories, OWNER, SCOPES)
    answer(tool(client, owner, "update_team_triage_settings", {"team_id": "ABC", "enabled": True}))
    filed = _file(client, owner, "Waiting", status_id="triage")

    accepted = answer(
        tool(
            client, owner, "triage_issue", {"issue_id": filed["issue_key"], "action": "accept", "status_id": "Canceled"}
        )
    )

    assert accepted["in_triage"] is False
    assert accepted["status"] == "Cancelled"


def test_a_category_name_stands_for_its_only_status(client: TestClient, repositories: Any, workspace: str) -> None:
    """`completed` lands on Done, the team's one completed status."""
    secret = mint_for(repositories, MEMBER, SCOPES)
    filed = _file(client, secret, "Ship it", status_id="Backlog")

    updated = answer(tool(client, secret, "update_issue", {"issue_id": filed["issue_id"], "status_id": "completed"}))

    assert updated["status"] == "Done"


def test_a_category_two_statuses_share_is_refused(client: TestClient, repositories: Any, workspace: str) -> None:
    """With Done and Shipped both completed, `completed` names neither and the statuses are listed."""
    _add_status(repositories, "Shipped", "completed")
    secret = mint_for(repositories, MEMBER, SCOPES)
    filed = _file(client, secret, "Ship it", status_id="Backlog")

    text = refusal(tool(client, secret, "update_issue", {"issue_id": filed["issue_id"], "status_id": "completed"}))

    assert "No such status: completed" in text
    assert "Shipped" in text
    assert repositories.issues.get(WORKSPACE, filed["issue_id"]).status_id != "completed"


def test_an_exact_canceled_status_wins_over_the_respelling(
    client: TestClient, repositories: Any, workspace: str
) -> None:
    """A team with a status actually named Canceled gets that one, not its Cancelled."""
    exact = _add_status(repositories, "Canceled", "cancelled")
    secret = mint_for(repositories, MEMBER, SCOPES)
    filed = _file(client, secret, "Drop it", status_id="Backlog")

    updated = answer(tool(client, secret, "update_issue", {"issue_id": filed["issue_id"], "status_id": "Canceled"}))
    respelled = answer(tool(client, secret, "update_issue", {"issue_id": filed["issue_id"], "status_id": "Cancelled"}))

    assert updated["status_id"] == exact.status_id
    assert respelled["status"] == "Cancelled"


def test_a_status_name_wins_over_a_category(client: TestClient, repositories: Any, workspace: str) -> None:
    """A status named Started is the one `started` means, not the started category's In Progress."""
    named = _add_status(repositories, "Started", "unstarted")
    secret = mint_for(repositories, MEMBER, SCOPES)
    filed = _file(client, secret, "Go", status_id="Backlog")

    updated = answer(tool(client, secret, "update_issue", {"issue_id": filed["issue_id"], "status_id": "started"}))

    assert updated["status_id"] == named.status_id


def test_list_issues_resolves_statuses_the_same_way(client: TestClient, repositories: Any, workspace: str) -> None:
    """A read filter takes `Canceled` and `completed` as a write does."""
    secret = mint_for(repositories, MEMBER, SCOPES)
    dropped = _file(client, secret, "Dropped", status_id="Cancelled")
    shipped = _file(client, secret, "Shipped", status_id="Done")
    _file(client, secret, "Open", status_id="Backlog")

    by_spelling = answer(tool(client, secret, "list_issues", {"team_id": TEAM, "status_id": "Canceled"}))
    by_category = answer(tool(client, secret, "list_issues", {"team_id": TEAM, "status_id": "completed"}))

    assert [row["issue_id"] for row in by_spelling["issues"]] == [dropped["issue_id"]]
    assert [row["issue_id"] for row in by_category["issues"]] == [shipped["issue_id"]]

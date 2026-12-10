"""The MCP issue tools' delegate: set and cleared by `update_issue`, filtered and shown by `list_issues`."""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from tests.domains.helpers import MEMBER
from tests.domains.integrations.conftest import TEAM, WORKSPACE, seed_issue
from tests.domains.integrations.test_mcp import tool
from tests.domains.integrations.test_mcp_tools import answer, mint_for

WRITE = ("issues:read", "issues:write")


def test_update_issue_delegates_and_list_issues_filters_on_it(
    client: TestClient, repositories: Any, workspace: str
) -> None:
    """`me` delegates to the caller, the listing carries `delegate_id`, and a null takes it back."""
    secret = mint_for(repositories, MEMBER, WRITE)
    delegated = seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS1", "ABC", 1)
    plain = seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS2", "ABC", 2)

    updated = answer(tool(client, secret, "update_issue", {"issue_id": delegated.issue_id, "delegate_id": "me"}))
    mine = answer(tool(client, secret, "list_issues", {"team_id": TEAM, "delegate_id": "me"}))
    others = answer(tool(client, secret, "list_issues", {"team_id": TEAM, "delegate_id": "none"}))
    cleared = answer(tool(client, secret, "update_issue", {"issue_id": delegated.issue_id, "delegate_id": None}))

    assert updated["delegate_id"] == MEMBER
    assert [(row["issue_id"], row["delegate_id"]) for row in mine["issues"]] == [(delegated.issue_id, MEMBER)]
    assert [row["issue_id"] for row in others["issues"]] == [plain.issue_id]
    assert cleared["delegate_id"] is None

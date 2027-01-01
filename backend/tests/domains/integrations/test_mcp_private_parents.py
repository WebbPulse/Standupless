"""The MCP issue lists name a sub-issue's parent only to a credential that may read the parent."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from tests.domains.helpers import MEMBER, OWNER, make_private
from tests.domains.integrations.conftest import TEAM, WORKSPACE, seed_issue
from tests.domains.integrations.test_mcp import tool
from tests.domains.integrations.test_mcp_tools import answer, mint_for

PARENT_ID = "01JB0000000000000000000PA1"

CHILD_ID = "01JB0000000000000000000CH1"


@pytest.mark.parametrize(
    ("name", "arguments"), [("list_issues", {"team_id": "ABC"}), ("search_issues", {"query": "ABC-2"})]
)
def test_only_a_reader_of_a_private_parent_gets_its_title(
    client: TestClient, repositories: Any, workspace: str, name: str, arguments: dict[str, Any]
) -> None:
    """The child keeps `parent_id` for everyone, and its parent's key and title for a reader alone."""
    seed_issue(repositories, WORKSPACE, TEAM, PARENT_ID, "ABC", 1)
    seed_issue(repositories, WORKSPACE, TEAM, CHILD_ID, "ABC", 2)
    parent = repositories.issues.get(WORKSPACE, PARENT_ID)
    child = repositories.issues.get(WORKSPACE, CHILD_ID)
    repositories.issues.replace(parent.model_copy(update={"created_by": MEMBER, "title": "Payroll question"}))
    repositories.issues.replace(child.model_copy(update={"parent_id": PARENT_ID}))
    make_private(repositories, WORKSPACE, PARENT_ID)

    named: dict[str, tuple[str, str | None, str | None]] = {}
    for user in (OWNER, MEMBER):
        listed = answer(tool(client, mint_for(repositories, user, ("issues:read",)), name, arguments))
        (row,) = [row for row in listed["issues"] if row["issue_id"] == CHILD_ID]
        named[user] = (row["parent_id"], row["parent_key"], row["parent_title"])

    assert named[OWNER] == (PARENT_ID, None, None)
    assert named[MEMBER] == (PARENT_ID, "ABC-1", "Payroll question")

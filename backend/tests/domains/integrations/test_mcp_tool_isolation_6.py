"""Workspace isolation for slice 6 of the sorted MCP tools."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.common.db.dynamo.api_keys import API_KEY_SCOPES
from app.common.db.dynamo.issues import Issue
from tests.domains.helpers import OWNER
from tests.domains.integrations.conftest import OTHER_WORKSPACE
from tests.domains.integrations.mcp_isolation import ANSWERS_AT_HOME
from tests.domains.integrations.mcp_tool_helpers import (
    FOREIGN_ISSUE,
    FOREIGN_TEAM,
    ISOLATION_PARTS,
    SECRET_WORD,
    foreign_arguments,
    mint_for,
    tool_names_part,
)
from tests.domains.integrations.test_mcp import tool


@pytest.mark.parametrize("name", tool_names_part(5, ISOLATION_PARTS))
def test_every_tool_stays_inside_its_keys_workspace(
    client: TestClient, repositories: Any, issue: Issue, foreign: dict[str, str], name: str
) -> None:
    """A key bound to one workspace never reads or writes another's rows.

    The owner belongs to both workspaces, so only the key's tenant binding stands
    between the call and the other workspace's rows. Naming those rows answers the
    same not-found an absent id does, and nothing from them appears in the answer.
    """
    secret = mint_for(repositories, OWNER, API_KEY_SCOPES)

    body = tool(client, secret, name, foreign_arguments(name, foreign, issue.issue_id)).json()
    text = body["result"]["content"][0]["text"]

    assert SECRET_WORD not in text
    assert FOREIGN_ISSUE not in text
    if name != "list_teams" and name not in ANSWERS_AT_HOME:
        assert body["result"]["isError"] is True, text

    stored = repositories.issues.get(OTHER_WORKSPACE, FOREIGN_ISSUE)
    assert stored.title == f"{SECRET_WORD} issue"
    assert stored.assignee_id is None
    assert repositories.team_config.list_labels(OTHER_WORKSPACE, FOREIGN_TEAM)[0].name == f"{SECRET_WORD} label"
    projects = repositories.planning.list_projects(OTHER_WORKSPACE)
    assert [row.name for row in projects] == [f"{SECRET_WORD} project"]

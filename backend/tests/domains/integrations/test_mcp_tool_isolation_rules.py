"""Listings with no team named, and the rule that every tool has an isolation case."""

from __future__ import annotations

import json
from collections import defaultdict
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.common.db.dynamo.api_keys import API_KEY_SCOPES
from app.common.db.dynamo.issues import Issue
from app.domains.integrations.mcp.tools import TOOLS
from tests.domains.helpers import OUTSIDER, OWNER
from tests.domains.integrations.mcp_tool_helpers import FOREIGN_TEAM, SECRET_WORD, answer, foreign_arguments, mint_for
from tests.domains.integrations.test_mcp import tool


@pytest.mark.parametrize(
    "name",
    [
        "list_issues",
        "list_my_issues",
        "get_insights",
        "search_issues",
        "list_labels",
        "list_users",
        "list_views",
        "list_projects",
    ],
)
def test_an_unnarrowed_listing_leaks_nothing_from_another_workspace(
    client: TestClient, repositories: Any, issue: Issue, foreign: dict[str, str], name: str
) -> None:
    """A listing with no team named still reads only the key's own workspace."""
    secret = mint_for(repositories, OWNER, API_KEY_SCOPES)

    found = answer(tool(client, secret, name, {"query": SECRET_WORD} if name == "search_issues" else {}))
    text = json.dumps(found)

    assert SECRET_WORD not in text
    assert FOREIGN_TEAM not in text
    assert OUTSIDER not in text


def test_every_tool_has_an_isolation_case() -> None:
    """A new tool must name its foreign arguments, so its isolation is tested too."""
    blank: dict[str, str] = defaultdict(str)
    for row in TOOLS:
        assert isinstance(foreign_arguments(row.name, blank, ""), dict)

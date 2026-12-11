"""Team filters on the issue tools take a team key as well as an id, and refuse a value naming no team.

Held through the MCP transport, because a key that silently matched nothing
looked exactly like an empty search, and agents read that as "no duplicate".
"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from tests.domains.helpers import GUEST, MEMBER
from tests.domains.integrations.conftest import OTHER_TEAM, TEAM, WORKSPACE, seed_issue
from tests.domains.integrations.test_mcp import mint, tool
from tests.domains.integrations.test_mcp_tools import answer, refusal

ABC_ISSUE = "01JB0000000000000000000IS1"

XYZ_ISSUE = "01JB0000000000000000000IS2"


def _seed_both(repositories: Any) -> None:
    """One issue in each team, `ABC-1` in `TEAM` and `XYZ-1` in `OTHER_TEAM`."""
    seed_issue(repositories, WORKSPACE, TEAM, ABC_ISSUE, "ABC", 1)
    seed_issue(repositories, WORKSPACE, OTHER_TEAM, XYZ_ISSUE, "XYZ", 1)


def _ids(page: Any) -> "set[str]":
    """The issue ids one list or search page answered."""
    return {row["issue_id"] for row in page["issues"]}


def test_a_team_key_in_team_id_in_finds_what_the_team_id_finds(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    """`XYZ`, `xyz` and the team's id all narrow a search to the same team."""
    _seed_both(repositories)
    secret = mint(repositories, MEMBER, ("issues:read",))

    by_id = answer(tool(client, secret, "search_issues", {"query": "issue", "team_id_in": [OTHER_TEAM]}))
    by_key = answer(tool(client, secret, "search_issues", {"query": "issue", "team_id_in": ["XYZ"]}))
    by_lower = answer(tool(client, secret, "search_issues", {"query": "issue", "team_id_in": "xyz"}))

    assert _ids(by_id) == {XYZ_ISSUE}
    assert _ids(by_key) == {XYZ_ISSUE}
    assert _ids(by_lower) == {XYZ_ISSUE}


def test_a_team_key_in_team_id_not_leaves_that_team_out(client: TestClient, workspace: str, repositories: Any) -> None:
    """`team_id_not` resolves a key the same way, on the list tool too."""
    _seed_both(repositories)
    secret = mint(repositories, MEMBER, ("issues:read",))

    listed = answer(tool(client, secret, "list_issues", {"team_id_not": ["XYZ"]}))

    assert _ids(listed) == {ABC_ISSUE}


def test_a_team_key_inside_a_group_resolves(client: TestClient, workspace: str, repositories: Any) -> None:
    """A condition group's team key narrows as the top level one does."""
    _seed_both(repositories)
    secret = mint(repositories, MEMBER, ("issues:read",))

    found = answer(
        tool(client, secret, "search_issues", {"query": "issue", "groups": [{"match": "any", "team_id_in": "XYZ"}]})
    )

    assert _ids(found) == {XYZ_ISSUE}


def test_my_teams_still_names_the_callers_teams(client: TestClient, workspace: str, repositories: Any) -> None:
    """The guest belongs to `TEAM` alone, so `my_teams` finds that team's issue."""
    _seed_both(repositories)
    secret = mint(repositories, GUEST, ("issues:read",))

    found = answer(tool(client, secret, "search_issues", {"query": "issue", "team_id_in": "my_teams"}))

    assert _ids(found) == {ABC_ISSUE}


def test_a_value_naming_no_team_is_refused_by_name(client: TestClient, workspace: str, repositories: Any) -> None:
    """An unknown key is an error naming it, not an empty page."""
    _seed_both(repositories)
    secret = mint(repositories, MEMBER, ("issues:read",))

    searched = refusal(tool(client, secret, "search_issues", {"query": "issue", "team_id_in": ["ABC", "NOPE"]}))
    listed = refusal(tool(client, secret, "list_issues", {"team_id_not": "01JB000000000000000000NONE"}))

    assert "No team NOPE in this workspace" in searched
    assert "No team 01JB000000000000000000NONE in this workspace" in listed


def test_a_guest_naming_a_team_key_outside_their_reach_is_refused_as_unknown(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    """The key of a team the guest cannot see answers what a key naming nothing answers."""
    _seed_both(repositories)
    secret = mint(repositories, GUEST, ("issues:read",))

    hidden = refusal(tool(client, secret, "search_issues", {"query": "issue", "team_id_in": "XYZ"}))
    missing = refusal(tool(client, secret, "search_issues", {"query": "issue", "team_id_in": "QQQ"}))

    assert hidden.replace("XYZ", "QQQ") == missing


def test_a_saved_view_stores_the_team_id_a_key_names(client: TestClient, workspace: str, repositories: Any) -> None:
    """A view saved with a team key keeps the id, so a later key rename leaves it on its team."""
    secret = mint(repositories, MEMBER, ("views:read", "views:write"))

    created = answer(
        tool(
            client,
            secret,
            "create_view",
            {
                "name": "Other team",
                "filter": {"team_id_in": ["XYZ"], "groups": [{"match": "any", "team_id_not": "abc"}]},
            },
        )
    )

    assert created["filter"]["team_id_in"] == [OTHER_TEAM]
    assert created["filter"]["groups"] == [{"match": "any", "team_id_not": [TEAM]}]

"""The `search_issues` walk over narrow rows, held to what a walk over whole issues answers."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any

import pytest
from botocore.client import BaseClient
from fastapi.testclient import TestClient
from webbpulse.dynamodb import new_ulid

from app.common import issue_writes
from app.common.db.dynamo.issues import Issue, IssueRepository
from app.common.db.dynamo.search_index import BODY_BYTES
from app.common.issue_outlines import OUTLINE_ATTRIBUTES, SORT_ATTRIBUTES, SPARE_ATTRIBUTES
from app.domains.integrations.mcp import issue_tools
from tests.domains.helpers import MEMBER, OWNER
from tests.domains.integrations.conftest import OTHER_TEAM, TEAM
from tests.domains.integrations.test_mcp import mint, tool
from tests.domains.integrations.test_mcp_key_teams import mint_restricted


def _put(repositories: Any, workspace: str, number: int, title: str, team_id: str = TEAM, **values: Any) -> str:
    """Put one issue straight into a team and answer its id."""
    statuses = repositories.team_config.list_statuses(workspace, team_id)
    prefix = "ABC" if team_id == TEAM else "XYZ"
    issue = Issue(
        workspace_id=workspace,
        issue_id=new_ulid(),
        team_id=team_id,
        key=f"{prefix}-{number}",
        number=number,
        title=title,
        created_by=OWNER,
        **{"status_id": statuses[0].status_id, **values},
    )
    repositories.issues.create(issue)
    return issue.issue_id


def _page(client: TestClient, secret: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
    """One page of the tool's answer."""
    body = tool(client, secret, "search_issues", dict(arguments)).json()
    assert body["result"]["isError"] is False, body
    page: dict[str, Any] = json.loads(body["result"]["content"][0]["text"])
    return page


def _pages(client: TestClient, secret: str, arguments: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Every page of one search, two issues to a page, cursors included."""
    pages = [_page(client, secret, {**arguments, "limit": 2})]
    while pages[-1]["next_cursor"]:
        pages.append(_page(client, secret, {**arguments, "limit": 2, "cursor": pages[-1]["next_cursor"]}))
        assert len(pages) < 50
    return pages


def _seed(repositories: Any, workspace: str) -> None:
    """Issues over two teams that match `zebra` in different places and differ in what sorts and filters read."""
    long_body = "filler " * BODY_BYTES + "a zebra far down"
    _put(repositories, workspace, 1, "Zebra audit", priority="high", due_date="2027-02-01")
    _put(repositories, workspace, 2, "Chore", body=long_body, assignee_id=MEMBER, estimate="3")
    _put(repositories, workspace, 3, "Chore", body="crossing subzebras", priority="low", start_date="2027-01-09")
    _put(
        repositories,
        workspace,
        4,
        "Audit the zebra",
        sort_order="a1",
        requester={"source": "email", "name": "Customer"},
    )
    _put(repositories, workspace, 5, "Nothing here", body="at all")
    _put(repositories, workspace, 6, "Private zebra", private=True)
    _put(repositories, workspace, 1, "ZEBRA elsewhere", OTHER_TEAM, due_date="2027-01-20", priority="urgent")
    _put(repositories, workspace, 2, "Chore", OTHER_TEAM, body="Zebra API and audit", relation_count=2)


SEARCHES: list[dict[str, Any]] = [
    {"query": "zebra"},
    {"query": "audit zebra"},
    {"query": "API"},
    {"query": "abc-3"},
    {"query": "zebra", "reverse": True},
    {"query": "zebra", "assignee_id": "me"},
    {"query": "zebra", "priority": ["high", "urgent"]},
    {"query": "zebra", "due_after": "2027-01-01"},
    {"query": "zebra", "team_id": TEAM},
    {},
    *({"query": "zebra", "sort": sort} for sort in sorted(SORT_ATTRIBUTES)),
]


@pytest.mark.parametrize("budget", [2000, 3])
@pytest.mark.parametrize("arguments", SEARCHES, ids=json.dumps)
def test_a_narrow_walk_answers_what_a_whole_one_does(
    client: TestClient,
    workspace: str,
    repositories: Any,
    monkeypatch: pytest.MonkeyPatch,
    budget: int,
    arguments: dict[str, Any],
) -> None:
    """Issues, order, cursors and the truncated flag are the same on every page either way."""
    _seed(repositories, workspace)
    secret = mint(repositories, MEMBER, ("issues:read",))
    monkeypatch.setattr(issue_writes, "TEAM_SCAN_BUDGET", budget)

    narrow = _pages(client, secret, arguments)
    monkeypatch.setattr(issue_tools, "search_attributes", lambda *_: None)
    whole = _pages(client, secret, arguments)

    assert narrow == whole
    assert any(page["issues"] for page in whole)


@pytest.mark.parametrize(
    ("bound", "found"), [({"completed_before": "2026-06-01"}, [1]), ({"completed_after": "2026-06-01"}, [2, 3])]
)
def test_a_completed_issue_with_no_completion_time_is_weighed_by_its_last_change(
    client: TestClient,
    workspace: str,
    repositories: Any,
    monkeypatch: pytest.MonkeyPatch,
    bound: dict[str, str],
    found: list[int],
) -> None:
    """A completion filter falls back to `updated_at`, so the narrow walk reads it and fills the page as a whole one.

    Sorted by key, because the default sort reads `updated_at` for itself.
    """
    statuses = repositories.team_config.list_statuses(workspace, TEAM)
    done = next(row.status_id for row in statuses if row.category == "completed")
    old = datetime(2026, 1, 5, tzinfo=UTC)
    recent = datetime(2026, 9, 1, tzinfo=UTC)
    numbered = {_put(repositories, workspace, 1, "Zebra audit", status_id=done, updated_at=old): 1}
    for number in (2, 3):
        numbered[_put(repositories, workspace, number, "Zebra", status_id=done, completed_at=recent)] = number
    secret = mint(repositories, MEMBER, ("issues:read",))
    arguments = {"query": "zebra", "sort": "key_asc", **bound}

    narrow = _pages(client, secret, arguments)
    monkeypatch.setattr(issue_tools, "search_attributes", lambda *_: None)

    assert narrow == _pages(client, secret, arguments)
    assert [numbered[row["issue_id"]] for page in narrow for row in page["issues"]] == found


def test_a_match_past_the_indexed_opening_of_a_body_is_found(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    """A body is still matched whole, where the search index would hold only its opening."""
    found = _put(repositories, workspace, 1, "Chore", body="filler " * BODY_BYTES + "zebra")
    secret = mint(repositories, MEMBER, ("issues:read",))

    assert [row["issue_id"] for row in _page(client, secret, {"query": "zebra"})["issues"]] == [found]


def test_a_team_the_caller_cannot_see_is_never_read(
    client: TestClient, workspace: str, repositories: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A credential kept to one team reads and answers that team's issues alone."""
    seen = _put(repositories, workspace, 1, "Zebra audit")
    _put(repositories, workspace, 1, "Zebra elsewhere", OTHER_TEAM)
    secret = mint_restricted(repositories, [TEAM])
    read: list[str] = []
    original = IssueRepository.read_team_newest

    def noted(self: IssueRepository, workspace_id: str, team_id: str, *args: Any, **kwargs: Any) -> Any:
        """Read a team, noting which."""
        read.append(team_id)
        return original(self, workspace_id, team_id, *args, **kwargs)

    monkeypatch.setattr(IssueRepository, "read_team_newest", noted)

    assert [row["issue_id"] for row in _page(client, secret, {"query": "zebra"})["issues"]] == [seen]
    assert set(read) == {TEAM}


def _private(issue: Issue) -> dict[str, Any]:
    """Make an issue private to someone else."""
    return {"private": True}


def _elsewhere(issue: Issue) -> dict[str, Any]:
    """Move an issue to another team."""
    return {"team_id": OTHER_TEAM}


def _reworded(issue: Issue) -> dict[str, Any]:
    """Change an issue so it no longer holds the query."""
    return {"title": "Something else"}


@pytest.mark.parametrize("stale", [1, 2])
@pytest.mark.parametrize("change", [None, _private, _elsewhere, _reworded])
def test_an_issue_changed_between_the_two_reads_drops_out(
    client: TestClient,
    workspace: str,
    repositories: Any,
    monkeypatch: pytest.MonkeyPatch,
    change: Callable[[Issue], dict[str, Any]] | None,
    stale: int,
) -> None:
    """One gone, hidden, moved or reworded after the walk is left out, and the cursor still reaches the rest."""
    ids = [_put(repositories, workspace, number, "Zebra audit") for number in range(1, 6)]
    secret = mint(repositories, MEMBER, ("issues:read",))
    original = IssueRepository.get_many

    def changed(self: IssueRepository, workspace_id: str, issue_ids: list[str]) -> dict[str, Issue]:
        """Answer the full read as if the newest issues had changed since the walk."""
        found = original(self, workspace_id, issue_ids)
        for issue_id in ids[-stale:]:
            target = found.pop(issue_id, None)
            if target is not None and change is not None:
                found[issue_id] = target.model_copy(update=change(target))
        return found

    monkeypatch.setattr(IssueRepository, "get_many", changed)

    pages = _pages(client, secret, {"query": "zebra"})

    answered = [row["issue_id"] for page in pages for row in page["issues"]]
    assert sorted(answered) == sorted(ids[:-stale])
    assert all(page["truncated"] for page in pages[:-1] if len(page["issues"]) < 2)


def test_a_full_read_retries_unprocessed_keys_and_keeps_the_order(
    client: TestClient, workspace: str, repositories: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keys DynamoDB hands back unread are asked for again, and the page stays in the walk's order."""
    for number in range(1, 6):
        _put(repositories, workspace, number, "Zebra audit")
    secret = mint(repositories, MEMBER, ("issues:read",))
    expected = _page(client, secret, {"query": "zebra"})
    original = BaseClient._make_api_call  # pyright: ignore[reportPrivateUsage]
    sizes: list[int] = []

    def shedding(self: BaseClient, operation_name: str, api_params: dict[str, Any]) -> Any:
        """Answer only the last key of the page's first batch read, handing the rest back."""
        tables = api_params.get("RequestItems", {})
        name = next((table for table in tables if table.endswith("issues")), "")
        if operation_name != "BatchGetItem" or not name:
            return original(self, operation_name, api_params)
        keys = tables[name]["Keys"]
        sizes.append(len(keys))
        if len(sizes) > 1:
            return original(self, operation_name, api_params)
        answer = original(self, operation_name, {"RequestItems": {name: {**tables[name], "Keys": keys[-1:]}}})
        return {**answer, "UnprocessedKeys": {name: {**tables[name], "Keys": keys[:-1]}}}

    monkeypatch.setattr(BaseClient, "_make_api_call", shedding)

    assert _page(client, secret, {"query": "zebra"}) == expected
    assert sizes[:2] == [5, 4]


def test_the_walk_reads_the_outline_and_the_body_alone(
    client: TestClient, workspace: str, repositories: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every team read names its attributes, the body among them."""
    _seed(repositories, workspace)
    secret = mint(repositories, MEMBER, ("issues:read",))
    original = BaseClient._make_api_call  # pyright: ignore[reportPrivateUsage]
    asked: list[set[str]] = []

    def noted(self: BaseClient, operation_name: str, api_params: dict[str, Any]) -> Any:
        """Make the call, noting the attributes an issue walk names."""
        if operation_name == "Query" and api_params.get("IndexName") == "ws_team-key_number-index":
            asked.append(set(api_params.get("ExpressionAttributeNames", {}).values()))
        return original(self, operation_name, api_params)

    monkeypatch.setattr(BaseClient, "_make_api_call", noted)
    _page(client, secret, {"query": "zebra"})

    needed = (OUTLINE_ATTRIBUTES - SPARE_ATTRIBUTES) | {"body"}
    assert asked and all(names >= needed and "label_ids" not in names for names in asked)

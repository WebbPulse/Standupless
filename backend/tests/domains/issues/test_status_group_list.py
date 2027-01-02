"""The list route's status read, `totals_by=status`: a person's issues counted exactly and paged by status group."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.common.db.dynamo.team_config import Status, default_triage_settings, workspace_status_key
from app.common.issue_status_groups import status_group_ranks
from tests.domains.helpers import MEMBER, OWNER, sign_in
from tests.domains.issues.conftest import OTHER_TEAM, TEAM, create_issue

CATEGORY_ORDER = ["backlog", "unstarted", "started", "completed", "cancelled"]


def _statuses(repositories: Any, workspace: str, team: str) -> "dict[str, str]":
    """One team's status ids, keyed by category."""
    return {row.category: row.status_id for row in repositories.team_config.list_statuses(workspace, team)}


def _seed(client: TestClient, repositories: Any, workspace: str) -> "dict[str, str]":
    """Two of the owner's issues per status category, one in each team, created closed first, plus one of a member's.

    Returns:
        Each of the owner's issues' category by its id.
    """
    sign_in(client, MEMBER)
    create_issue(client, workspace, title="Someone else's", assignee_id=MEMBER)
    sign_in(client, OWNER)
    made: dict[str, str] = {}
    for team in (TEAM, OTHER_TEAM):
        ids = _statuses(repositories, workspace, team)
        for category in reversed(CATEGORY_ORDER):
            row = create_issue(
                client, workspace, team_id=team, title=category, status_id=ids[category], assignee_id=OWNER
            )
            made[row["id"]] = category
    return made


def _pages(client: TestClient, workspace: str, **scope: str) -> "list[dict[str, Any]]":
    """Every page of a list in status group order, three rows at a time."""
    pages: list[dict[str, Any]] = []
    cursor: "str | None" = None
    while True:
        params: dict[str, Any] = {**scope, "totals_by": "status", "limit": 3}
        if cursor is not None:
            params["cursor"] = cursor
        response = client.get(f"/api/workspaces/{workspace}/issues", params=params)
        assert response.status_code == 200, response.text
        pages.append(response.json())
        cursor = pages[-1]["next_cursor"]
        if cursor is None:
            return pages


@pytest.mark.parametrize("person", ["assignee_id", "creator_id", "subscriber_id"])
def test_status_groups_page_in_order_across_teams_with_exact_totals(
    client: TestClient, repositories: Any, workspace: str, person: str
) -> None:
    """Every My issues tab counts each status on page one and only ever adds rows at or below the last one read."""
    made = _seed(client, repositories, workspace)

    pages = _pages(client, workspace, **{person: "me"})

    assert len(pages) == 4
    first = pages[0]
    assert first["total"] == 10
    assert first["total_is_lower_bound"] is False
    assert sum(first["status_totals"].values()) == 10
    assert first.get("focus_sections") is None
    assert first.get("group_totals") is None
    assert all(page.get("status_totals") is None for page in pages[1:])
    rows = [row["id"] for page in pages for row in page["issues"]]
    assert sorted(rows) == sorted(made)
    ranks = [CATEGORY_ORDER.index(made[row]) for row in rows]
    assert ranks == sorted(ranks)


@pytest.mark.parametrize("sort", ["updated_desc", "created_desc", "priority_desc", "due_asc", "status_asc"])
@pytest.mark.parametrize("reverse", ["false", "true"])
def test_closing_the_last_row_of_a_page_skips_nothing(
    client: TestClient, repositories: Any, workspace: str, sort: str, reverse: str
) -> None:
    """The next page starts after the place the last row held, not after wherever it has moved to since."""
    made = _seed(client, repositories, workspace)
    params = {"assignee_id": "me", "totals_by": "status", "limit": 3, "sort": sort, "reverse": reverse}
    first = client.get(f"/api/workspaces/{workspace}/issues", params=params).json()
    read = [row["id"] for row in first["issues"]]
    last = first["issues"][-1]
    cancelled = _statuses(repositories, workspace, last["team_id"])["cancelled"]
    moved = client.patch(f"/api/workspaces/{workspace}/issues/{last['id']}", json={"status_id": cancelled})
    assert moved.status_code == 200, moved.text

    rest = client.get(
        f"/api/workspaces/{workspace}/issues", params={**params, "limit": 50, "cursor": first["next_cursor"]}
    ).json()

    after = [row["id"] for row in rest["issues"]]
    assert set(read) | set(after) == set(made)
    assert set(read) & set(after) <= {last["id"]}


def test_triage_leads_when_it_is_listed(client: TestClient, repositories: Any, workspace: str) -> None:
    """An issue waiting in triage is listed ahead of every status, as its group is drawn."""
    made = _seed(client, repositories, workspace)
    last = next(issue_id for issue_id, category in made.items() if category == "cancelled")
    team = repositories.issues.get(workspace, last).team_id
    repositories.team_config.put_triage_settings(
        default_triage_settings(workspace, team).model_copy(update={"enabled": True})
    )
    moved = client.patch(f"/api/workspaces/{workspace}/issues/{last}", json={"status_id": "triage"})
    assert moved.status_code == 200, moved.text

    pages = _pages(client, workspace, assignee_id="me", include_triage="true")

    assert pages[0]["issues"][0]["id"] == last
    assert pages[0]["status_totals"]["triage"] == 1


def test_a_list_with_no_single_person_reads_plainly(client: TestClient, repositories: Any, workspace: str) -> None:
    """Asked of a list no person keys, the grouping is left aside and the list still answers."""
    _seed(client, repositories, workspace)

    response = client.get(f"/api/workspaces/{workspace}/issues", params={"totals_by": "status", "limit": 50})

    assert response.status_code == 200, response.text
    assert len(response.json()["issues"]) == 11


def test_shared_workspace_statuses_are_drawn_in_their_own_place(
    client: TestClient, repositories: Any, workspace: str
) -> None:
    """Statuses two teams share from the workspace group between the teams' own, by position rather than name."""
    shared = {"Verifying": 50, "Approving": 51}
    for name, position in shared.items():
        repositories.team_config.create_status(
            _status("", name, "started", position).model_copy(
                update={"workspace_id": workspace, "config_key": workspace_status_key(f"-{name}")}
            )
        )
    sign_in(client, OWNER)
    for team in (TEAM, OTHER_TEAM):
        own = _statuses(repositories, workspace, team)
        for title, status_id in (
            ("cancelled", own["cancelled"]),
            ("Approving", "-Approving"),
            ("Verifying", "-Verifying"),
            ("backlog", own["backlog"]),
        ):
            create_issue(client, workspace, team_id=team, title=title, status_id=status_id, assignee_id=OWNER)

    pages = _pages(client, workspace, assignee_id="me")

    titles = [row["title"] for page in pages for row in page["issues"]]
    assert titles == [title for title in ("backlog", "Verifying", "Approving", "cancelled") for _ in range(2)]


def _status(team: str, name: str, category: str, position: int) -> Status:
    """One status row of a team."""
    return Status(
        workspace_id="ws",
        config_key=f"{team}#{name}",
        team_id=team,
        status_id=f"{team}-{name}",
        name=name,
        category=category,
        position=position,
    )


def test_like_named_statuses_share_their_lowest_place_and_ties_go_by_name() -> None:
    """A merged group sits at the lowest position any team gives it, and equal positions order by name."""
    ranks = status_group_ranks(
        {
            "a": [_status("a", "Review", "started", 5), _status("a", "Doing", "started", 2)],
            "b": [_status("b", " review ", "started", 1), _status("b", "Building", "started", 2)],
        }
    )

    assert ranks[("a", "a-Review")] == ranks[("b", "b- review ")]
    ordered = sorted(ranks, key=lambda key: ranks[key])
    assert [status_id for _, status_id in ordered[2:]] == ["b-Building", "a-Doing"]

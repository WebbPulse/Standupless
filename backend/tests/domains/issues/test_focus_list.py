"""The list route's Focus read, `totals_by=focus`: sections counted exactly and paged in order across teams."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from fastapi.testclient import TestClient

from app.common.db.dynamo.planning import Cycle, cycle_key
from tests.domains.helpers import MEMBER, OWNER, sign_in
from tests.domains.issues.conftest import OTHER_TEAM, TEAM, create_issue

SECTION_ORDER = ["urgent", "sla", "blockers", "cycle", "active", "triage", "backlog", "completed"]


def _statuses(repositories: Any, workspace: str, team: str) -> "dict[str, str]":
    """One team's status ids, keyed by category."""
    return {row.category: row.status_id for row in repositories.team_config.list_statuses(workspace, team)}


def _current_cycle(repositories: Any, workspace: str, team: str, cycle_id: str) -> None:
    """Store a cycle of `team` that is running today."""
    today = date.today()
    repositories.planning.create_cycle(
        Cycle(
            workspace_id=workspace,
            planning_key=cycle_key(team, cycle_id),
            cycle_id=cycle_id,
            team_id=team,
            name=cycle_id,
            start_date=(today - timedelta(days=3)).isoformat(),
            end_date=(today + timedelta(days=3)).isoformat(),
            created_by=OWNER,
        )
    )


def _seed(client: TestClient, repositories: Any, workspace: str) -> "dict[str, str]":
    """Eight issues assigned to the owner across both teams, one per expected place, plus one of someone else's.

    Returns:
        Each issue's id by a short name.
    """
    here = _statuses(repositories, workspace, TEAM)
    there = _statuses(repositories, workspace, OTHER_TEAM)
    _current_cycle(repositories, workspace, OTHER_TEAM, "NOW")
    sign_in(client, OWNER)

    def make(name: str, team: str, status: str, **payload: Any) -> str:
        """Create one assigned issue and answer its id."""
        return create_issue(
            client, workspace, team_id=team, title=name, status_id=status, assignee_id=OWNER, **payload
        )["id"]

    ids = {
        "urgent_here": make("urgent_here", TEAM, here["unstarted"], priority="urgent"),
        "urgent_there": make("urgent_there", OTHER_TEAM, there["started"], priority="urgent"),
        "blocker": make("blocker", TEAM, here["unstarted"]),
        "cycle": make("cycle", OTHER_TEAM, there["unstarted"]),
        "active_unstarted": make("active_unstarted", OTHER_TEAM, there["unstarted"], priority="high"),
        "active_started": make("active_started", TEAM, here["started"], priority="low"),
        "backlog": make("backlog", TEAM, here["backlog"]),
        "done": make("done", OTHER_TEAM, there["completed"], priority="urgent"),
    }
    repositories.issues.set_blocking_count(workspace, ids["blocker"], 1)
    patched = client.patch(f"/api/workspaces/{workspace}/issues/{ids['cycle']}", json={"cycle_id": "NOW"})
    assert patched.status_code == 200, patched.text
    create_issue(client, workspace, title="Someone else's", assignee_id=MEMBER, priority="urgent")
    return ids


def _pages(client: TestClient, workspace: str, limit: int) -> "list[dict[str, Any]]":
    """Every page of the owner's assigned issues in Focus order, `limit` rows at a time."""
    pages: list[dict[str, Any]] = []
    cursor: "str | None" = None
    while True:
        params: dict[str, Any] = {"assignee_id": "me", "totals_by": "focus", "limit": limit}
        if cursor is not None:
            params["cursor"] = cursor
        response = client.get(f"/api/workspaces/{workspace}/issues", params=params)
        assert response.status_code == 200, response.text
        body = response.json()
        pages.append(body)
        cursor = body["next_cursor"]
        if cursor is None:
            return pages


def test_focus_pages_across_teams_in_section_order_with_exact_totals(
    client: TestClient, repositories: Any, workspace: str
) -> None:
    """Page one counts every section exactly, and later pages only add rows at or below the last section read."""
    ids = _seed(client, repositories, workspace)
    names = {issue_id: name for name, issue_id in ids.items()}

    pages = _pages(client, workspace, limit=3)

    assert len(pages) == 3
    first = pages[0]
    assert first["total"] == 8
    assert first["total_is_lower_bound"] is False
    assert first["group_totals"] == {"urgent": 2, "blockers": 1, "cycle": 1, "active": 2, "backlog": 1, "completed": 1}
    assert sum(first["status_totals"].values()) == 8
    assert all(page.get("group_totals") is None for page in pages[1:])
    rows = [row for page in pages for row in page["issues"]]
    sections = {issue_id: section for page in pages for issue_id, section in page["focus_sections"].items()}
    assert sorted(row["id"] for row in rows) == sorted(ids.values())
    ranks = [SECTION_ORDER.index(sections[row["id"]]) for row in rows]
    assert ranks == sorted(ranks)
    order = [names[row["id"]] for row in rows]
    assert order[2:] == ["blocker", "cycle", "active_started", "active_unstarted", "backlog", "done"]
    assert set(order[:2]) == {"urgent_here", "urgent_there"}
    assert order[0] == "urgent_there"


def test_a_page_resumes_after_the_last_row_even_when_rows_above_it_move(
    client: TestClient, repositories: Any, workspace: str
) -> None:
    """A row moved into a section already read does not push a row read before onto the next page."""
    ids = _seed(client, repositories, workspace)
    first = client.get(
        f"/api/workspaces/{workspace}/issues", params={"assignee_id": "me", "totals_by": "focus", "limit": 4}
    ).json()
    read = [row["id"] for row in first["issues"]]
    assert ids["backlog"] not in read
    moved = client.patch(f"/api/workspaces/{workspace}/issues/{ids['backlog']}", json={"priority": "urgent"})
    assert moved.status_code == 200, moved.text

    rest = client.get(
        f"/api/workspaces/{workspace}/issues",
        params={"assignee_id": "me", "totals_by": "focus", "limit": 10, "cursor": first["next_cursor"]},
    ).json()

    after = [row["id"] for row in rest["issues"]]
    assert not set(after) & set(read)
    assert ids["active_started"] in after


def test_closing_the_last_row_of_a_page_skips_nothing(client: TestClient, repositories: Any, workspace: str) -> None:
    """The next page starts after the place the last row held, not after the Completed section it moved to."""
    ids = _seed(client, repositories, workspace)
    params = {"assignee_id": "me", "totals_by": "focus", "limit": 3}
    first = client.get(f"/api/workspaces/{workspace}/issues", params=params).json()
    read = [row["id"] for row in first["issues"]]
    last = first["issues"][-1]
    completed = _statuses(repositories, workspace, last["team_id"])["completed"]
    moved = client.patch(f"/api/workspaces/{workspace}/issues/{last['id']}", json={"status_id": completed})
    assert moved.status_code == 200, moved.text

    rest = client.get(
        f"/api/workspaces/{workspace}/issues", params={**params, "limit": 50, "cursor": first["next_cursor"]}
    ).json()

    after = [row["id"] for row in rest["issues"]]
    assert set(read) | set(after) == set(ids.values())
    assert set(read) & set(after) <= {last["id"]}


def test_focus_on_a_list_with_no_single_person_reads_it_plainly(client: TestClient, workspace: str) -> None:
    """A fanned out list has no keyed rows to section, so it reads as it would without Focus rather than walk whole."""
    sign_in(client, OWNER)

    response = client.get(f"/api/workspaces/{workspace}/issues", params={"totals_by": "focus"})

    assert response.status_code == 200
    body = response.json()
    assert body["focus_sections"] is None
    assert body["group_totals"] is None

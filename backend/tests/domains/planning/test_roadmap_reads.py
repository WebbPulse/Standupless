"""The roadmap reads only what its page answers, and its keyed cursor walks every entry once.

Every planning query the route sends is counted by wrapping the package
repository's `query`. The workspace is seeded at two sizes, with cycles on both
teams and projects all sorting after the first page, so any read that grew with the
workspace rather than the page shows as a difference between them.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from webbpulse.dynamodb import Page, Repository, encode_start_key, new_ulid

from app.common.api.pagination import digest_scope
from app.common.api.schemas.planning import MAX_LIMIT
from app.common.db.dynamo.planning import (
    MIGRATION_PARTITION,
    PROJECT_ORDER_READY_KEY,
    Cycle,
    as_cycle_item,
    as_project_item,
    cycle_key,
    project_key,
)
from tests.domains.helpers import MEMBER, OWNER, sign_in
from tests.domains.planning.conftest import OTHER_TEAM, TEAM, WORKSPACE, seed_project

PAGE = 5

START = date(2030, 1, 1)


@dataclass
class QueryCount:
    """How many queries the planning table was sent.

    Attributes:
        calls: Query requests sent.
        items: Items DynamoDB read to answer them.
    """

    calls: int = 0
    items: int = 0


@pytest.fixture
def planning_queries(monkeypatch: pytest.MonkeyPatch) -> Iterator[QueryCount]:
    """Count every query the package repository sends to the planning table.

    Args:
        monkeypatch: Swaps the repository's query for a counting one.

    Yields:
        The running count, reset by the test before the call it measures.
    """
    count = QueryCount()
    query = Repository.query

    def counted(self: Repository, *args: Any, **kwargs: Any) -> Page:
        """Send the query and count it when it reads the planning table."""
        page = query(self, *args, **kwargs)
        if self.table_name.endswith("planning"):
            count.calls += 1
            count.items += page.scanned_count
        return page

    monkeypatch.setattr(Repository, "query", counted)
    yield count


def _seed_cycles(repositories: Any, team_id: str, first: date, count: int) -> None:
    """Write `count` back-to-back one-week cycles for one team, straight to the table.

    Args:
        repositories: The mocked repositories.
        team_id: The team the cycles belong to.
        first: The first cycle's start date.
        count: How many cycles to write.
    """
    rows: list[dict[str, Any]] = []
    for index in range(count):
        cycle_id = new_ulid()
        start = first + timedelta(days=7 * index)
        cycle = Cycle(
            workspace_id=WORKSPACE,
            planning_key=cycle_key(team_id, cycle_id),
            cycle_id=cycle_id,
            team_id=team_id,
            name=f"{team_id[-4:]}-C{index}",
            start_date=start.isoformat(),
            end_date=(start + timedelta(days=6)).isoformat(),
            created_by=MEMBER,
        )
        rows.append(as_cycle_item(cycle))
    repositories.planning._repository.put_many(rows)


def _seed_projects(repositories: Any, template_id: str, count: int, target: date | None) -> None:
    """Write `count` copies of a route-made project, straight to the table.

    Args:
        repositories: The mocked repositories.
        template_id: A project created through the route, copied for every row.
        count: How many projects to write.
        target: The target date every copy takes, or `None` for undated.
    """
    template = repositories.planning.get_project(WORKSPACE, template_id)
    assert template is not None
    rows: list[dict[str, Any]] = []
    for index in range(count):
        project_id = new_ulid()
        update = {
            "project_id": project_id,
            "planning_key": project_key(project_id),
            "name": f"P{index}",
            "target_date": target.isoformat() if target else None,
        }
        rows.append(as_project_item(template.model_copy(update=update)))
    repositories.planning._repository.put_many(rows)


def _first_page(client: TestClient, workspace: str, count: QueryCount) -> QueryCount:
    """Measure the queries of one first roadmap page.

    Args:
        client: The planning client, signed in.
        workspace: The workspace read.
        count: The running query count.

    Returns:
        The queries the one call sent.
    """
    client.get(f"/api/workspaces/{workspace}/roadmap", params={"limit": PAGE})
    count.calls, count.items = 0, 0
    response = client.get(f"/api/workspaces/{workspace}/roadmap", params={"limit": PAGE})
    assert response.status_code == 200, response.text
    assert len(response.json()["entries"]) == PAGE
    return QueryCount(count.calls, count.items)


def _walk(client: TestClient, workspace: str, **params: Any) -> list[str]:
    """Every entry id the roadmap answers, page by page.

    Args:
        client: The planning client, signed in.
        workspace: The workspace read.
        **params: Filters sent with every page.

    Returns:
        The ids in the order the pages answered them.
    """
    seen: list[str] = []
    cursor: str | None = None
    for _ in range(200):
        query = dict(params, limit=3) | ({"cursor": cursor} if cursor else {})
        page = client.get(f"/api/workspaces/{workspace}/roadmap", params=query).json()
        seen.extend(entry["id"] for entry in page["entries"])
        cursor = page["next_cursor"]
        if not cursor:
            return seen
    raise AssertionError("the cursor never ended")


def _unpaged(client: TestClient, workspace: str, **params: Any) -> list[str]:
    """Every entry id in one page large enough to hold them all.

    Args:
        client: The planning client, signed in.
        workspace: The workspace read.
        **params: Filters sent with the call.

    Returns:
        The ids in the roadmap's order.
    """
    page = client.get(f"/api/workspaces/{workspace}/roadmap", params=dict(params, limit=MAX_LIMIT)).json()
    assert page["next_cursor"] is None
    return [entry["id"] for entry in page["entries"]]


def test_a_first_page_sends_the_same_queries_whatever_the_workspace_holds(
    client: TestClient, workspace: str, repositories: Any, planning_queries: QueryCount
) -> None:
    """A page of five sends one bounded query per team and one for projects, at any size.

    The large workspace holds more than a default DynamoDB page of cycles on each
    team and of projects, so the old drain of every team's cycles and every project
    would send more queries at the large size than at the small one.
    """
    sign_in(client, OWNER)
    template = seed_project(client, workspace, name="Template", target_date="2031-01-01")["project_id"]
    _seed_cycles(repositories, TEAM, START, PAGE)
    _seed_cycles(repositories, OTHER_TEAM, START, PAGE)
    at_small = _first_page(client, workspace, planning_queries)

    _seed_cycles(repositories, TEAM, START + timedelta(days=7 * PAGE), 120)
    _seed_cycles(repositories, OTHER_TEAM, START + timedelta(days=7 * PAGE), 120)
    _seed_projects(repositories, template, 150, date(2040, 1, 1))
    at_large = _first_page(client, workspace, planning_queries)

    print(f"small calls={at_small.calls} items={at_small.items}; large calls={at_large.calls} items={at_large.items}")
    assert at_large.calls == at_small.calls == 3
    assert at_large.items <= 3 * (PAGE + 2)


def test_the_cursor_walks_mixed_teams_and_shared_dates_once_in_order(client: TestClient, workspace: str) -> None:
    """Paging by threes answers every entry exactly once, in the order one unpaged read gives.

    Both teams' cycles end on the same dates, projects share those dates too, and
    undated projects trail, so page boundaries fall inside a date and inside the
    undated tail.
    """
    sign_in(client, OWNER)
    for team_id in (TEAM, OTHER_TEAM):
        for week in range(4):
            start = START + timedelta(days=7 * week)
            response = client.post(
                f"/api/workspaces/{workspace}/cycles",
                json={
                    "team_id": team_id,
                    "name": f"{team_id[-4:]}-{week}",
                    "start_date": start.isoformat(),
                    "end_date": (start + timedelta(days=6)).isoformat(),
                },
            )
            assert response.status_code == 201, response.text
    for week in range(4):
        end = START + timedelta(days=7 * week + 6)
        seed_project(client, workspace, name=f"Dated {week}", target_date=end.isoformat())
        seed_project(client, workspace, team_id=OTHER_TEAM, name=f"Other {week}", target_date=end.isoformat())
    for index in range(4):
        seed_project(client, workspace, name=f"Someday {index}")

    expected = _unpaged(client, workspace)

    assert len(expected) == 20
    assert _walk(client, workspace) == expected
    assert _walk(client, workspace, kind="cycle") == _unpaged(client, workspace, kind="cycle")
    assert _walk(client, workspace, kind="project") == _unpaged(client, workspace, kind="project")
    assert _walk(client, workspace, team_id=OTHER_TEAM) == _unpaged(client, workspace, team_id=OTHER_TEAM)


def test_entries_on_one_date_are_ordered_by_id(client: TestClient, workspace: str) -> None:
    """A date shared by a cycle and projects is broken by id, the order the indexes keep."""
    sign_in(client, MEMBER)
    for name in ("First", "Second"):
        seed_project(client, workspace, name=name, target_date="2030-01-07")
    response = client.post(
        f"/api/workspaces/{workspace}/cycles",
        json={"team_id": TEAM, "name": "Week", "start_date": "2030-01-01", "end_date": "2030-01-07"},
    )
    assert response.status_code == 201, response.text

    entries = client.get(f"/api/workspaces/{workspace}/roadmap").json()["entries"]

    assert [entry["id"] for entry in entries] == sorted(entry["id"] for entry in entries)


def test_an_offset_cursor_from_before_the_keyed_cursor_restarts(client: TestClient, workspace: str) -> None:
    """A bookmark minted by the offset cursor answers the first page rather than an error."""
    sign_in(client, MEMBER)
    seed_project(client, workspace, name="Only one", target_date="2030-01-01")
    stale = encode_start_key({"offset": 1}, scope=digest_scope(f"roadmap-keyed:{workspace}:{TEAM}:all"))

    response = client.get(f"/api/workspaces/{workspace}/roadmap", params={"cursor": stale})

    assert response.status_code == 200
    assert [entry["name"] for entry in response.json()["entries"]] == ["Only one"]


def test_the_walk_holds_before_the_project_order_backfill(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    """Without the backfill marker the projects come from the full list, and paging still covers each once."""
    repositories.planning._repository.delete(
        {"workspace_id": MIGRATION_PARTITION, "planning_key": PROJECT_ORDER_READY_KEY}
    )
    repositories.planning._project_order_ready = False
    sign_in(client, MEMBER)
    for month in range(1, 6):
        seed_project(client, workspace, name=f"M{month}", target_date=f"2030-0{month}-01")
    seed_project(client, workspace, name="Undated")

    assert _walk(client, workspace) == _unpaged(client, workspace)
    assert len(_unpaged(client, workspace)) == 6

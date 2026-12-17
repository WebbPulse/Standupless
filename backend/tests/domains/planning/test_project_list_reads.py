"""The project list reads only the rows its page answers, whatever the workspace holds.

Every planning read the route makes is counted by wrapping the package
repository's query, get and batch get, and its read units are estimated the way
DynamoDB bills an eventually consistent query: half a unit per 4 KB read, per
request. The workspace is seeded at two sizes with stranded `project#<id>#cycle#`
rows beside every project, which is the shape that made each call cost hundreds
of units in production.
"""

from __future__ import annotations

import json
import math
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from webbpulse.dynamodb import Page, Repository, new_ulid

from app.common.db.dynamo.planning import (
    MIGRATION_PARTITION,
    PROJECT_ORDER_ATTRIBUTE,
    PROJECT_ORDER_READY_KEY,
    as_project_item,
    project_key,
)
from scripts.backfill_project_order_index import run
from tests.domains.helpers import MEMBER, sign_in
from tests.domains.planning.conftest import OTHER_TEAM, WORKSPACE, seed_project

STRANDED_PER_PROJECT = 10

PAGE = 5

EPOCH = datetime(2021, 1, 1, tzinfo=UTC)


@dataclass
class PlanningReads:
    """What the planning table was asked to read.

    Attributes:
        calls: Read requests sent.
        items: Items DynamoDB read, before any filter.
        units: Estimated read units consumed.
    """

    calls: int = 0
    items: int = 0
    units: float = 0.0

    def record(self, items: list[dict[str, Any]], scanned: int) -> None:
        """Count one read request.

        Args:
            items: The items the request answered.
            scanned: How many items DynamoDB read to answer it.
        """
        size = sum(len(json.dumps(item, default=str)) for item in items)
        self.calls += 1
        self.items += scanned
        self.units += max(1, math.ceil(size / 4096)) * 0.5


@pytest.fixture
def planning_reads(monkeypatch: pytest.MonkeyPatch) -> Iterator[PlanningReads]:
    """Count every read the package repository sends to the planning table.

    Yields:
        The running count, reset by the test before the call it measures.
    """
    reads = PlanningReads()
    query = Repository.query
    get = Repository.get
    batch_get = Repository.batch_get

    def is_planning(repository: Repository) -> bool:
        return repository.table_name.endswith("planning")

    def counted_query(self: Repository, *args: Any, **kwargs: Any) -> Page:
        page = query(self, *args, **kwargs)
        if is_planning(self):
            reads.record(page.items, page.scanned_count)
        return page

    def counted_get(self: Repository, *args: Any, **kwargs: Any) -> Any:
        item = get(self, *args, **kwargs)
        if is_planning(self):
            reads.record([item] if item else [], 1)
        return item

    def counted_batch_get(self: Repository, *args: Any, **kwargs: Any) -> Any:
        items = batch_get(self, *args, **kwargs)
        if is_planning(self):
            reads.record(list(items), len(items))
        return items

    monkeypatch.setattr(Repository, "query", counted_query)
    monkeypatch.setattr(Repository, "get", counted_get)
    monkeypatch.setattr(Repository, "batch_get", counted_batch_get)
    yield reads


def _seed(repositories: Any, template_id: str, count: int, **fields: Any) -> list[str]:
    """Write `count` copies of a project, each with stranded cycle rows under its key.

    Args:
        repositories: The mocked repositories the rows are written through.
        template_id: A project created through the route, copied for every row.
        count: How many projects to write.
        **fields: Fields every copy takes over the template's.

    Returns:
        The new projects' ids, oldest first.
    """
    template = repositories.planning.get_project(WORKSPACE, template_id)
    assert template is not None
    ids = [new_ulid(EPOCH + timedelta(milliseconds=index)) for index in range(count)]
    rows: list[dict[str, Any]] = []
    for index, project_id in enumerate(ids):
        update = {"project_id": project_id, "planning_key": project_key(project_id), "name": f"P{index}"}
        rows.append(as_project_item(template.model_copy(update=update | fields)))
        rows.extend(
            {
                "workspace_id": WORKSPACE,
                "planning_key": f"{project_key(project_id)}#cycle#{new_ulid()}",
                "kind": "cycle",
                "name": "stranded",
                "description": "x" * 400,
            }
            for _ in range(STRANDED_PER_PROJECT)
        )
    repositories.planning._repository.put_many(rows)
    return ids


def _reads_for_one_page(
    client: TestClient, workspace: str, repositories: Any, reads: PlanningReads, projects: int
) -> PlanningReads:
    """Seed a workspace of `projects` projects and measure one first page of the list.

    Args:
        client: The planning client, signed in.
        workspace: The workspace to seed.
        repositories: The mocked repositories.
        reads: The running planning read count.
        projects: How many projects the workspace holds.

    Returns:
        The planning reads the one list call made.
    """
    template = seed_project(client, workspace, name="Template", target_date="2020-01-01")["project_id"]
    _seed(repositories, template, projects - 1, target_date="2027-01-01")
    reads.calls, reads.items, reads.units = 0, 0, 0.0
    response = client.get(f"/api/workspaces/{workspace}/projects", params={"limit": PAGE})
    assert response.status_code == 200, response.text
    assert len(response.json()["projects"]) == PAGE
    return PlanningReads(reads.calls, reads.items, reads.units)


@pytest.mark.parametrize("projects", [5, 50])
def test_a_page_reads_the_same_whatever_the_workspace_holds(
    client: TestClient, workspace: str, repositories: Any, planning_reads: PlanningReads, projects: int
) -> None:
    """A page of five reads at most a page and a peek of project rows, at 5 projects as at 50."""
    sign_in(client, MEMBER)

    measured = _reads_for_one_page(client, workspace, repositories, planning_reads, projects)

    print(f"projects={projects} calls={measured.calls} items={measured.items} units={measured.units}")
    assert measured.items <= PAGE + 1 + 2
    assert measured.units <= 3.0


def test_the_prefix_read_before_the_backfill_grows_with_the_workspace(
    client: TestClient, workspace: str, repositories: Any, planning_reads: PlanningReads
) -> None:
    """Without the backfill marker the list falls back to the project prefix, stranded rows and all."""
    repositories.planning._repository.delete(
        {"workspace_id": MIGRATION_PARTITION, "planning_key": PROJECT_ORDER_READY_KEY}
    )
    repositories.planning._project_order_ready = False
    sign_in(client, MEMBER)

    measured = _reads_for_one_page(client, workspace, repositories, planning_reads, 50)

    print(f"prefix read: calls={measured.calls} items={measured.items} units={measured.units}")
    assert measured.items >= (50 - 1) * (STRANDED_PER_PROJECT + 1)


def _walk(client: TestClient, workspace: str, **params: Any) -> list[str]:
    """Every project id the list answers, page by page, failing on a repeat.

    Args:
        client: The planning client, signed in.
        workspace: The workspace listed.
        **params: Filters sent with every page.

    Returns:
        The ids in the order the pages answered them.
    """
    seen: list[str] = []
    cursor: str | None = None
    while True:
        query = dict(params, limit=3) | ({"cursor": cursor} if cursor else {})
        page = client.get(f"/api/workspaces/{workspace}/projects", params=query).json()
        seen.extend(row["project_id"] for row in page["projects"])
        cursor = page["next_cursor"]
        if not cursor:
            break
    assert len(seen) == len(set(seen))
    return seen


def test_pages_walk_the_filtered_order_with_no_gaps(client: TestClient, workspace: str, repositories: Any) -> None:
    """Pages over the index answer exactly the whole list's order, archived and other-team rows left out."""
    sign_in(client, MEMBER)
    template = seed_project(client, workspace, name="Template")["project_id"]
    dated = _seed(repositories, template, 7, target_date="2026-03-01")
    undated = _seed(repositories, template, 4)
    archived = _seed(repositories, template, 3, target_date="2026-01-01", archived_at=EPOCH)
    elsewhere = _seed(repositories, template, 3, target_date="2026-02-01", team_ids=[OTHER_TEAM])

    walked = _walk(client, workspace)
    narrowed = _walk(client, workspace, team_id=OTHER_TEAM)
    with_archived = _walk(client, workspace, include_archived="true")

    expected = sorted(elsewhere) + sorted(dated) + sorted([*undated, template])
    assert walked == expected
    assert narrowed == sorted(elsewhere)
    assert with_archived == sorted(archived) + expected


def test_a_page_carries_dependencies_on_projects_outside_it(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    """A blocker on a later page still shows on the blocked project's entry."""
    sign_in(client, MEMBER)
    first = seed_project(client, workspace, name="First", target_date="2026-01-01")["project_id"]
    later = seed_project(client, workspace, name="Later", target_date="2026-12-01")["project_id"]
    linked = client.post(
        f"/api/workspaces/{workspace}/projects/{later}/relations",
        json={"type": "blocks", "target_project_id": first},
    )
    assert linked.status_code in (200, 201), linked.text

    page = client.get(f"/api/workspaces/{workspace}/projects", params={"limit": 1}).json()

    assert [row["project_id"] for row in page["projects"]] == [first]
    assert page["projects"][0]["blocked_by_project_ids"] == [later]
    assert page["next_cursor"]


def test_a_foreign_cursor_starts_from_the_first_page(client: TestClient, workspace: str) -> None:
    """A cursor minted for another filter answers the first page rather than an error."""
    sign_in(client, MEMBER)
    for month in range(1, 4):
        seed_project(client, workspace, name=f"M{month}", target_date=f"2026-0{month}-01")
    archived_cursor = client.get(
        f"/api/workspaces/{workspace}/projects", params={"limit": 1, "include_archived": "true"}
    ).json()["next_cursor"]

    page = client.get(f"/api/workspaces/{workspace}/projects", params={"limit": 1, "cursor": archived_cursor})

    assert page.status_code == 200, page.text
    assert [row["name"] for row in page.json()["projects"]] == ["M1"]


def test_the_backfill_stamps_old_rows_and_switches_the_list_onto_the_index(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    """Rows saved before the index gain `project_order`, stranded rows stay out, and the list finds every project."""
    repositories.planning._repository.delete(
        {"workspace_id": MIGRATION_PARTITION, "planning_key": PROJECT_ORDER_READY_KEY}
    )
    repositories.planning._project_order_ready = False
    sign_in(client, MEMBER)
    template = seed_project(client, workspace, name="Template", target_date="2026-05-01")["project_id"]
    ids = [template, *_seed(repositories, template, 4, target_date="2026-04-01")]
    for project_id in ids:
        repositories.planning._repository.remove_attributes(
            {"workspace_id": WORKSPACE, "planning_key": project_key(project_id)}, [PROJECT_ORDER_ATTRIBUTE]
        )
    stored = list(repositories.planning._repository.iter_scan())

    dry = run(repositories.planning, stored, dry_run=True)
    tally = run(repositories.planning, stored, dry_run=False)
    again = run(repositories.planning, list(repositories.planning._repository.iter_scan()), dry_run=False)
    repositories.planning.mark_project_order_ready()
    listed = _walk(client, workspace)

    assert (dry.stamped, tally.stamped, again.stamped) == (5, 5, 0)
    assert tally.skipped == 4 * STRANDED_PER_PROJECT
    assert listed == sorted(ids[1:]) + [template]

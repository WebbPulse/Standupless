"""The project list reads only the rows its page answers, whatever the workspace holds.

Every planning read the route makes is counted by wrapping the package
repository's query, get and batch get, and its read units are estimated the way
DynamoDB bills an eventually consistent query: half a unit per 4 KB read, per
request. The workspace is seeded at two sizes with stranded `project#<id>#cycle#`
rows beside every project, which is the shape that made each call cost hundreds
of units in production, and with milestones on every project and a chain of
dependencies through them, so the page's milestone and dependency reads are
measured too.
"""

from __future__ import annotations

import json
import math
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from webbpulse.dynamodb import Page, Repository, new_ulid

from app.common.db.dynamo.planning import (
    BLOCKED_BY_READY_KEY,
    MIGRATION_PARTITION,
    PREFIX_RANGE_ROWS,
    PROJECT_BLOCKED_BY,
    PROJECT_ORDER_ATTRIBUTE,
    PROJECT_ORDER_READY_KEY,
    ProjectMilestone,
    ProjectRelation,
    as_milestone_item,
    as_project_item,
    blocked_by_key,
    milestone_key,
    project_key,
    project_relation_key,
)
from scripts import backfill_project_order_index
from scripts.backfill_project_blocked_by import run as run_blocked_by
from scripts.backfill_project_blocked_by import settle
from scripts.backfill_project_order_index import run
from tests.domains.helpers import MEMBER, sign_in
from tests.domains.planning.conftest import OTHER_TEAM, WORKSPACE, seed_project

STRANDED_PER_PROJECT = 10

MILESTONES_PER_PROJECT = 4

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
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)

    def record(self, items: list[dict[str, Any]], scanned: int) -> None:
        """Count one read request.

        Args:
            items: The items the request answered.
            scanned: How many items DynamoDB read to answer it.
        """
        size = sum(len(json.dumps(item, default=str)) for item in items)
        with self.lock:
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


def _seed_plans(repositories: Any, project_ids: list[str]) -> None:
    """Give every project dated milestones and chain the projects by dependencies, each blocking the next.

    Args:
        repositories: The mocked repositories the rows are written through.
        project_ids: The projects, in the order the chain runs.
    """
    milestones: list[dict[str, Any]] = []
    for project_id in project_ids:
        for index in range(MILESTONES_PER_PROJECT):
            milestone_id = new_ulid()
            milestones.append(
                as_milestone_item(
                    ProjectMilestone(
                        workspace_id=WORKSPACE,
                        planning_key=milestone_key(project_id, milestone_id),
                        milestone_id=milestone_id,
                        project_id=project_id,
                        name=f"M{index}",
                        description="x" * 400,
                        target_date=f"2026-0{index + 1}-01",
                        sort_order=f"a{index}",
                        created_by=MEMBER,
                    )
                )
            )
    repositories.planning._repository.put_many(milestones)
    for blocker, blocked in zip(project_ids, project_ids[1:], strict=False):
        repositories.planning.create_project_relation(
            ProjectRelation(
                workspace_id=WORKSPACE,
                planning_key=project_relation_key(blocker, blocked),
                project_id=blocker,
                target_project_id=blocked,
                created_by=MEMBER,
            )
        )


def _measure(client: TestClient, workspace: str, reads: PlanningReads) -> PlanningReads:
    """Measure one first page of the list.

    Args:
        client: The planning client, signed in.
        workspace: The workspace listed.
        reads: The running planning read count.

    Returns:
        The planning reads the one list call made.
    """
    reads.calls, reads.items, reads.units = 0, 0, 0.0
    response = client.get(f"/api/workspaces/{workspace}/projects", params={"limit": PAGE})
    assert response.status_code == 200, response.text
    page = response.json()["projects"]
    assert len(page) == PAGE
    assert all(len(row["milestone_markers"]) == MILESTONES_PER_PROJECT for row in page)
    assert sum(len(row["blocking_project_ids"]) for row in page) >= PAGE - 1
    return PlanningReads(reads.calls, reads.items, reads.units)


def _reads_for_one_page(
    client: TestClient, workspace: str, repositories: Any, reads: PlanningReads, projects: int
) -> PlanningReads:
    """Seed a workspace of `projects` projects with milestones and dependencies and measure one first page.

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
    ids = [template, *_seed(repositories, template, projects - 1, target_date="2027-01-01")]
    _seed_plans(repositories, ids)
    return _measure(client, workspace, reads)


def test_a_page_s_reads_are_bounded_by_the_page_whatever_the_workspace_holds(
    client: TestClient, workspace: str, repositories: Any, planning_reads: PlanningReads
) -> None:
    """A page of five reads no more at 90 projects than at 50, milestones and dependencies included.

    The workspace grows behind the first page: the projects added sort after it
    and carry their own milestones and a chain of dependencies, so every read that
    grew with the workspace rather than the page would show as a difference. A
    small workspace answers each kind of row in one query. A larger one may add
    the page's share of a range read for each kind and the one query a project it
    falls back on, both set by the page. The blocked-by marker is read first, as a
    warm function holds it, so the one marker read a cold function makes is not
    counted.
    """
    sign_in(client, MEMBER)
    template = seed_project(client, workspace, name="Template", target_date="2020-01-01")["project_id"]
    small = [template, *_seed(repositories, template, PAGE - 1, target_date="2027-01-01")]
    _seed_plans(repositories, small)
    assert repositories.planning.blocked_by_ready()
    at_small = _measure(client, workspace, planning_reads)

    large = _seed(repositories, template, 50 - len(small), target_date="2028-01-01")
    _seed_plans(repositories, large)
    at_large = _measure(client, workspace, planning_reads)

    larger = _seed(repositories, template, 40, target_date="2029-01-01")
    _seed_plans(repositories, larger)
    at_larger = _measure(client, workspace, planning_reads)

    for size, measured in ((5, at_small), (50, at_large), (90, at_larger)):
        print(f"projects={size} calls={measured.calls} items={measured.items} units={measured.units}")
    kinds = 3
    answered = PAGE + 1 + 2 + PAGE * MILESTONES_PER_PROJECT + 2 * PAGE
    assert at_small.calls == 1 + kinds
    assert at_small.items <= answered
    for measured in (at_large, at_larger):
        assert measured.calls <= 1 + kinds * (1 + PAGE)
        assert measured.items <= answered + kinds * PREFIX_RANGE_ROWS * PAGE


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


def test_a_page_behind_many_filtered_rows_takes_few_reads(
    client: TestClient, workspace: str, repositories: Any, planning_reads: PlanningReads
) -> None:
    """Sixty archived projects ahead of the page are passed in five index reads, not one for every three rows."""
    sign_in(client, MEMBER)
    template = seed_project(client, workspace, name="Template", target_date="2026-05-01")["project_id"]
    _seed(repositories, template, 60, target_date="2026-01-01", archived_at=EPOCH)
    assert repositories.planning.project_order_ready()
    planning_reads.calls = 0

    rows, last_key = repositories.planning.page_projects(
        WORKSPACE, limit=2, start_key=None, keep=lambda row: row.archived_at is None
    )

    assert [row.project_id for row in rows] == [template]
    assert last_key is None
    assert planning_reads.calls == 5


def test_range_and_single_reads_answer_the_same_milestones_and_dependencies(
    client: TestClient, workspace: str, repositories: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """However far the range read gets before its bound, each project answers its own rows and no other's."""
    sign_in(client, MEMBER)
    template = seed_project(client, workspace, name="Template")["project_id"]
    ids = _seed(repositories, template, 12)
    _seed_plans(repositories, ids)
    planning = repositories.planning
    asked = ids[::2]
    single = {
        project_id: planning.list_milestones_of_projects(WORKSPACE, [project_id])[project_id] for project_id in asked
    }
    pairs = {(ids[index], ids[index + 1]) for index in range(11)}

    for rows in (1, 2, 3, 100):
        monkeypatch.setattr("app.common.db.dynamo.planning.PREFIX_RANGE_ROWS", rows)
        relations = planning.list_relations_of_projects(WORKSPACE, asked)
        assert planning.list_milestones_of_projects(WORKSPACE, asked) == single
        assert {(row.project_id, row.target_project_id) for row in relations} == pairs
        assert len(relations) == len(pairs)
    assert all(len(rows) == MILESTONES_PER_PROJECT for rows in single.values())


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


def _strip_order(repositories: Any, project_id: str) -> None:
    """Take `project_order` off one project, as a row saved before the index has it.

    Args:
        repositories: The bundle holding the planning repository.
        project_id: The project to strip.
    """
    repositories.planning._repository.remove_attributes(
        {"workspace_id": WORKSPACE, "planning_key": project_key(project_id)}, [PROJECT_ORDER_ATTRIBUTE]
    )


def test_the_backfill_keeps_a_target_date_edited_after_the_scan(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    """A project moved to a new date between the scan and its stamp keeps the order that edit saved."""
    sign_in(client, MEMBER)
    project_id = seed_project(client, workspace, name="Moved", target_date="2026-05-01")["project_id"]
    _strip_order(repositories, project_id)
    stored = list(repositories.planning._repository.iter_scan())
    edited = client.patch(f"/api/workspaces/{workspace}/projects/{project_id}", json={"target_date": "2026-09-01"})

    tally = run(repositories.planning, stored, dry_run=False)

    assert edited.status_code == 200, edited.text
    row = repositories.planning._get(WORKSPACE, project_key(project_id))
    assert row[PROJECT_ORDER_ATTRIBUTE] == f"0#2026-09-01#{project_id}"
    assert (tally.stamped, tally.skipped, tally.changed, tally.unstamped) == (0, 1, 1, 0)


def test_the_backfill_stamps_a_changed_row_from_its_second_read(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    """A row that changed since the scan and still lacks the right order is stamped in the same run."""
    sign_in(client, MEMBER)
    project_id = seed_project(client, workspace, name="Moved", target_date="2026-05-01")["project_id"]
    row = dict(repositories.planning._get(WORKSPACE, project_key(project_id)))
    _strip_order(repositories, project_id)

    tally = run(repositories.planning, [row | {PROJECT_ORDER_ATTRIBUTE: "1#stale"}], dry_run=False)

    after = repositories.planning._get(WORKSPACE, project_key(project_id))
    assert after[PROJECT_ORDER_ATTRIBUTE] == f"0#2026-05-01#{project_id}"
    assert (tally.stamped, tally.skipped, tally.changed, tally.unstamped) == (1, 0, 1, 0)


def test_the_backfill_skips_a_project_deleted_after_the_scan(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    """A project deleted between the scan and its stamp is not brought back."""
    sign_in(client, MEMBER)
    project_id = seed_project(client, workspace, name="Gone", target_date="2026-05-01")["project_id"]
    _strip_order(repositories, project_id)
    stored = list(repositories.planning._repository.iter_scan())
    repositories.planning._repository.delete({"workspace_id": WORKSPACE, "planning_key": project_key(project_id)})

    tally = run(repositories.planning, stored, dry_run=False)

    assert repositories.planning._get(WORKSPACE, project_key(project_id)) is None
    assert (tally.stamped, tally.skipped, tally.unstamped) == (0, 1, 0)


def test_the_marker_waits_while_a_row_keeps_changing(
    client: TestClient, workspace: str, repositories: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A row that changes under every attempt is reported unstamped, and the list is not switched over."""
    planning = repositories.planning
    marker = {"workspace_id": MIGRATION_PARTITION, "planning_key": PROJECT_ORDER_READY_KEY}
    planning._repository.delete(marker)
    sign_in(client, MEMBER)
    project_id = seed_project(client, workspace, name="Busy", target_date="2026-05-01")["project_id"]
    _strip_order(repositories, project_id)
    monkeypatch.setenv("DYNAMODB_TABLE_PREFIX", "restored-after-the-test")
    monkeypatch.setattr("app.common.db.dynamo.planning.PlanningRepository", lambda: planning)
    monkeypatch.setattr(backfill_project_order_index, "stored_rows", lambda: list(planning._repository.iter_scan()))
    monkeypatch.setattr(backfill_project_order_index, "index_status", lambda _name: "ACTIVE")
    with monkeypatch.context() as busy:
        busy.setattr(planning, "stamp_project_order", lambda _item: None)
        held = backfill_project_order_index.main(["--stage", "test"])
        marked_while_busy = planning._repository.get(marker)

    finished = backfill_project_order_index.main(["--stage", "test"])

    assert (held, marked_while_busy) == (1, None)
    assert finished == 0
    assert planning._repository.get(marker) is not None


def test_the_blocked_by_backfill_writes_missing_rows_and_switches_the_page_onto_them(
    client: TestClient, workspace: str, repositories: Any, planning_reads: PlanningReads
) -> None:
    """Dependencies saved before blocked-by rows still show, and the backfill restores the per-project reads."""
    planning = repositories.planning
    planning._repository.delete({"workspace_id": MIGRATION_PARTITION, "planning_key": BLOCKED_BY_READY_KEY})
    planning._blocked_by_ready = False
    sign_in(client, MEMBER)
    template = seed_project(client, workspace, name="Template", target_date="2020-01-01")["project_id"]
    ids = [template, *_seed(repositories, template, 9, target_date="2027-01-01")]
    _seed_plans(repositories, ids)
    for blocker, blocked in zip(ids, ids[1:], strict=False):
        planning._repository.delete({"workspace_id": WORKSPACE, "planning_key": blocked_by_key(blocker, blocked)})
    orphan = blocked_by_key(ids[-1], ids[0])
    planning._repository.put(
        {
            "workspace_id": WORKSPACE,
            "planning_key": orphan,
            "kind": PROJECT_BLOCKED_BY,
            "relation_id": new_ulid(),
            "project_id": ids[-1],
            "target_project_id": ids[0],
            "created_by": MEMBER,
            "created_at": EPOCH.isoformat(),
        }
    )

    _measure(client, workspace, planning_reads)
    stored = list(planning._repository.iter_scan())
    dry = run_blocked_by(planning, stored, dry_run=True)
    tally = run_blocked_by(planning, stored, dry_run=False)
    again = run_blocked_by(planning, list(planning._repository.iter_scan()), dry_run=False)
    planning.mark_blocked_by_ready()
    page = client.get(f"/api/workspaces/{workspace}/projects", params={"limit": PAGE}).json()["projects"]

    assert (dry.written, dry.removed, tally.written, tally.removed) == (9, 1, 9, 1)
    assert (again.written, again.skipped, again.removed) == (0, 9, 0)
    assert planning._get(WORKSPACE, orphan) is None
    assert page[0]["blocked_by_project_ids"] == []
    assert [row["blocked_by_project_ids"] for row in page[1:]] == [[project_id] for project_id in ids[: PAGE - 1]]


def _dependency(client: TestClient, workspace: str, repositories: Any) -> tuple[ProjectRelation, dict[str, str]]:
    """Link two new projects and name the blocked-by row of the dependency.

    Args:
        client: The planning client, signed in.
        workspace: The workspace to seed.
        repositories: The bundle holding the planning repository.

    Returns:
        The stored dependency and the key of its blocked-by row.
    """
    first = seed_project(client, workspace, name="First", target_date="2026-01-01")["project_id"]
    later = seed_project(client, workspace, name="Later", target_date="2026-12-01")["project_id"]
    relation = repositories.planning.create_project_relation(
        ProjectRelation(
            workspace_id=WORKSPACE,
            planning_key=project_relation_key(first, later),
            relation_id=new_ulid(),
            project_id=first,
            target_project_id=later,
            created_by=MEMBER,
        )
    )
    return relation, {"workspace_id": WORKSPACE, "planning_key": blocked_by_key(first, later)}


def test_the_blocked_by_backfill_does_not_restore_a_dependency_removed_after_the_scan(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    """A dependency deleted between the scan and the write gets no blocked-by row."""
    planning = repositories.planning
    sign_in(client, MEMBER)
    relation, key = _dependency(client, workspace, repositories)
    planning._repository.delete(key)
    stored = list(planning._repository.iter_scan())
    planning.delete_project_relation(relation)

    tally = run_blocked_by(planning, stored, dry_run=False)

    assert planning._repository.get(key) is None
    assert (tally.written, tally.changed) == (0, 1)


def test_the_blocked_by_backfill_keeps_a_dependency_added_after_the_scan(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    """A dependency stored after the scan passed it keeps the blocked-by row that looked orphaned."""
    planning = repositories.planning
    sign_in(client, MEMBER)
    relation, key = _dependency(client, workspace, repositories)
    stored = [row for row in planning._repository.iter_scan() if row["planning_key"] != relation.planning_key]

    tally = run_blocked_by(planning, stored, dry_run=False)

    assert planning._repository.get(key) is not None
    assert (tally.removed, tally.changed) == (0, 1)


def test_the_blocked_by_backfill_scans_again_until_nothing_is_left(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    """A dependency row that goes after its blocked-by row was written is cleaned up by the next pass."""
    planning = repositories.planning
    sign_in(client, MEMBER)
    relation, key = _dependency(client, workspace, repositories)
    planning._repository.delete(key)
    passes: list[int] = []

    def scan() -> list[dict[str, Any]]:
        """The stored rows, with the dependency's own row removed before the second pass."""
        passes.append(1)
        if len(passes) == 2:
            planning.delete(WORKSPACE, relation.planning_key)
        return list(planning._repository.iter_scan())

    tally, settled = settle(planning, scan)

    assert planning._repository.get(key) is None
    assert (len(passes), tally.written, tally.removed, settled) == (3, 1, 1, True)


def test_deleting_a_dependency_removes_its_blocked_by_row(client: TestClient, workspace: str) -> None:
    """A dependency deleted through the route no longer shows on the blocked project's page entry."""
    sign_in(client, MEMBER)
    first = seed_project(client, workspace, name="First", target_date="2026-01-01")["project_id"]
    later = seed_project(client, workspace, name="Later", target_date="2026-12-01")["project_id"]
    linked = client.post(
        f"/api/workspaces/{workspace}/projects/{later}/relations",
        json={"type": "blocks", "target_project_id": first},
    )
    assert linked.status_code in (200, 201), linked.text
    relation_id = linked.json()["relation_id"]

    removed = client.delete(f"/api/workspaces/{workspace}/projects/{first}/relations/{relation_id}")
    page = client.get(f"/api/workspaces/{workspace}/projects", params={"limit": 2}).json()["projects"]

    assert removed.status_code in (200, 204), removed.text
    assert [row["blocked_by_project_ids"] for row in page] == [[], []]
    assert [row["blocking_project_ids"] for row in page] == [[], []]


def _link(repositories: Any, blocker: str, blocked: str) -> None:
    """Store one dependency of `blocker` blocking `blocked`, with its blocked-by row.

    Args:
        repositories: The mocked repositories the rows are written through.
        blocker: The project holding the other up.
        blocked: The project held up.
    """
    repositories.planning.create_project_relation(
        ProjectRelation(
            workspace_id=WORKSPACE,
            planning_key=project_relation_key(blocker, blocked),
            project_id=blocker,
            target_project_id=blocked,
            created_by=MEMBER,
        )
    )


def _ask(client: TestClient, workspace: str, project_id: str, customer_id: str, important: bool = False) -> None:
    """File one customer request for a project through the route.

    Args:
        client: The planning client, signed in.
        workspace: The workspace the project belongs to.
        project_id: The project asked for.
        customer_id: The asking customer.
        important: Whether the request is marked important.
    """
    response = client.post(
        f"/api/workspaces/{workspace}/projects/{project_id}/customer-requests",
        json={"customer_id": customer_id, "important": important},
    )
    assert response.status_code == 201, response.text


def _customer(client: TestClient, workspace: str, name: str) -> str:
    """Create one customer through the route.

    Args:
        client: The planning client, signed in.
        workspace: The workspace the customer belongs to.
        name: The customer's name.

    Returns:
        The new customer's id.
    """
    response = client.post(f"/api/workspaces/{workspace}/customers", json={"name": name})
    assert response.status_code == 201, response.text
    return str(response.json()["customer_id"])


def _measure_filtered(client: TestClient, workspace: str, reads: PlanningReads, **params: Any) -> PlanningReads:
    """Measure one first page of the list under `params`.

    Args:
        client: The planning client, signed in.
        workspace: The workspace listed.
        reads: The running planning read count.
        **params: The filters sent.

    Returns:
        The planning reads the one list call made.
    """
    reads.calls, reads.items, reads.units = 0, 0, 0.0
    response = client.get(f"/api/workspaces/{workspace}/projects", params={"limit": PAGE, **params})
    assert response.status_code == 200, response.text
    return PlanningReads(reads.calls, reads.items, reads.units)


@pytest.mark.parametrize(
    "params",
    [
        {"customer_id": "acme"},
        {"customer_id": "important"},
        {"is_blocked": "true"},
        {"is_blocking": "true"},
        {"is_blocked": "true", "customer_id": "acme"},
    ],
)
def test_a_filtered_page_reads_the_same_whatever_the_workspace_holds(
    client: TestClient,
    workspace: str,
    repositories: Any,
    planning_reads: PlanningReads,
    params: dict[str, str],
) -> None:
    """A customer or dependency filter reads the same at 5 projects as at 50, rather than every project.

    The 45 projects added carry no request and no dependency, so a read that grew
    with the workspace rather than with the projects the filter names would show
    as a difference, and the drained read of every project with its stranded rows
    would far exceed the bound.
    """
    sign_in(client, MEMBER)
    template = seed_project(client, workspace, name="Template", target_date="2020-01-01")["project_id"]
    small = [template, *_seed(repositories, template, PAGE - 1, target_date="2027-01-01")]
    acme = _customer(client, workspace, "Acme")
    _ask(client, workspace, small[1], acme, important=True)
    _ask(client, workspace, small[2], acme)
    _link(repositories, small[1], small[2])
    _link(repositories, small[3], small[2])
    sent = {key: acme if value == "acme" else value for key, value in params.items()}
    assert repositories.planning.blocked_by_ready()
    at_small = _measure_filtered(client, workspace, planning_reads, **sent)

    _seed(repositories, template, 50 - len(small), target_date="2028-01-01")
    at_large = _measure_filtered(client, workspace, planning_reads, **sent)

    print(f"{params}: small={at_small} large={at_large}")
    assert at_large.calls == at_small.calls
    assert at_large.items == at_small.items
    assert at_large.items < 2 * len(small) + 10


def test_a_negative_filter_pages_the_index_rather_than_every_project(
    client: TestClient, workspace: str, repositories: Any, planning_reads: PlanningReads
) -> None:
    """Filters that keep projects with no request or dependency read about one page, not the workspace."""
    sign_in(client, MEMBER)
    template = seed_project(client, workspace, name="Template", target_date="2020-01-01")["project_id"]
    ids = [template, *_seed(repositories, template, 49, target_date="2027-01-01")]
    acme = _customer(client, workspace, "Acme")
    _ask(client, workspace, ids[0], acme)
    _link(repositories, ids[1], ids[2])

    for params in (
        {"is_blocked": "false"},
        {"is_blocking": "false"},
        {"customer_id": "none"},
        {"customer_id_not": acme},
    ):
        measured = _measure_filtered(client, workspace, planning_reads, **params)
        print(f"{params}: {measured}")
        assert measured.items <= 3 * (PAGE + 1) + 4


def test_filtered_pages_answer_what_the_drained_list_answers(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    """Every customer and dependency filter walks the same projects, in the same order, as the drained list."""
    sign_in(client, MEMBER)
    template = seed_project(client, workspace, name="Template", target_date="2026-06-01")["project_id"]
    dated = _seed(repositories, template, 6, target_date="2026-03-01")
    undated = _seed(repositories, template, 4)
    archived = _seed(repositories, template, 2, target_date="2026-01-01", archived_at=EPOCH)
    closed = _seed(repositories, template, 2, target_date="2026-02-01", status="completed")
    elsewhere = _seed(repositories, template, 2, target_date="2026-04-01", team_ids=[OTHER_TEAM])
    acme = _customer(client, workspace, "Acme")
    beta = _customer(client, workspace, "Beta")
    for project_id in (dated[0], undated[1], archived[0], closed[0], elsewhere[0]):
        _ask(client, workspace, project_id, acme)
    _ask(client, workspace, dated[1], beta, important=True)
    _ask(client, workspace, dated[0], beta)
    for blocker, blocked in (
        (dated[0], dated[1]),
        (closed[0], dated[2]),
        (closed[1], undated[0]),
        (dated[3], undated[0]),
        (archived[1], elsewhere[1]),
        (undated[2], closed[1]),
    ):
        _link(repositories, blocker, blocked)
    filters: list[dict[str, Any]] = [
        {"customer_id": acme},
        {"customer_id": [acme, beta]},
        {"customer_id": "important"},
        {"customer_id": "none"},
        {"customer_id_not": acme},
        {"customer_id": acme, "customer_id_not": beta},
        {"is_blocked": "true"},
        {"is_blocked": "false"},
        {"is_blocking": "true"},
        {"is_blocking": "false"},
        {"is_blocked": "false", "is_blocking": "false"},
        {"is_blocked": "true", "customer_id": acme},
        {"is_blocking": "true", "team_id": OTHER_TEAM},
        {"is_blocked": "true", "include_archived": "true"},
        {"customer_id": acme, "include_archived": "true"},
    ]

    paged = [_walk(client, workspace, **params) for params in filters]
    repositories.planning._project_order_ready = False
    repositories.planning._repository.delete(
        {"workspace_id": MIGRATION_PARTITION, "planning_key": PROJECT_ORDER_READY_KEY}
    )
    drained = [_walk(client, workspace, **params) for params in filters]

    assert paged == drained
    assert all(paged[:3]) and paged[6] and paged[8]


def test_a_large_candidate_set_pages_the_index_with_the_same_answer(
    client: TestClient, workspace: str, repositories: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Past the candidate read limit the list pages the index, and a walk answers the same projects."""
    sign_in(client, MEMBER)
    template = seed_project(client, workspace, name="Template", target_date="2026-06-01")["project_id"]
    ids = _seed(repositories, template, 8, target_date="2026-03-01")
    acme = _customer(client, workspace, "Acme")
    for project_id in ids[::2]:
        _ask(client, workspace, project_id, acme)

    by_key = _walk(client, workspace, customer_id=acme)
    monkeypatch.setattr("app.common.project_writes.CANDIDATE_READ_LIMIT", 0)
    by_index = _walk(client, workspace, customer_id=acme)

    assert by_key == by_index == sorted(ids[::2])

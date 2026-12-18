"""A status group of the issue list pages off its sort index, so page 1 is the group's true top.

A list confined to one team's one live status reads that status's sort index for
the updated, created, priority and due sorts. Every page, either way round, must
answer the group exactly as the fully sorted group orders it, ties included,
whatever the page size; and until the status sort backfill writes its marker the
stamped sorts keep the team walk.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

import pytest
from botocore.client import BaseClient
from fastapi.testclient import TestClient

from app.common.db.dynamo.client import table_name
from app.common.db.dynamo.issues import (
    SORT_ORDER_ATTRIBUTES,
    STATUS_CREATED_INDEX,
    STATUS_DUE_INDEX,
    STATUS_PRIORITY_INDEX,
    STATUS_SORT_READY_KEY,
    STATUS_UPDATED_INDEX,
    as_issue,
    sort_order_attributes,
)
from app.common.db.dynamo.planning import MIGRATION_PARTITION
from app.common.db.dynamo.tables import ISSUES
from app.common.issue_group_pages import group_sort_indexed
from app.common.issue_writes import order_issues
from scripts.backfill_project_order_index import ACTIVE
from scripts.backfill_status_sort_indexes import index_statuses, run
from tests.domains.helpers import OWNER, sign_in
from tests.domains.issues.conftest import TEAM, create_issue

SORT_INDEXES: dict[str, str] = {
    "updated_desc": STATUS_UPDATED_INDEX,
    "created_desc": STATUS_CREATED_INDEX,
    "priority_desc": STATUS_PRIORITY_INDEX,
    "due_asc": STATUS_DUE_INDEX,
}

PRIORITIES: tuple[str, ...] = ("urgent", "low", "none", "high", "urgent", "medium", "low", "none", "high", "urgent")

DUES: tuple[str | None, ...] = (
    "2027-03-01",
    None,
    "2027-01-15",
    "2027-03-01",
    None,
    "2027-01-15",
    "2027-02-01",
    None,
    "2027-03-01",
    "2027-01-15",
)

TIED_STAMP = "2026-06-01T12:00:00+00:00"


@dataclass
class IndexReads:
    """The issues table queries one `_count_reads` block made.

    Attributes:
        rows: Every item those queries answered.
        indexes: The index each query read, in order, `None` for the base table.
    """

    rows: int = 0
    indexes: list[str | None] = field(default_factory=lambda: [])


@contextmanager
def _count_reads(monkeypatch: pytest.MonkeyPatch) -> Iterator[IndexReads]:
    """Tally the issues table row queries made inside the block, at the botocore call every read goes through.

    A `Select=COUNT` query reads no rows into the page; it is the first page's total, so it is left out.

    Args:
        monkeypatch: The patcher that owns the wrap and undoes it.

    Yields:
        The tally, filled as the block reads.
    """
    reads = IndexReads()
    issues_table = table_name(ISSUES)
    original = BaseClient._make_api_call  # pyright: ignore[reportPrivateUsage]

    def counted(self: BaseClient, operation_name: str, api_params: dict[str, Any]) -> Any:
        """Make the call, and tally a query on the issues table."""
        response = original(self, operation_name, api_params)
        if (
            operation_name == "Query"
            and api_params.get("TableName") == issues_table
            and api_params.get("Select") != "COUNT"
        ):
            reads.rows += len(response.get("Items", []))
            reads.indexes.append(api_params.get("IndexName"))
        return response

    with monkeypatch.context() as patch:
        patch.setattr(BaseClient, "_make_api_call", counted)
        yield reads


def _seed(client: TestClient, workspace: str, status_id: str, count: int) -> None:
    """Create `count` issues in one status of `TEAM`, with mixed priorities and due dates, some undated.

    Args:
        client: The issues client, signed in.
        workspace: The workspace the issues go in.
        status_id: The live status every issue is created in.
        count: How many issues to create.
    """
    for n in range(count):
        payload: dict[str, Any] = {
            "title": f"Group {n}",
            "status_id": status_id,
            "priority": PRIORITIES[n % len(PRIORITIES)],
        }
        due = DUES[n % len(DUES)]
        if due is not None:
            payload["due_date"] = due
        create_issue(client, workspace, **payload)


def _tie_stamps(repositories: Any) -> None:
    """Give every stored issue the same created and updated stamp, restamping its sort keys to match.

    Args:
        repositories: The test's repositories.
    """
    store = repositories.issues._repository
    for item in list(store.iter_scan()):
        if not item.get("issue_id"):
            continue
        tied = {**item, "created_at": TIED_STAMP, "updated_at": TIED_STAMP}
        store.put({**tied, **sort_order_attributes(as_issue(tied))})


def _expected(repositories: Any, status_id: str, sort: str, *, reverse: bool, priority: str | None) -> list[str]:
    """The group's issue ids fully sorted in memory, as the list's own ordering defines the sort.

    Args:
        repositories: The test's repositories.
        status_id: The status whose group is sorted.
        sort: The list sort.
        reverse: Whether the sort is turned around.
        priority: The one priority the list keeps, or `None` for every issue.

    Returns:
        The ids in order.
    """
    rows = [
        as_issue(item)
        for item in repositories.issues._repository.iter_scan()
        if item.get("issue_id") and item.get("team_id") == TEAM and item.get("status_id") == status_id
    ]
    kept = [issue for issue in rows if priority is None or issue.priority == priority]
    return [issue.issue_id for issue in order_issues(kept, sort, reverse=reverse)]


def _pages(client: TestClient, workspace: str, page_size: int, **params: Any) -> list[list[str]]:
    """Every page the list answers at `page_size`, failing on a repeat.

    Args:
        client: The issues client, signed in.
        workspace: The workspace listed.
        page_size: The page size asked for.
        **params: The list's filters and sort.

    Returns:
        The ids each page answered, page by page.
    """
    pages: list[list[str]] = []
    cursor = None
    for _ in range(100):
        query: dict[str, Any] = {"limit": page_size, **params}
        if cursor:
            query["cursor"] = cursor
        response = client.get(f"/api/workspaces/{workspace}/issues", params=query)
        assert response.status_code == 200, response.text
        body = response.json()
        pages.append([row["id"] for row in body["issues"]])
        cursor = body["next_cursor"]
        if not cursor:
            break
    assert cursor is None
    flat = [issue_id for page in pages for issue_id in page]
    assert len(flat) == len(set(flat))
    return pages


def _forget_marker(repositories: Any) -> None:
    """Drop the status sort marker so the stamped sorts fall back to the team walk.

    Args:
        repositories: The test's repositories.
    """
    repositories.planning._repository.delete(
        {"workspace_id": MIGRATION_PARTITION, "planning_key": STATUS_SORT_READY_KEY}
    )
    repositories.issues._status_sort_ready = False


@pytest.mark.parametrize("sort", sorted(SORT_INDEXES))
@pytest.mark.parametrize("reverse", [False, True], ids=["forward", "reverse"])
@pytest.mark.parametrize("tied", [False, True], ids=["distinct", "tied"])
@pytest.mark.parametrize("priority", [None, "urgent"], ids=["all", "filtered"])
def test_every_page_of_a_status_group_is_the_fully_sorted_group_in_order(
    client: TestClient,
    workspace: str,
    statuses: Any,
    repositories: Any,
    sort: str,
    reverse: bool,
    tied: bool,
    priority: str | None,
) -> None:
    """Paged at 1, 3 and 4, a group answers exactly the fully sorted group, ties and filters included."""
    sign_in(client, OWNER)
    status_id = statuses["unstarted"].status_id
    _seed(client, workspace, status_id, 11)
    create_issue(client, workspace, title="Elsewhere", status_id=statuses["started"].status_id)
    if tied:
        _tie_stamps(repositories)
    params: dict[str, Any] = {"team_id": TEAM, "status_id": status_id, "sort": sort, "reverse": reverse}
    if priority is not None:
        params["priority"] = priority
    expected = _expected(repositories, status_id, sort, reverse=reverse, priority=priority)

    for page_size in (1, 3, 4):
        pages = _pages(client, workspace, page_size, **params)
        assert [issue_id for page in pages for issue_id in page] == expected
        assert pages[0] == expected[:page_size]
    assert len(expected) == (11 if priority is None else 4)


@pytest.mark.parametrize("sort", sorted(SORT_INDEXES))
def test_page_one_reads_the_sort_index_and_about_one_page_whatever_the_group_holds(
    client: TestClient,
    workspace: str,
    statuses: Any,
    repositories: Any,
    monkeypatch: pytest.MonkeyPatch,
    sort: str,
) -> None:
    """A first page of five reads only the sort's own index, a handful of rows, and is the group's top five."""
    sign_in(client, OWNER)
    status_id = statuses["unstarted"].status_id
    _seed(client, workspace, status_id, 30)
    expected = _expected(repositories, status_id, sort, reverse=False, priority=None)

    with _count_reads(monkeypatch) as reads:
        response = client.get(
            f"/api/workspaces/{workspace}/issues",
            params={"team_id": TEAM, "status_id": status_id, "sort": sort, "limit": 5},
        )

    assert response.status_code == 200, response.text
    assert [row["id"] for row in response.json()["issues"]] == expected[:5]
    assert reads.indexes
    assert set(reads.indexes) == {SORT_INDEXES[sort]}
    assert reads.rows <= 2 * 6, reads
    assert group_sort_indexed(sort)


@pytest.mark.parametrize("sort", ["created_desc", "priority_desc", "due_asc"])
def test_a_stamped_sort_keeps_the_walk_until_the_marker_exists_and_answers_alike(
    client: TestClient,
    workspace: str,
    statuses: Any,
    repositories: Any,
    monkeypatch: pytest.MonkeyPatch,
    sort: str,
) -> None:
    """Without the marker the group never reads its stamped index, and both paths answer the same pages."""
    sign_in(client, OWNER)
    status_id = statuses["unstarted"].status_id
    _seed(client, workspace, status_id, 7)
    params: dict[str, Any] = {"team_id": TEAM, "status_id": status_id, "sort": sort}
    indexed = _pages(client, workspace, 3, **params)

    _forget_marker(repositories)
    with _count_reads(monkeypatch) as reads:
        walked = _pages(client, workspace, 3, **params)

    assert SORT_INDEXES[sort] not in reads.indexes
    assert [issue_id for page in walked for issue_id in page] == [issue_id for page in indexed for issue_id in page]


def test_a_list_spanning_more_than_one_status_keeps_the_walk(
    client: TestClient, workspace: str, statuses: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two statuses, or one status across every team, are not a group and read no status sort index."""
    sign_in(client, OWNER)
    unstarted = statuses["unstarted"].status_id
    _seed(client, workspace, unstarted, 3)

    with _count_reads(monkeypatch) as reads:
        two = client.get(
            f"/api/workspaces/{workspace}/issues",
            params={"team_id": TEAM, "status_id": [unstarted, statuses["started"].status_id], "sort": "created_desc"},
        )
        every_team = client.get(
            f"/api/workspaces/{workspace}/issues", params={"status_id": unstarted, "sort": "created_desc"}
        )

    assert two.status_code == every_team.status_code == 200
    assert len(two.json()["issues"]) == len(every_team.json()["issues"]) == 3
    assert STATUS_CREATED_INDEX not in reads.indexes


def test_a_sort_with_no_status_index_is_reported_unindexed() -> None:
    """Only the four indexed sorts claim a true top N; any other sorts within what was loaded."""
    assert all(group_sort_indexed(sort) for sort in SORT_INDEXES)
    assert not group_sort_indexed("estimate_desc")
    assert not group_sort_indexed("manual")


def test_the_backfill_stamps_once_and_switches_only_when_every_index_is_active(
    client: TestClient, workspace: str, statuses: Any, repositories: Any
) -> None:
    """A dry run or a building index never switches the list; an active run switches once, then writes nothing."""
    sign_in(client, OWNER)
    _seed(client, workspace, statuses["unstarted"].status_id, 3)
    store = repositories.issues._repository
    for item in list(store.iter_scan()):
        if item.get("issue_id"):
            store.put({key: value for key, value in item.items() if key not in SORT_ORDER_ATTRIBUTES})
    _forget_marker(repositories)
    active = dict.fromkeys((STATUS_CREATED_INDEX, STATUS_PRIORITY_INDEX, STATUS_DUE_INDEX), ACTIVE)
    building = {**active, STATUS_DUE_INDEX: "CREATING"}

    dry = run(repositories.issues, list(store.iter_scan()), active, dry_run=True)
    assert (dry.rows, dry.stamped, dry.current, dry.switched) == (3, 3, 0, False)
    assert not repositories.issues.status_sort_ready()

    unready = run(repositories.issues, list(store.iter_scan()), building, dry_run=False)
    repositories.issues._status_sort_ready = False
    assert (unready.stamped, unready.switched) == (3, False)
    assert not repositories.issues.status_sort_ready()

    first = run(repositories.issues, list(store.iter_scan()), active, dry_run=False)
    again = run(repositories.issues, list(store.iter_scan()), active, dry_run=False)
    repositories.issues._status_sort_ready = False
    assert (first.stamped, first.current, first.switched) == (0, 3, True)
    assert (again.stamped, again.current, again.switched) == (0, 3, True)
    assert repositories.issues.status_sort_ready()
    for item in store.iter_scan():
        if item.get("issue_id"):
            assert all(item.get(name) == value for name, value in sort_order_attributes(as_issue(item)).items())


def test_the_backfill_leaves_a_row_written_since_its_scan_and_withholds_the_marker(
    client: TestClient, workspace: str, statuses: Any, repositories: Any
) -> None:
    """A row whose revision moved after the scan is a conflict: left unstamped, and the marker waits."""
    sign_in(client, OWNER)
    _seed(client, workspace, statuses["unstarted"].status_id, 1)
    store = repositories.issues._repository
    (stored,) = [item for item in store.iter_scan() if item.get("issue_id")]
    stale = {key: value for key, value in stored.items() if key not in SORT_ORDER_ATTRIBUTES}
    store.put({**stale, "revision": int(stored.get("revision") or 0) + 1})
    _forget_marker(repositories)
    active = dict.fromkeys((STATUS_CREATED_INDEX, STATUS_PRIORITY_INDEX, STATUS_DUE_INDEX), ACTIVE)

    outcome = run(repositories.issues, [stale], active, dry_run=False)

    assert (outcome.conflicts, outcome.stamped, outcome.switched) == (1, 0, False)
    assert not repositories.issues.status_sort_ready()


def test_the_backfill_reads_every_status_sort_index_off_the_issues_table(repositories: Any) -> None:
    """The status check finds all three status sort indexes on the issues table, active in a fresh environment."""
    assert index_statuses() == dict.fromkeys((STATUS_CREATED_INDEX, STATUS_PRIORITY_INDEX, STATUS_DUE_INDEX), ACTIVE)

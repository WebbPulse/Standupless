"""The initiative list reads only the rows its page answers, whatever the workspace holds.

A page is read off `workspace_id-initiative_order-index`, its subtrees through
`parent_initiative_id-workspace_id-index`, and its projects through membership
rows, so the number of DynamoDB requests one page makes stays the same as the
workspace grows. Until the initiative backfill writes its marker the list keeps
its whole-workspace read, and both paths answer the same rows.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from boto3.dynamodb.conditions import Key
from fastapi.testclient import TestClient
from webbpulse.dynamodb import new_ulid
from webbpulse.testing import DynamoDBReads, count_dynamodb_reads

from app.common.db.dynamo.planning import (
    INITIATIVE_ORDER_ATTRIBUTE,
    INITIATIVE_ORDER_READY_KEY,
    MIGRATION_PARTITION,
    as_initiative_item,
    as_project_item,
    initiative_key,
    initiative_member_prefix,
    project_key,
)
from scripts.backfill_initiative_order_index import run
from tests.domains.helpers import ADMIN, MEMBER, add_team_member, sign_in
from tests.domains.planning.conftest import OTHER_TEAM, TEAM, WORKSPACE, seed_project

PAGE = 5

EPOCH = datetime(2021, 1, 1, tzinfo=UTC)


def _base(workspace: str) -> str:
    """The workspace's initiatives collection."""
    return f"/api/workspaces/{workspace}/initiatives"


def _create(client: TestClient, workspace: str, **payload: Any) -> "dict[str, Any]":
    """Create one initiative through the route, failing loudly on a refusal."""
    body: "dict[str, Any]" = {"name": "Expand to Europe"}
    body.update(payload)
    response = client.post(_base(workspace), json=body)
    assert response.status_code == 201, response.text
    return response.json()


def _add(client: TestClient, workspace: str, initiative_id: str, project_id: str) -> None:
    """Put a project in an initiative, failing loudly on a refusal."""
    response = client.put(f"{_base(workspace)}/{initiative_id}/projects/{project_id}")
    assert response.status_code == 200, response.text


def _grow(
    client: TestClient,
    workspace: str,
    repositories: Any,
    initiatives: int,
    projects_each: int,
    target_date: str = "2027-01-01",
) -> None:
    """Write `initiatives` copies of an initiative, each holding `projects_each` copies of a project.

    The rows are written through the repository the way the routes store them,
    membership rows included, so a large workspace seeds quickly.

    Args:
        client: The planning client, signed in.
        workspace: The workspace to grow.
        repositories: The mocked repositories.
        initiatives: How many initiatives to add.
        projects_each: How many projects each new initiative holds.
        target_date: The target date every new initiative takes.
    """
    planning = repositories.planning
    template = planning.get_initiative(WORKSPACE, _create(client, workspace, name="Template")["initiative_id"])
    project = planning.get_project(WORKSPACE, seed_project(client, workspace, name="Template")["project_id"])
    assert template is not None
    assert project is not None
    rows: list[dict[str, Any]] = []
    for index in range(initiatives):
        initiative_id = new_ulid(EPOCH + timedelta(milliseconds=index))
        update = {"initiative_id": initiative_id, "planning_key": initiative_key(initiative_id), "name": f"I{index}"}
        rows.append(as_initiative_item(template.model_copy(update=update | {"target_date": target_date})))
        for _ in range(projects_each):
            project_id = new_ulid()
            copy = {
                "project_id": project_id,
                "planning_key": project_key(project_id),
                "initiative_ids": [initiative_id],
            }
            rows.append(as_project_item(project.model_copy(update=copy)))
            planning.record_initiative_memberships(WORKSPACE, project_id, [initiative_id])
    planning._repository.put_many(rows)


def _measure_first_page(client: TestClient, workspace: str) -> tuple[DynamoDBReads, "dict[str, Any]"]:
    """Read the first page of the list twice and count the DynamoDB reads of the second.

    The first read is left out so the one-off reads a fresh process makes, such
    as the readiness marker, are left out of every size alike.

    Returns:
        The second read's DynamoDB requests and its response body.
    """
    client.get(_base(workspace), params={"limit": PAGE})
    with count_dynamodb_reads() as reads:
        response = client.get(_base(workspace), params={"limit": PAGE})
    assert response.status_code == 200, response.text
    return reads, response.json()


def _forget_backfill(repositories: Any) -> None:
    """Drop the initiative backfill marker so the list falls back to its whole-workspace read."""
    repositories.planning._repository.delete(
        {"workspace_id": MIGRATION_PARTITION, "planning_key": INITIATIVE_ORDER_READY_KEY}
    )
    repositories.planning._initiative_order_ready = False


def test_a_page_reads_the_same_whatever_the_workspace_holds(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    """A page of five makes as many reads at 6 initiatives and 6 projects as at 126 and 252."""
    sign_in(client, MEMBER)
    _grow(client, workspace, repositories, 5, 1, target_date="2028-01-01")
    small, small_body = _measure_first_page(client, workspace)

    _grow(client, workspace, repositories, 120, 2)
    large, large_body = _measure_first_page(client, workspace)

    assert len(small_body["initiatives"]) == len(large_body["initiatives"]) == PAGE
    assert large_body["next_cursor"]
    assert [row["project_count"] for row in large_body["initiatives"]] == [2] * PAGE
    large.assert_no_growth_over(small)
    assert large.total == small.total, (small.snapshot(), large.snapshot())


def test_the_read_before_the_backfill_grows_with_the_workspace(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    """Without the marker the list reads every initiative and project, so a larger workspace costs more requests."""
    _forget_backfill(repositories)
    sign_in(client, MEMBER)
    _grow(client, workspace, repositories, 5, 1)
    small, _ = _measure_first_page(client, workspace)

    _grow(client, workspace, repositories, 120, 2)
    large, _ = _measure_first_page(client, workspace)

    assert large.total > small.total, (small.snapshot(), large.snapshot())


def _walk(client: TestClient, workspace: str, **params: Any) -> list["dict[str, Any]"]:
    """Every initiative the list answers, two to a page, failing on a repeat.

    Args:
        client: The planning client, signed in.
        workspace: The workspace listed.
        **params: The list's filters.

    Returns:
        The initiatives in the order the pages answered them.
    """
    rows: list[dict[str, Any]] = []
    cursor: str | None = None
    while True:
        query = {"limit": 2, **params} | ({"cursor": cursor} if cursor else {})
        response = client.get(_base(workspace), params=query)
        assert response.status_code == 200, response.text
        page = response.json()
        rows.extend(page["initiatives"])
        cursor = page["next_cursor"]
        if not cursor:
            break
    ids = [row["initiative_id"] for row in rows]
    assert len(ids) == len(set(ids)), ids
    return rows


FILTERS: list["dict[str, str]"] = [
    {},
    {"status": "active"},
    {"status": "planned"},
    {"team": TEAM},
    {"team": OTHER_TEAM},
    {"team": "none"},
]


def _walk_every_filter(client: TestClient, workspace: str) -> "dict[tuple[str, int], list[dict[str, Any]]]":
    """Walk the list under every filter as a team member and as an admin outside the private team.

    Args:
        client: The planning client.
        workspace: The workspace listed.

    Returns:
        Each walk's initiatives, keyed by the caller and the filter's position in `FILTERS`.
    """
    walks: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for caller in (MEMBER, ADMIN):
        sign_in(client, caller)
        for index, filters in enumerate(FILTERS):
            walks[(caller, index)] = _walk(client, workspace, **filters)
    return walks


def test_the_keyed_pages_answer_what_the_whole_workspace_read_answers(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    """Every filter, walked page by page, answers the same bodies as before the backfill, hidden rules included."""
    add_team_member(repositories, WORKSPACE, TEAM, MEMBER, "member")
    sign_in(client, MEMBER)
    root = _create(client, workspace, name="Root", target_date="2026-06-01", status="active")["initiative_id"]
    secret = _create(client, workspace, name="Secret", team_id=TEAM, parent_initiative_id=root)["initiative_id"]
    leaf = _create(client, workspace, name="Leaf", parent_initiative_id=secret, target_date="2026-02-01")[
        "initiative_id"
    ]
    other = _create(client, workspace, name="Other", team_id=OTHER_TEAM, target_date="2026-02-01")["initiative_id"]
    for month in range(1, 4):
        _create(client, workspace, name=f"M{month}", target_date=f"2026-0{month}-15", status="active")
    _create(client, workspace, name="Undated")
    shared = seed_project(client, workspace, name="Shared", team_id=OTHER_TEAM, health="on_track")["project_id"]
    nested = seed_project(client, workspace, name="Nested", team_id=OTHER_TEAM, health="off_track")["project_id"]
    private = seed_project(client, workspace, name="Private", team_id=TEAM)["project_id"]
    _add(client, workspace, root, shared)
    _add(client, workspace, other, shared)
    _add(client, workspace, leaf, nested)
    _add(client, workspace, secret, private)
    repositories.memberships.set_team_private(WORKSPACE, TEAM, True)

    keyed = _walk_every_filter(client, workspace)
    _forget_backfill(repositories)
    whole = _walk_every_filter(client, workspace)

    assert keyed == whole
    member_root = next(row for row in keyed[(MEMBER, 0)] if row["initiative_id"] == root)
    admin_root = next(row for row in keyed[(ADMIN, 0)] if row["initiative_id"] == root)
    admin_leaf = next(row for row in keyed[(ADMIN, 0)] if row["initiative_id"] == leaf)
    assert member_root["sub_initiative_ids"] == [secret]
    assert sorted(member_root["rollup_project_ids"]) == sorted([shared, nested, private])
    assert admin_root["sub_initiative_ids"] == []
    assert sorted(admin_root["rollup_project_ids"]) == sorted([shared, nested])
    assert admin_leaf["parent_initiative_id"] is None
    assert [row["initiative_id"] for row in admin_leaf["ancestors"]] == [root]
    assert secret not in {row["initiative_id"] for row in keyed[(ADMIN, 0)]}


def test_a_project_that_leaves_an_initiative_drops_out_of_its_rollup(client: TestClient, workspace: str) -> None:
    """The membership row a project leaves behind is checked against the project and ignored."""
    sign_in(client, MEMBER)
    first = _create(client, workspace, name="First")["initiative_id"]
    second = _create(client, workspace, name="Second")["initiative_id"]
    project_id = seed_project(client, workspace, name="Mover")["project_id"]
    _add(client, workspace, first, project_id)
    moved = client.patch(f"/api/workspaces/{workspace}/projects/{project_id}", json={"initiative_id": second})
    assert moved.status_code == 200, moved.text

    listed = {row["initiative_id"]: row for row in _walk(client, workspace)}

    assert listed[first]["project_ids"] == []
    assert listed[second]["project_ids"] == [project_id]


def test_a_foreign_cursor_starts_from_the_first_page(client: TestClient, workspace: str) -> None:
    """A cursor minted for another filter answers the first page rather than an error."""
    sign_in(client, MEMBER)
    for month in range(1, 4):
        _create(client, workspace, name=f"M{month}", target_date=f"2026-0{month}-01", status="active")
    active_cursor = client.get(_base(workspace), params={"limit": 1, "status": "active"}).json()["next_cursor"]
    assert active_cursor

    page = client.get(_base(workspace), params={"limit": 1, "cursor": active_cursor})

    assert page.status_code == 200, page.text
    assert [row["name"] for row in page.json()["initiatives"]] == ["M1"]


def test_the_backfill_stamps_old_rows_writes_memberships_and_switches_the_list(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    """Rows saved before the indexes gain `initiative_order` and membership rows once, and the list finds them all."""
    _forget_backfill(repositories)
    sign_in(client, MEMBER)
    ids = [
        _create(client, workspace, name=f"M{month}", target_date=f"2026-0{month}-01")["initiative_id"]
        for month in range(1, 4)
    ]
    project_id = seed_project(client, workspace, name="Shared")["project_id"]
    for initiative_id in ids[:2]:
        _add(client, workspace, initiative_id, project_id)
    store = repositories.planning._repository
    for initiative_id in ids:
        store.remove_attributes(
            {"workspace_id": WORKSPACE, "planning_key": initiative_key(initiative_id)}, [INITIATIVE_ORDER_ATTRIBUTE]
        )
        members = Key("workspace_id").eq(WORKSPACE) & Key("planning_key").begins_with(
            initiative_member_prefix(initiative_id)
        )
        for item in store.iter_query(members):
            store.delete({"workspace_id": WORKSPACE, "planning_key": item["planning_key"]})
    stored = list(store.iter_scan())

    dry = run(repositories.planning, stored, dry_run=True)
    tally = run(repositories.planning, stored, dry_run=False)
    again = run(repositories.planning, list(store.iter_scan()), dry_run=False)
    repositories.planning.mark_initiative_order_ready()
    listed = _walk(client, workspace)

    assert (dry.stamped, tally.stamped, again.stamped) == (3, 3, 0)
    assert (dry.memberships, tally.memberships, again.memberships) == (2, 2, 0)
    assert again.skipped == 3
    assert [row["initiative_id"] for row in listed] == ids
    assert [row["project_ids"] for row in listed] == [[project_id], [project_id], []]


def test_the_backfill_keeps_an_initiative_edited_after_the_scan(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    """An initiative moved to a new date between the scan and its stamp keeps the order that edit saved."""
    sign_in(client, MEMBER)
    initiative_id = _create(client, workspace, name="Moved", target_date="2026-05-01")["initiative_id"]
    store = repositories.planning._repository
    key = {"workspace_id": WORKSPACE, "planning_key": initiative_key(initiative_id)}
    scanned = store.get(key)[INITIATIVE_ORDER_ATTRIBUTE]
    store.remove_attributes(key, [INITIATIVE_ORDER_ATTRIBUTE])
    stored = list(store.iter_scan())
    edited = client.patch(
        f"/api/workspaces/{workspace}/initiatives/{initiative_id}", json={"target_date": "2026-09-01"}
    )
    saved = store.get(key)[INITIATIVE_ORDER_ATTRIBUTE]

    tally = run(repositories.planning, stored, dry_run=False)

    assert edited.status_code == 200, edited.text
    assert saved != scanned
    assert store.get(key)[INITIATIVE_ORDER_ATTRIBUTE] == saved
    assert (tally.stamped, tally.changed, tally.unstamped) == (0, 1, 0)

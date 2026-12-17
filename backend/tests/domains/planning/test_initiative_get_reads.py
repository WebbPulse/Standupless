"""One initiative and its progress graph read only that initiative's branches, whatever the workspace holds.

Once the initiative backfill has written its marker, the single-initiative read
and the progress graph read the initiative's ancestors by key, its subtree
through `parent_initiative_id-workspace_id-index` and its projects through
membership rows, so the DynamoDB requests they make stay the same as the
workspace grows. Before the marker both keep the whole-workspace read, and both
paths answer the same bodies.
"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient
from webbpulse.dynamodb import new_ulid
from webbpulse.testing import DynamoDBReads, count_dynamodb_reads

from app.common.db.dynamo.planning import (
    INITIATIVE_ORDER_READY_KEY,
    MIGRATION_PARTITION,
    as_initiative_item,
    as_project_item,
    initiative_key,
    project_key,
)
from tests.domains.helpers import ADMIN, MEMBER, add_team_member, sign_in
from tests.domains.planning.conftest import OTHER_TEAM, TEAM, WORKSPACE, seed_issue, seed_project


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


def _forget_backfill(repositories: Any) -> None:
    """Drop the initiative backfill marker so the reads fall back to the whole workspace."""
    repositories.planning._repository.delete(
        {"workspace_id": MIGRATION_PARTITION, "planning_key": INITIATIVE_ORDER_READY_KEY}
    )
    repositories.planning._initiative_order_ready = False


def _grow(repositories: Any, template_id: str, project_id: str, initiatives: int) -> None:
    """Write `initiatives` unrelated copies of an initiative, each holding two copies of a project.

    The rows are written through the repository the way the routes store them,
    membership rows included, so a large workspace seeds quickly.

    Args:
        repositories: The mocked repositories.
        template_id: The initiative copied.
        project_id: The project copied.
        initiatives: How many initiatives to add.
    """
    planning = repositories.planning
    template = planning.get_initiative(WORKSPACE, template_id)
    project = planning.get_project(WORKSPACE, project_id)
    assert template is not None
    assert project is not None
    rows: list[dict[str, Any]] = []
    for index in range(initiatives):
        initiative_id = new_ulid()
        copy = {
            "initiative_id": initiative_id,
            "planning_key": initiative_key(initiative_id),
            "name": f"I{index}",
            "parent_initiative_id": None,
        }
        rows.append(as_initiative_item(template.model_copy(update=copy)))
        for _ in range(2):
            copied_id = new_ulid()
            update = {
                "project_id": copied_id,
                "planning_key": project_key(copied_id),
                "initiative_ids": [initiative_id],
            }
            rows.append(as_project_item(project.model_copy(update=update)))
            planning.record_initiative_memberships(WORKSPACE, copied_id, [initiative_id])
    planning._repository.put_many(rows)


def _measure(client: TestClient, path: str) -> tuple[DynamoDBReads, "dict[str, Any]"]:
    """Read one path twice and count the DynamoDB reads of the second.

    The first read is left out so the one-off reads a fresh process makes, such
    as the readiness marker, are left out of every size alike.

    Args:
        client: The planning client, signed in.
        path: The route read.

    Returns:
        The second read's DynamoDB requests and its response body.
    """
    client.get(path)
    with count_dynamodb_reads() as reads:
        response = client.get(path)
    assert response.status_code == 200, response.text
    return reads, response.json()


def _seed_measured(client: TestClient, issues_client: TestClient, workspace: str) -> tuple[str, str, str]:
    """An initiative with a sub-initiative, a project under each and an issue in each project.

    Returns:
        The initiative's id, its sub-initiative's id and the sub-initiative's project id.
    """
    sign_in(client, MEMBER)
    sign_in(issues_client, MEMBER)
    root = _create(client, workspace, name="Root", target_date="2026-01-01")["initiative_id"]
    child = _create(client, workspace, name="Child", parent_initiative_id=root)["initiative_id"]
    own = seed_project(client, workspace, name="Own")["project_id"]
    nested = seed_project(client, workspace, name="Nested")["project_id"]
    _add(client, workspace, root, own)
    _add(client, workspace, child, nested)
    seed_issue(issues_client, workspace, project_id=own, title="Own work")
    seed_issue(issues_client, workspace, project_id=nested, title="Nested work")
    return root, child, nested


def _reads_at_6_and_126(
    client: TestClient, issues_client: TestClient, workspace: str, repositories: Any, suffix: str
) -> tuple[DynamoDBReads, DynamoDBReads, "dict[str, Any]", "dict[str, Any]"]:
    """Measure one read of the root initiative at 6 initiatives and again at 126.

    Args:
        client: The planning client.
        issues_client: The issues client, for seeding.
        workspace: The workspace read.
        repositories: The mocked repositories.
        suffix: What follows the initiative's path, empty for the initiative itself.

    Returns:
        The small and large reads and their response bodies.
    """
    root, child, nested = _seed_measured(client, issues_client, workspace)
    path = f"{_base(workspace)}/{root}{suffix}"
    _grow(repositories, child, nested, 4)
    small, small_body = _measure(client, path)
    _grow(repositories, child, nested, 120)
    large, large_body = _measure(client, path)
    assert len(repositories.planning.list_initiatives(WORKSPACE)) == 126
    return small, large, small_body, large_body


def test_one_initiative_reads_the_same_whatever_the_workspace_holds(
    client: TestClient, issues_client: TestClient, workspace: str, repositories: Any
) -> None:
    """Reading one initiative makes as many requests at 6 initiatives as at 126."""
    small, large, small_body, large_body = _reads_at_6_and_126(client, issues_client, workspace, repositories, "")

    assert small_body == large_body
    assert len(large_body["rollup_project_ids"]) == 2
    large.assert_no_growth_over(small)
    assert large.total == small.total, (small.snapshot(), large.snapshot())


def test_one_progress_graph_reads_the_same_whatever_the_workspace_holds(
    client: TestClient, issues_client: TestClient, workspace: str, repositories: Any
) -> None:
    """Reading one initiative's progress makes as many requests at 6 initiatives as at 126."""
    small, large, small_body, large_body = _reads_at_6_and_126(
        client, issues_client, workspace, repositories, "/progress"
    )

    assert small_body == large_body
    assert large_body["days"][-1]["scope"] == 2
    large.assert_no_growth_over(small)
    assert large.total == small.total, (small.snapshot(), large.snapshot())


def test_the_reads_before_the_backfill_grow_with_the_workspace(
    client: TestClient, issues_client: TestClient, workspace: str, repositories: Any
) -> None:
    """Without the marker one initiative's read takes in every initiative and project, so it costs more."""
    _forget_backfill(repositories)
    small, large, _, _ = _reads_at_6_and_126(client, issues_client, workspace, repositories, "")

    assert large.total > small.total, (small.snapshot(), large.snapshot())


def _read_every_initiative(
    client: TestClient, workspace: str, initiative_ids: list[str]
) -> "dict[tuple[str, str, str], tuple[int, Any]]":
    """Read each initiative and its progress as a team member and as an admin outside the private team.

    Args:
        client: The planning client.
        workspace: The workspace read.
        initiative_ids: The initiatives read.

    Returns:
        Each read's status code and body, keyed by the caller, the initiative and the route; a
        refusal's body is left out, because it carries a fresh request id.
    """
    reads: dict[tuple[str, str, str], tuple[int, Any]] = {}
    for caller in (MEMBER, ADMIN):
        sign_in(client, caller)
        for initiative_id in initiative_ids:
            for suffix in ("", "/progress"):
                response = client.get(f"{_base(workspace)}/{initiative_id}{suffix}")
                body = response.json() if response.status_code == 200 else None
                reads[(caller, initiative_id, suffix)] = (response.status_code, body)
    return reads


def test_the_keyed_reads_answer_what_the_whole_workspace_read_answers(
    client: TestClient, issues_client: TestClient, workspace: str, repositories: Any
) -> None:
    """Every initiative and its progress read the same before and after the backfill, hidden rules included."""
    add_team_member(repositories, WORKSPACE, TEAM, MEMBER, "member")
    sign_in(client, MEMBER)
    sign_in(issues_client, MEMBER)
    root = _create(client, workspace, name="Root", target_date="2026-06-01", status="active")["initiative_id"]
    secret = _create(client, workspace, name="Secret", team_id=TEAM, parent_initiative_id=root)["initiative_id"]
    leaf = _create(client, workspace, name="Leaf", parent_initiative_id=secret, target_date="2026-02-01")[
        "initiative_id"
    ]
    other = _create(client, workspace, name="Other", team_id=OTHER_TEAM, target_date="2026-02-01")["initiative_id"]
    sibling = _create(client, workspace, name="Sibling", parent_initiative_id=root)["initiative_id"]
    shared = seed_project(client, workspace, name="Shared", team_id=OTHER_TEAM, health="on_track")["project_id"]
    nested = seed_project(client, workspace, name="Nested", team_id=OTHER_TEAM, health="off_track")["project_id"]
    private = seed_project(client, workspace, name="Private", team_id=TEAM)["project_id"]
    _add(client, workspace, root, shared)
    _add(client, workspace, other, shared)
    _add(client, workspace, leaf, nested)
    _add(client, workspace, secret, private)
    seed_issue(issues_client, workspace, team_id=OTHER_TEAM, project_id=shared, title="Shared work")
    seed_issue(issues_client, workspace, team_id=OTHER_TEAM, project_id=nested, title="Nested work")
    seed_issue(issues_client, workspace, project_id=private, title="Private work")
    repositories.memberships.set_team_private(WORKSPACE, TEAM, True)
    ids = [root, secret, leaf, other, sibling]

    keyed = _read_every_initiative(client, workspace, ids)
    _forget_backfill(repositories)
    whole = _read_every_initiative(client, workspace, ids)

    assert keyed == whole
    member_root = keyed[(MEMBER, root, "")][1]
    admin_root = keyed[(ADMIN, root, "")][1]
    admin_leaf = keyed[(ADMIN, leaf, "")][1]
    assert member_root["sub_initiative_ids"] == [secret, sibling]
    assert sorted(member_root["rollup_project_ids"]) == sorted([shared, nested, private])
    assert admin_root["sub_initiative_ids"] == [sibling]
    assert sorted(admin_root["rollup_project_ids"]) == sorted([shared, nested])
    assert admin_leaf["parent_initiative_id"] is None
    assert [row["initiative_id"] for row in admin_leaf["ancestors"]] == [root]
    assert keyed[(ADMIN, secret, "")][0] == 404
    assert keyed[(ADMIN, secret, "/progress")][0] == 404
    assert keyed[(MEMBER, root, "/progress")][1]["days"][-1]["scope"] == 3
    assert keyed[(ADMIN, root, "/progress")][1]["days"][-1]["scope"] == 2

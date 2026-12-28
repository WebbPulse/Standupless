"""The project list's by-id read and name search: `ids` resolves named projects, `q` finds them by name."""

from __future__ import annotations

from fastapi.testclient import TestClient

from tests.domains.helpers import GUEST, MEMBER, OWNER, sign_in
from tests.domains.planning.conftest import OTHER_TEAM, seed_project


def _path(workspace: str) -> str:
    """The project collection of a workspace."""
    return f"/api/workspaces/{workspace}/projects"


def test_ids_answers_the_named_projects_in_the_order_named_archived_included(
    client: TestClient, workspace: str
) -> None:
    """A by-id read returns every named project once, an archived one too, with no next cursor."""
    sign_in(client, MEMBER)
    first = seed_project(client, workspace, name="First")["project_id"]
    second = seed_project(client, workspace, name="Second")["project_id"]
    seed_project(client, workspace, name="Unnamed")
    client.post(f"{_path(workspace)}/{second}/archive")

    response = client.get(_path(workspace), params={"ids": [second, first, second]})

    assert response.status_code == 200
    body = response.json()
    assert [row["project_id"] for row in body["projects"]] == [second, first]
    assert body["projects"][0]["archived_at"] is not None
    assert body["next_cursor"] is None


def test_ids_leaves_out_unknown_ids_and_projects_on_hidden_teams(client: TestClient, workspace: str) -> None:
    """An id with no project, or one on a team the caller cannot see, is left out rather than refused."""
    sign_in(client, OWNER)
    shown = seed_project(client, workspace, name="Shown")["project_id"]
    hidden = seed_project(client, workspace, name="Hidden", team_id=OTHER_TEAM)["project_id"]

    sign_in(client, GUEST)
    response = client.get(_path(workspace), params={"ids": [hidden, shown, "01NOTAPROJECT"]})

    assert response.status_code == 200
    assert [row["project_id"] for row in response.json()["projects"]] == [shown]


def test_ids_refuses_more_than_the_bound(client: TestClient, workspace: str) -> None:
    """Naming more than one batched read's worth of projects is a 422."""
    sign_in(client, MEMBER)

    response = client.get(_path(workspace), params={"ids": [f"p{index}" for index in range(101)]})

    assert response.status_code == 422


def test_ids_refuses_a_cursor_or_a_dependency_filter(client: TestClient, workspace: str) -> None:
    """A by-id read is a set of named rows, so paging and list narrowing are refused with it."""
    sign_in(client, MEMBER)
    project = seed_project(client, workspace)["project_id"]

    with_cursor = client.get(_path(workspace), params={"ids": [project], "cursor": "abc"})
    with_blocked = client.get(_path(workspace), params={"ids": [project], "is_blocked": True})

    assert with_cursor.status_code == 422
    assert with_blocked.status_code == 422


def test_q_keeps_projects_whose_name_contains_it_case_ignored(client: TestClient, workspace: str) -> None:
    """A name search matches anywhere in the name, in any case, and leaves archived projects out."""
    sign_in(client, MEMBER)
    seed_project(client, workspace, name="Mobile launch")
    seed_project(client, workspace, name="Launch party")
    seed_project(client, workspace, name="Billing")
    archived = seed_project(client, workspace, name="Old launch")["project_id"]
    client.post(f"{_path(workspace)}/{archived}/archive")

    response = client.get(_path(workspace), params={"q": "  LAUNCH "})

    assert response.status_code == 200
    assert {row["name"] for row in response.json()["projects"]} == {"Mobile launch", "Launch party"}


def test_q_pages_over_the_matches_alone(client: TestClient, workspace: str) -> None:
    """Every page of a searched list holds matches, and the cursor walks to the rest of them."""
    sign_in(client, MEMBER)
    for index in range(3):
        seed_project(client, workspace, name=f"Search hit {index}")
        seed_project(client, workspace, name=f"Other {index}")

    first = client.get(_path(workspace), params={"q": "hit", "limit": 2}).json()
    rest = client.get(_path(workspace), params={"q": "hit", "limit": 2, "cursor": first["next_cursor"]}).json()

    names = [row["name"] for row in [*first["projects"], *rest["projects"]]]
    assert len(first["projects"]) == 2
    assert sorted(names) == ["Search hit 0", "Search hit 1", "Search hit 2"]
    assert rest["next_cursor"] is None


def test_q_and_ids_together_keep_the_named_projects_that_match(client: TestClient, workspace: str) -> None:
    """The name search is a row filter, so it narrows a by-id read too."""
    sign_in(client, MEMBER)
    match = seed_project(client, workspace, name="Roadmap")["project_id"]
    miss = seed_project(client, workspace, name="Hiring")["project_id"]

    response = client.get(_path(workspace), params={"ids": [match, miss], "q": "road"})

    assert [row["project_id"] for row in response.json()["projects"]] == [match]

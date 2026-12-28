"""Search finds a project, initiative or document the moment it is created, before its postings exist.

The search consumer posts a planning row from the table's stream seconds after it
is written. No stream runs here, so with the planning postings marked whole every
row these tests create stays unposted, which is what a search made straight after
the create meets in a deployed environment.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any, Iterator

import pytest
from fastapi.testclient import TestClient
from webbpulse.dynamodb import new_ulid

from app.common.composition.domains import DOMAINS
from app.common.composition.wiring import build_domain_app
from app.common.db.dynamo.base import utc_now
from app.common.db.dynamo.planning import Project, project_key
from app.common.db.dynamo.search_index import RECENT_WINDOW
from scripts.backfill_planning_search import index_workspace
from tests.domains.helpers import GUEST, MEMBER, OWNER, sign_in
from tests.domains.planning.conftest import OTHER_TEAM, TEAM, seed_project


@pytest.fixture
def views_client(repositories: Any) -> Iterator[TestClient]:
    """A client for the views application, which serves search from the planning postings."""
    from app.common.api.dependencies.repositories import bind_repositories

    repositories.search_index.mark_planning_ready()
    app = build_domain_app(DOMAINS["views"])
    bind_repositories(app, repositories)
    with TestClient(app) as test_client:
        yield test_client


def _found(views_client: TestClient, workspace: str, query: str, kind: str, id_field: str) -> list[str]:
    """The ids of one kind that a single search answers, in order."""
    response = views_client.get(f"/api/workspaces/{workspace}/search", params={"q": query, "type": kind})
    assert response.status_code == 200, response.text
    return [row[id_field] for row in response.json()[kind]]


def test_a_new_project_is_found_straight_away(client: TestClient, views_client: TestClient, workspace: str) -> None:
    """A project matches by name and by description in the first search after it is created."""
    sign_in(client, MEMBER)
    sign_in(views_client, MEMBER)
    project = seed_project(client, workspace, name="Zephyr roadmap", description="Quokka goals")["project_id"]

    assert _found(views_client, workspace, "zephyr road", "projects", "project_id") == [project]
    assert _found(views_client, workspace, "quokka", "projects", "project_id") == [project]
    assert _found(views_client, workspace, "walrus", "projects", "project_id") == []


def test_a_new_initiative_is_found_straight_away(client: TestClient, views_client: TestClient, workspace: str) -> None:
    """An initiative matches in the first search after it is created."""
    sign_in(client, MEMBER)
    sign_in(views_client, MEMBER)
    created = client.post(f"/api/workspaces/{workspace}/initiatives", json={"name": "Zephyr launch"})
    assert created.status_code == 201, created.text

    found = _found(views_client, workspace, "zephyr", "initiatives", "initiative_id")

    assert found == [created.json()["initiative_id"]]


@pytest.mark.parametrize("recency_ready", [True, False])
def test_a_new_document_is_found_straight_away(
    recency_ready: bool, client: TestClient, views_client: TestClient, workspace: str, repositories: Any
) -> None:
    """A document matches on its own words and through its parent's name, with or without the recency index."""
    if recency_ready:
        repositories.documents.mark_recency_ready()
    sign_in(client, MEMBER)
    sign_in(views_client, MEMBER)
    project = seed_project(client, workspace, name="Zephyr roadmap")["project_id"]
    created = client.post(
        f"/api/workspaces/{workspace}/projects/{project}/documents", json={"title": "Brief", "body": "Quokka steps"}
    )
    assert created.status_code == 201, created.text
    document = created.json()["document_id"]

    for query in ("brief", "quokka", "zephyr brief"):
        assert _found(views_client, workspace, query, "documents", "document_id") == [document]


def test_a_posted_row_still_in_the_window_is_answered_once(
    client: TestClient, views_client: TestClient, workspace: str, repositories: Any
) -> None:
    """A row the consumer has already posted is not repeated by the direct read."""
    sign_in(client, MEMBER)
    sign_in(views_client, MEMBER)
    project = seed_project(client, workspace, name="Zephyr roadmap")["project_id"]
    index_workspace(repositories, workspace)

    assert _found(views_client, workspace, "zephyr", "projects", "project_id") == [project]


def test_a_new_project_stays_hidden_from_a_guest_outside_its_team(
    client: TestClient, views_client: TestClient, workspace: str
) -> None:
    """The direct read applies the same visibility as the postings."""
    sign_in(client, OWNER)
    sign_in(views_client, GUEST)
    seed_project(client, workspace, name="Zephyr secret", team_id=OTHER_TEAM)

    assert _found(views_client, workspace, "zephyr", "projects", "project_id") == []


def test_only_projects_created_inside_the_window_are_read_directly(workspace: str, repositories: Any) -> None:
    """The direct read stops at the window, so its cost does not follow the workspace's size."""
    now = utc_now()
    ids = [new_ulid(now - age) for age in (timedelta(), RECENT_WINDOW * 2)]
    for project_id in ids:
        repositories.planning.create_project(
            Project(
                workspace_id=workspace,
                planning_key=project_key(project_id),
                project_id=project_id,
                team_ids=[TEAM],
                name="Zephyr",
                created_by=OWNER,
            )
        )

    recent = repositories.planning.recent_projects(workspace, now - RECENT_WINDOW, limit=10)

    assert [row.project_id for row in recent] == ids[:1]

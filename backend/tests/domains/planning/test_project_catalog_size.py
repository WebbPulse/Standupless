"""A workspace past a thousand project rows still reads its newest project everywhere.

Project ids sort oldest first, so any cap on the project read drops the newest
projects first. The property held here is that a project created after more than a
thousand older rows, archived ones among them, still shows in the project list, in
issue filter resolution and in initiative membership.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi.testclient import TestClient
from webbpulse.dynamodb import new_ulid

from app.common.db.dynamo.planning import as_project_item, project_key
from tests.domains.helpers import MEMBER, sign_in
from tests.domains.planning.conftest import WORKSPACE, seed_project

OLDER_PROJECTS = 1100

EPOCH = datetime(2020, 1, 1, tzinfo=UTC)


def _seed_older_projects(repositories: Any, template_id: str) -> None:
    """Batch-write `OLDER_PROJECTS` rows minted before any real project, every other one archived.

    Args:
        repositories: The mocked repositories the rows are written through.
        template_id: A project created through the route, copied for every row.
    """
    template = repositories.planning.get_project(WORKSPACE, template_id)
    assert template is not None
    ids = [new_ulid(EPOCH + timedelta(milliseconds=index)) for index in range(OLDER_PROJECTS)]
    rows = [
        as_project_item(
            template.model_copy(
                update={
                    "project_id": project_id,
                    "planning_key": project_key(project_id),
                    "name": f"Old {index}",
                    "archived_at": EPOCH if index % 2 else None,
                }
            )
        )
        for index, project_id in enumerate(ids)
    ]
    repositories.planning._repository.put_many(rows)


def test_the_newest_project_survives_more_than_a_thousand_older_rows(
    client: TestClient, issues_client: TestClient, repositories: Any, workspace: str
) -> None:
    """The project list, issue filters and initiatives all find a project created after 1100 older ones."""
    sign_in(client, MEMBER)
    sign_in(issues_client, MEMBER)
    _seed_older_projects(repositories, seed_project(client, workspace, name="Template")["project_id"])
    newest = seed_project(client, workspace, name="Newest")["project_id"]
    created = client.post(f"/api/workspaces/{workspace}/initiatives", json={"name": "Grow"})
    assert created.status_code == 201, created.text
    initiative_id = created.json()["initiative_id"]

    joined = client.put(f"/api/workspaces/{workspace}/initiatives/{initiative_id}/projects/{newest}")
    listed = client.get(f"/api/workspaces/{workspace}/projects", params={"initiative_id": initiative_id})
    filtered = issues_client.get(f"/api/workspaces/{workspace}/issues", params={"project_id": newest})
    initiative = client.get(f"/api/workspaces/{workspace}/initiatives/{initiative_id}")

    assert len(repositories.planning.list_projects(WORKSPACE)) == OLDER_PROJECTS + 2
    assert joined.status_code == 200, joined.text
    assert [row["project_id"] for row in listed.json()["projects"]] == [newest]
    assert filtered.status_code == 200, filtered.text
    assert initiative.json()["project_ids"] == [newest]

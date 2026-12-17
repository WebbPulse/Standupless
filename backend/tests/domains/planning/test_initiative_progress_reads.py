"""An initiative's progress graph reads each project's issues only from that project's own teams.

The graph used to query the project index for every visible team times every
project in scope, most of those queries empty. It now queries each project's
visible teams alone, so its reads follow the projects and stay the same however
many other teams the workspace holds, and the series it draws is unchanged.
"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient
from webbpulse.testing import DynamoDBReads, count_dynamodb_reads

from app.common.db.dynamo.issues import PROJECT_INDEX
from app.common.db.dynamo.teams import Team
from tests.domains.helpers import MEMBER, make_team, sign_in
from tests.domains.planning.conftest import OTHER_TEAM, TEAM, WORKSPACE, seed_issue, seed_project

SUB_TEAM = "01JB000000000000000000PRJ3"


def _base(workspace: str) -> str:
    """The workspace's initiatives collection."""
    return f"/api/workspaces/{workspace}/initiatives"


def _initiative_with_projects(client: TestClient, issues_client: TestClient, workspace: str) -> str:
    """An initiative holding two one-team projects with one issue each.

    Args:
        client: The planning client.
        issues_client: The issues client, for seeding.
        workspace: The workspace written.

    Returns:
        The initiative's id.
    """
    sign_in(client, MEMBER)
    sign_in(issues_client, MEMBER)
    response = client.post(_base(workspace), json={"name": "Expand"})
    assert response.status_code == 201, response.text
    initiative_id: str = response.json()["initiative_id"]
    for team_id, name in ((TEAM, "Web"), (OTHER_TEAM, "Mobile")):
        project_id = seed_project(client, workspace, team_id=team_id, name=name)["project_id"]
        added = client.put(f"{_base(workspace)}/{initiative_id}/projects/{project_id}")
        assert added.status_code == 200, added.text
        seed_issue(issues_client, workspace, team_id=team_id, project_id=project_id, title=f"{name} work")
    return initiative_id


def _add_teams(repositories: Any, count: int, start: int) -> None:
    """Add `count` empty teams to the workspace, none of them on any project.

    Args:
        repositories: The mocked repositories.
        count: How many teams to add.
        start: The first index used in their ids and keys, so batches never collide.
    """
    for index in range(start, start + count):
        make_team(repositories, WORKSPACE, f"01JB0000000000000000T{index:05d}", f"T{index:03d}")


def _measure(client: TestClient, path: str) -> tuple[DynamoDBReads, "dict[str, Any]"]:
    """Read one path twice and count the DynamoDB reads of the second.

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


def test_progress_reads_follow_projects_not_teams(
    client: TestClient, issues_client: TestClient, workspace: str, repositories: Any
) -> None:
    """The graph makes as many project-index queries with 22 teams as with 2, and draws the same series."""
    initiative_id = _initiative_with_projects(client, issues_client, workspace)
    path = f"{_base(workspace)}/{initiative_id}/progress"

    small, small_body = _measure(client, path)
    _add_teams(repositories, 20, 0)
    large, large_body = _measure(client, path)

    assert small_body == large_body
    assert large_body["days"][-1]["scope"] == 2
    project_queries = [read for read in large.of("Query") if read.index == PROJECT_INDEX]
    assert len(project_queries) <= 2, large.describe()
    large.assert_no_growth_over(small)


def test_progress_counts_every_team_on_a_project_including_sub_teams(
    client: TestClient, issues_client: TestClient, workspace: str, repositories: Any
) -> None:
    """A multi-team project counts each team's issues, a sub-team's included, and leaves archived ones out."""
    repositories.teams.create(
        Team(workspace_id=WORKSPACE, team_id=SUB_TEAM, name="Sub", key_prefix="SUB", parent_team_id=TEAM)
    )
    repositories.team_config.seed_statuses(WORKSPACE, SUB_TEAM)
    _add_teams(repositories, 3, 100)
    sign_in(client, MEMBER)
    sign_in(issues_client, MEMBER)
    response = client.post(_base(workspace), json={"name": "Platform"})
    assert response.status_code == 201, response.text
    initiative_id: str = response.json()["initiative_id"]
    shared = seed_project(client, workspace, team_ids=[TEAM, SUB_TEAM, OTHER_TEAM], team_id=None, name="Shared")
    alone = seed_project(client, workspace, team_id=OTHER_TEAM, name="Alone")
    for project in (shared, alone):
        added = client.put(f"{_base(workspace)}/{initiative_id}/projects/{project['project_id']}")
        assert added.status_code == 200, added.text
    for team_id in (TEAM, SUB_TEAM, OTHER_TEAM):
        seed_issue(issues_client, workspace, team_id=team_id, project_id=shared["project_id"], title=team_id)
    seed_issue(issues_client, workspace, team_id=OTHER_TEAM, project_id=alone["project_id"], title="Alone work")
    archived = seed_issue(issues_client, workspace, team_id=TEAM, project_id=shared["project_id"], title="Old")
    archive = issues_client.post(f"/api/workspaces/{workspace}/issues/{archived['id']}/archive")
    assert archive.status_code == 200, archive.text

    progress = client.get(f"{_base(workspace)}/{initiative_id}/progress")

    assert progress.status_code == 200, progress.text
    assert progress.json()["days"][-1]["scope"] == 4

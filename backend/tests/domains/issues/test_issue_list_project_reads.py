"""A project scoped issue list reads only the project's issues, whatever else the teams hold.

The project page lists `?project_id=`. That list used to merge every team's whole
`ws_team-updated_at-index` and drop the rows of other projects afterwards, which at
150 teams and 34,600 issues cost 259 queries and 14 seconds. It now reads each
team's partition of the sparse project index for that project, one key read a team.
"""

from __future__ import annotations

import threading
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from botocore.client import BaseClient
from fastapi.testclient import TestClient

from app.common.db.dynamo.client import table_name
from app.common.db.dynamo.issues import PROJECT_INDEX
from app.common.db.dynamo.planning import Project, project_key
from app.common.db.dynamo.tables import ISSUES
from tests.domains.helpers import OWNER, sign_in
from tests.domains.issues.conftest import OTHER_TEAM, TEAM, create_issue


@contextmanager
def _issue_queries(monkeypatch: pytest.MonkeyPatch) -> Iterator[Counter[str]]:
    """Tally the issues table's queries by index, and the rows they answered under `rows`.

    The list queries each team on its own thread, so the tally is added to under a lock.

    Args:
        monkeypatch: The patcher that owns the wrap and undoes it.

    Yields:
        The tally, filled as the block reads.
    """
    tally: Counter[str] = Counter()
    lock = threading.Lock()
    issues_table = table_name(ISSUES)
    original = BaseClient._make_api_call  # pyright: ignore[reportPrivateUsage]

    def counted(self: BaseClient, operation_name: str, api_params: dict[str, Any]) -> Any:
        """Make the call, and tally a query on the issues table."""
        response = original(self, operation_name, api_params)
        if operation_name == "Query" and api_params.get("TableName") == issues_table:
            with lock:
                tally[str(api_params.get("IndexName", "table"))] += 1
                tally["rows"] += len(response.get("Items", []))
        return response

    with monkeypatch.context() as patch:
        patch.setattr(BaseClient, "_make_api_call", counted)
        yield tally


def _project(repositories: Any, workspace: str, name: str) -> str:
    """Seed one project on both teams and answer its id."""
    project = Project(workspace_id=workspace, planning_key="", team_ids=[TEAM, OTHER_TEAM], name=name, created_by=OWNER)
    project.planning_key = project_key(project.project_id)
    repositories.planning.create_project(project)
    return project.project_id


@pytest.fixture
def placed(client: TestClient, workspace: str, statuses: Any, repositories: Any) -> "tuple[str, list[str]]":
    """A project holding three issues across both teams, among thirty issues outside it and one in another project.

    Returns:
        The project id and its issues' ids, newest first.
    """
    sign_in(client, OWNER)
    project = _project(repositories, workspace, "Launch")
    other = _project(repositories, workspace, "Other")
    inside: "list[str]" = []
    for n in range(30):
        create_issue(client, workspace, team_id=TEAM if n % 2 else OTHER_TEAM, title=f"Outside {n}")
        if n % 10 == 0:
            team_id = OTHER_TEAM if n == 10 else TEAM
            inside.append(create_issue(client, workspace, team_id=team_id, project_id=project, title=f"In {n}")["id"])
    create_issue(client, workspace, project_id=other, title="Elsewhere")
    return project, inside[::-1]


def test_the_list_reads_one_project_index_query_a_team_and_only_its_issues(
    client: TestClient, workspace: str, placed: "tuple[str, list[str]]", monkeypatch: pytest.MonkeyPatch
) -> None:
    """Three project issues cost three rows over two queries, not the thirty-four the teams hold."""
    project, inside = placed
    with _issue_queries(monkeypatch) as tally:
        response = client.get(f"/api/workspaces/{workspace}/issues", params={"project_id": project, "limit": 50})
    assert response.status_code == 200, response.text
    assert [row["id"] for row in response.json()["issues"]] == inside
    assert tally[PROJECT_INDEX] == 2, tally
    assert tally["rows"] == len(inside), tally


def test_the_project_list_pages_in_update_order_without_repeats(
    client: TestClient, workspace: str, placed: "tuple[str, list[str]]"
) -> None:
    """Paged two at a time the list answers every project issue once, newest update first."""
    project, inside = placed
    seen: "list[str]" = []
    cursor = None
    for _ in range(10):
        params: "dict[str, Any]" = {"project_id": project, "limit": 2}
        if cursor:
            params["cursor"] = cursor
        body = client.get(f"/api/workspaces/{workspace}/issues", params=params).json()
        seen.extend(row["id"] for row in body["issues"])
        cursor = body["next_cursor"]
        if not cursor:
            break
    assert seen == inside


def test_other_filters_still_narrow_the_project_rows(
    client: TestClient, workspace: str, placed: "tuple[str, list[str]]"
) -> None:
    """A team filter on top of the project keeps only that team's project issues."""
    project, inside = placed
    response = client.get(
        f"/api/workspaces/{workspace}/issues", params={"project_id": project, "team_id": OTHER_TEAM, "limit": 50}
    )
    assert response.status_code == 200, response.text
    assert [row["id"] for row in response.json()["issues"]] == [inside[1]]


def test_issues_outside_every_project_still_list(
    client: TestClient, workspace: str, placed: "tuple[str, list[str]]"
) -> None:
    """`none`, which the sparse index cannot answer, lists the thirty unattached issues as before."""
    response = client.get(f"/api/workspaces/{workspace}/issues", params={"project_id": "none", "limit": 100})
    assert response.status_code == 200, response.text
    assert len(response.json()["issues"]) == 30

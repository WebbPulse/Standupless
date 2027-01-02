"""A project scoped issue list reads only the project's issues, whatever else the teams hold.

The project page lists `?project_id=`. That list used to merge every team's whole
`ws_team-updated_at-index` and drop the rows of other projects afterwards, which at
150 teams and 34,600 issues cost 259 queries and 14 seconds. Reading the project
index once a team still cost 167 queries and 6 seconds there, so it now reads the
project whole with one query and drops the rows the caller may not see.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from botocore.client import BaseClient
from fastapi.testclient import TestClient

from app.common import issue_keyed_reads
from app.common.db.dynamo import issues as issue_rows
from app.common.db.dynamo.client import table_name
from app.common.db.dynamo.issues import PROJECT_WORKSPACE_INDEX, Issue
from app.common.db.dynamo.planning import Project, project_key
from app.common.db.dynamo.tables import ISSUES
from tests.domains.helpers import GUEST, OWNER, make_team, make_workspace, sign_in
from tests.domains.issues.conftest import OTHER_TEAM, TEAM, create_issue


@contextmanager
def _issue_queries(monkeypatch: pytest.MonkeyPatch) -> Iterator[Counter[str]]:
    """Tally the issues table's queries by index, and the rows they answered under `rows`.

    Args:
        monkeypatch: The patcher that owns the wrap and undoes it.

    Yields:
        The tally, filled as the block reads.
    """
    tally: Counter[str] = Counter()
    issues_table = table_name(ISSUES)
    original = BaseClient._make_api_call  # pyright: ignore[reportPrivateUsage]

    def counted(self: BaseClient, operation_name: str, api_params: dict[str, Any]) -> Any:
        """Make the call, and tally a query on the issues table."""
        response = original(self, operation_name, api_params)
        if operation_name == "Query" and api_params.get("TableName") == issues_table:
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


def _listed(client: TestClient, workspace: str, project: str) -> "list[str]":
    """The ids one page of the project's list answers, in order."""
    response = client.get(f"/api/workspaces/{workspace}/issues", params={"project_id": project, "limit": 50})
    assert response.status_code == 200, response.text
    return [row["id"] for row in response.json()["issues"]]


def test_the_list_reads_one_query_a_project_however_many_teams_there_are(
    client: TestClient,
    workspace: str,
    placed: "tuple[str, list[str]]",
    repositories: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Three project issues cost one query and three rows, and twelve more teams add no query."""
    project, inside = placed
    with _issue_queries(monkeypatch) as before:
        assert _listed(client, workspace, project) == inside
    for n in range(12):
        make_team(repositories, workspace, f"01JB0000000000000000MORE{n:02}", f"M{chr(65 + n)}")
    with _issue_queries(monkeypatch) as after:
        assert _listed(client, workspace, project) == inside

    assert before == {PROJECT_WORKSPACE_INDEX: 1, "rows": len(inside)}
    assert after == before


def test_issues_of_a_team_that_left_the_project_still_list(
    client: TestClient, workspace: str, placed: "tuple[str, list[str]]", repositories: Any
) -> None:
    """Taking a team off a project leaves its issues attached, so the list keeps answering them."""
    project, inside = placed
    stored = repositories.planning.get_project(workspace, project)
    repositories.planning.replace_project(stored.model_copy(update={"team_ids": [TEAM]}))

    assert _listed(client, workspace, project) == inside


def test_a_guest_never_sees_the_project_issues_of_a_team_they_are_outside(
    client: TestClient, workspace: str, placed: "tuple[str, list[str]]"
) -> None:
    """The index holds every team's issues, so the rows of a hidden team are dropped."""
    project, inside = placed
    sign_in(client, GUEST)

    assert _listed(client, workspace, project) == [inside[0], inside[2]]


def test_a_deleted_issue_leaves_the_project_list(
    client: TestClient, workspace: str, placed: "tuple[str, list[str]]"
) -> None:
    """A deleted issue keeps its project, so it is dropped after the index answers it."""
    project, inside = placed
    assert client.delete(f"/api/workspaces/{workspace}/issues/{inside[0]}").status_code == 204

    assert _listed(client, workspace, project) == inside[1:]


def test_another_workspaces_issue_naming_the_project_is_never_read(
    client: TestClient,
    workspace: str,
    placed: "tuple[str, list[str]]",
    repositories: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The workspace is matched by the key, so a foreign row with the same project and team is not even read."""
    project, inside = placed
    foreign = "01JB00000000000000000000W2"
    make_workspace(repositories, foreign, "other", OWNER)
    make_team(repositories, foreign, TEAM, "ABC")
    status = repositories.team_config.list_statuses(foreign, TEAM)[0]
    repositories.issues.create(
        Issue(
            workspace_id=foreign,
            team_id=TEAM,
            number=1,
            key="ABC-1",
            title="Foreign",
            status_id=status.status_id,
            project_id=project,
            created_by=OWNER,
        )
    )

    with _issue_queries(monkeypatch) as tally:
        assert _listed(client, workspace, project) == inside
    assert tally["rows"] == len(inside)


def test_hidden_and_deleted_issues_do_not_use_up_the_cap(
    client: TestClient, workspace: str, placed: "tuple[str, list[str]]", monkeypatch: pytest.MonkeyPatch
) -> None:
    """With room for one issue, the guest still gets the one left to them."""
    project, inside = placed
    assert client.delete(f"/api/workspaces/{workspace}/issues/{inside[2]}").status_code == 204
    monkeypatch.setattr(issue_keyed_reads, "PROJECT_READ_CAP", 1)
    sign_in(client, GUEST)

    assert _listed(client, workspace, project) == [inside[0]]


def test_a_project_longer_than_one_query_page_is_listed_whole(
    client: TestClient, workspace: str, placed: "tuple[str, list[str]]", monkeypatch: pytest.MonkeyPatch
) -> None:
    """The index read follows its cursor, so no issue past the first page is lost or repeated."""
    project, inside = placed
    monkeypatch.setattr(issue_rows, "TEAM_READ_PAGE", 1)

    assert _listed(client, workspace, project) == inside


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

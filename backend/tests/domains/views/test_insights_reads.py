"""Insights reads: a breakdown counts what the issue list counts, reading only what its filters can match.

Each case seeds the matching issues first, so they hold the oldest numbers and
sit behind every other row of a team's key index. A breakdown that walked whole
teams up to the row cap, or stopped at one query page, would never reach them.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, Iterator

import pytest
from fastapi.testclient import TestClient

from tests.domains.helpers import OWNER, sign_in
from tests.domains.views.conftest import OTHER_TEAM, TEAM, seed_issue

pytestmark = pytest.mark.usefixtures("business_plan")

PROJECT = "01JB0000000000000000PROJ01"


def insights(client: TestClient, workspace: str, **params: Any) -> "dict[str, Any]":
    """Read one breakdown, failing loudly on a refusal."""
    response = client.get(f"/api/workspaces/{workspace}/views/insights", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def listed_keys(issues_client: TestClient, workspace: str, **params: Any) -> "set[str]":
    """The keys the issue list answers for the same filter, read across every page."""
    keys: "set[str]" = set()
    cursor: "str | None" = None
    while True:
        query = {**params, "limit": 100, **({"cursor": cursor} if cursor else {})}
        response = issues_client.get(f"/api/workspaces/{workspace}/issues", params=query)
        assert response.status_code == 200, response.text
        body = response.json()
        keys.update(item["key"] for item in body["issues"])
        cursor = body.get("next_cursor")
        if not cursor:
            return keys


def make_project(repositories: Any, workspace: str) -> None:
    """One project shared by both teams, written straight into the planning table."""
    from app.common.db.dynamo.planning import Project, project_key

    repositories.planning.create_project(
        Project(
            workspace_id=workspace,
            planning_key=project_key(PROJECT),
            project_id=PROJECT,
            team_ids=[TEAM, OTHER_TEAM],
            name="Scope",
            status="in_progress",
            created_by=OWNER,
        )
    )


@pytest.fixture
def capped(monkeypatch: pytest.MonkeyPatch) -> int:
    """A row cap of five, so a handful of seeded issues stands in for thousands."""
    import app.common.insights as module

    monkeypatch.setattr(module, "INSIGHTS_ROW_CAP", 5)
    return 5


@pytest.fixture
def rows_read(repositories: Any) -> Iterator["list[int]"]:
    """The items each DynamoDB query answers, one entry per query, recorded as the test runs.

    Configuration reads such as a team's statuses are counted too; they do not
    grow with the issues a team holds, so a constant total still means the
    issue reads did not grow.
    """
    client = repositories.issues._repository.table.meta.client
    counts: "list[int]" = []

    def record(parsed: "dict[str, Any]", **_: Any) -> None:
        """Keep the item count of one query."""
        counts.append(len(parsed.get("Items", [])))

    client.meta.events.register("after-call.dynamodb.Query", record)
    try:
        yield counts
    finally:
        client.meta.events.unregister("after-call.dynamodb.Query", record)


def test_a_project_past_the_cap_counts_every_issue_the_list_finds(
    client: TestClient, issues_client: TestClient, workspace: str, repositories: Any, statuses: Any, capped: int
) -> None:
    """A workspace breakdown of one project reads that project, not the first rows of each team."""
    make_project(repositories, workspace)
    sign_in(issues_client, OWNER)
    for team in (TEAM, OTHER_TEAM):
        seed_issue(issues_client, workspace, team_id=team, title="Scoped", project_id=PROJECT)
        for index in range(capped + 1):
            seed_issue(issues_client, workspace, team_id=team, title=f"Elsewhere {index}")

    sign_in(client, OWNER)
    payload = insights(client, workspace, group_by="project", project_id=PROJECT)

    listed = listed_keys(issues_client, workspace, project_id=PROJECT)
    assert len(listed) == 2
    assert payload["issue_count"] == len(listed)
    assert payload["truncated"] is False
    assert [group["key"] for group in payload["groups"]] == [PROJECT]


def test_unestimated_open_issues_with_a_project_are_all_counted(
    client: TestClient, issues_client: TestClient, workspace: str, repositories: Any, statuses: Any, capped: int
) -> None:
    """`estimate: none` with `project_id_not: none` counts every unestimated attached open issue across teams."""
    make_project(repositories, workspace)
    sign_in(issues_client, OWNER)
    for team in (TEAM, OTHER_TEAM):
        repositories.teams.update(workspace, team, estimate_scale="fibonacci")
        seed_issue(issues_client, workspace, team_id=team, title="Unsized", project_id=PROJECT)
        seed_issue(issues_client, workspace, team_id=team, title="Sized", project_id=PROJECT, estimate="3")
        for index in range(capped + 1):
            seed_issue(issues_client, workspace, team_id=team, title=f"Loose {index}")
    filters = {"estimate": "none", "project_id_not": "none", "status_category_not": "completed,cancelled"}

    sign_in(client, OWNER)
    payload = insights(client, workspace, group_by="project", **filters)

    listed = listed_keys(issues_client, workspace, **filters)
    assert len(listed) == 2
    assert payload["issue_count"] == len(listed)
    assert payload["truncated"] is False


def test_a_project_larger_than_the_cap_answers_truncated(
    client: TestClient, issues_client: TestClient, workspace: str, repositories: Any, statuses: Any, capped: int
) -> None:
    """When the matching rows themselves exceed the cap, the answer says it is partial."""
    make_project(repositories, workspace)
    sign_in(issues_client, OWNER)
    for index in range(capped + 2):
        seed_issue(issues_client, workspace, title=f"Scoped {index}", project_id=PROJECT)

    sign_in(client, OWNER)
    payload = insights(client, workspace, group_by="project", project_id=PROJECT)

    assert payload["truncated"] is True
    assert payload["issue_count"] == capped


def test_open_issues_past_the_cap_are_counted_through_their_columns(
    client: TestClient, issues_client: TestClient, workspace: str, statuses: Any, capped: int
) -> None:
    """An open-issue breakdown reads the open columns, so finished work cannot crowd it out."""
    sign_in(issues_client, OWNER)
    for title in ("Open one", "Open two"):
        seed_issue(issues_client, workspace, title=title)
    for index in range(capped + 2):
        seed_issue(issues_client, workspace, title=f"Done {index}", status_id=statuses["completed"].status_id)

    sign_in(client, OWNER)
    payload = insights(client, workspace, team_id=TEAM, status_category_not="completed,cancelled")

    assert payload["issue_count"] == 2
    assert payload["truncated"] is False


def test_a_completed_window_on_one_team_counts_what_the_list_counts(
    client: TestClient,
    issues_client: TestClient,
    workspace: str,
    repositories: Any,
    statuses: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Completed issues behind more than one query page of a team are still counted.

    DynamoDB ends a query page at 1 MB whatever its limit, which a team of a few
    hundred real issues reaches. The page bound is shrunk here so a dozen issues
    fill a page before the team's key index reaches the completed ones.
    """
    sign_in(issues_client, OWNER)
    done = statuses["completed"].status_id
    early = seed_issue(issues_client, workspace, title="Done long ago", status_id=done)
    for title in ("Done one", "Done two"):
        seed_issue(issues_client, workspace, title=title, status_id=done)
    stale = repositories.issues.get(workspace, early["id"])
    repositories.issues.replace(stale.model_copy(update={"completed_at": datetime(2020, 1, 1, tzinfo=UTC)}))
    for index in range(12):
        seed_issue(issues_client, workspace, title=f"Open {index}")
    today = datetime.now(UTC).date()
    window = {
        "completed_after": (today - timedelta(days=1)).isoformat(),
        "completed_before": (today + timedelta(days=1)).isoformat(),
    }
    monkeypatch.setattr("moto.dynamodb.models.table.RESULT_SIZE_LIMIT", 8_000)

    sign_in(client, OWNER)
    payload = insights(client, workspace, team_id=TEAM, group_by="status", measure="count", **window)

    listed = listed_keys(issues_client, workspace, team_id=TEAM, **window)
    assert len(listed) == 2
    assert payload["issue_count"] == len(listed)
    assert payload["truncated"] is False


def test_a_team_wider_than_one_query_page_is_read_to_its_end(
    client: TestClient, issues_client: TestClient, workspace: str, statuses: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A breakdown no filter narrows follows the team's pages rather than stopping at the first."""
    sign_in(issues_client, OWNER)
    for index in range(12):
        seed_issue(issues_client, workspace, title=f"Issue {index}")
    monkeypatch.setattr("moto.dynamodb.models.table.RESULT_SIZE_LIMIT", 8_000)

    sign_in(client, OWNER)
    payload = insights(client, workspace, team_id=TEAM, group_by="priority")

    assert payload["issue_count"] == 12
    assert payload["truncated"] is False


def test_an_open_issue_breakdown_reads_no_more_as_finished_work_grows(
    client: TestClient, issues_client: TestClient, workspace: str, statuses: Any, rows_read: "list[int]"
) -> None:
    """The rows read for open issues stay the same however many completed issues the team holds."""
    sign_in(issues_client, OWNER)
    for title in ("Open one", "Open two"):
        seed_issue(issues_client, workspace, title=title)
    sign_in(client, OWNER)

    rows_read.clear()
    before = insights(client, workspace, team_id=TEAM, status_category_not="completed,cancelled")
    read_before = sum(rows_read)

    sign_in(issues_client, OWNER)
    for index in range(6):
        seed_issue(issues_client, workspace, title=f"Done {index}", status_id=statuses["completed"].status_id)
    sign_in(client, OWNER)
    rows_read.clear()
    after = insights(client, workspace, team_id=TEAM, status_category_not="completed,cancelled")

    assert before["issue_count"] == after["issue_count"] == 2
    assert sum(rows_read) == read_before


def test_a_project_breakdown_reads_no_more_as_unattached_work_grows(
    client: TestClient,
    issues_client: TestClient,
    workspace: str,
    repositories: Any,
    statuses: Any,
    rows_read: "list[int]",
) -> None:
    """The rows read for one project stay the same however many unattached issues the teams hold."""
    make_project(repositories, workspace)
    sign_in(issues_client, OWNER)
    seed_issue(issues_client, workspace, title="Scoped", project_id=PROJECT)
    sign_in(client, OWNER)

    rows_read.clear()
    before = insights(client, workspace, group_by="project", project_id=PROJECT)
    read_before = sum(rows_read)

    sign_in(issues_client, OWNER)
    for team in (TEAM, OTHER_TEAM):
        for index in range(4):
            seed_issue(issues_client, workspace, team_id=team, title=f"Loose {index}")
    sign_in(client, OWNER)
    rows_read.clear()
    after = insights(client, workspace, group_by="project", project_id=PROJECT)

    assert before["issue_count"] == after["issue_count"] == 1
    assert sum(rows_read) == read_before


def test_project_names_read_no_more_as_unrelated_projects_grow(
    client: TestClient,
    issues_client: TestClient,
    workspace: str,
    repositories: Any,
    statuses: Any,
    rows_read: "list[int]",
) -> None:
    """A project breakdown names the projects its rows carry without reading the workspace's other projects."""
    from app.common.db.dynamo.planning import Project, project_key

    make_project(repositories, workspace)
    sign_in(issues_client, OWNER)
    seed_issue(issues_client, workspace, title="Scoped", project_id=PROJECT)
    sign_in(client, OWNER)

    rows_read.clear()
    before = insights(client, workspace, team_id=TEAM, group_by="project")
    read_before = sum(rows_read)

    for index in range(6):
        other = f"01JB0000000000000000OTHER{index}"
        repositories.planning.create_project(
            Project(
                workspace_id=workspace,
                planning_key=project_key(other),
                project_id=other,
                team_ids=[TEAM],
                name=f"Other {index}",
                status="in_progress",
                created_by=OWNER,
            )
        )
    rows_read.clear()
    after = insights(client, workspace, team_id=TEAM, group_by="project")

    assert [(group["key"], group["label"]) for group in after["groups"]] == [(PROJECT, "Scope")]
    assert before["groups"] == after["groups"]
    assert sum(rows_read) == read_before

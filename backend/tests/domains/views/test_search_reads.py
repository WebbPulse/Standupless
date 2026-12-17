"""Search read budget: the workspace-wide lists one search drains are read no more than needed.

Projects, initiatives and documents are matched in memory, so each list costs a
read of every row. The document comment hits need the parents the caller reads,
another read of every team, project and initiative, and that read is made only
once a document comment posting matches.
"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient
from webbpulse.testing import DynamoDBReads, count_dynamodb_reads

from tests.domains.helpers import MEMBER, sign_in
from tests.domains.views.conftest import TEAM
from tests.domains.views.test_notify_document_comments import seed_document
from tests.domains.views.test_search_document_comments import _comment
from tests.domains.views.test_search_kinds import PROJECT, _initiative, _project

PROJECT_INDEX = "workspace_id-project_order-index"
"""The index every project list is read from once the project order backfill has run."""


def measure(client: TestClient, workspace: str, query: str) -> tuple[DynamoDBReads, "dict[str, Any]"]:
    """Search once uncounted, then count the DynamoDB reads a second identical search makes."""
    sign_in(client, MEMBER)
    client.get(f"/api/workspaces/{workspace}/search", params={"q": query})
    with count_dynamodb_reads() as calls:
        response = client.get(f"/api/workspaces/{workspace}/search", params={"q": query})
    assert response.status_code == 200, response.text
    return calls, response.json()


def planning_queries(calls: DynamoDBReads) -> list[str | None]:
    """The index each recorded query of the planning table read, `None` for the base table."""
    return [
        call.index
        for call in calls.calls
        if call.operation == "Query" and any(name.endswith("planning") for name in call.tables)
    ]


def test_a_search_no_document_comment_answers_skips_the_parents_read(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    """Projects and initiatives are each read for their own hits and the document hits, and no third time.

    The five queries are the projects and initiatives twice each and the documents once.
    """
    _project(repositories, workspace, PROJECT, TEAM, name="Zephyr rollout")
    _initiative(repositories, workspace, name="Zephyr launch")

    calls, payload = measure(client, workspace, "zephyr")

    assert [row["name"] for row in payload["projects"]] == ["Zephyr rollout"]
    assert [row["name"] for row in payload["initiatives"]] == ["Zephyr launch"]
    queries = planning_queries(calls)
    assert queries.count(PROJECT_INDEX) == 2, queries
    assert len(queries) == 5, queries


def test_a_matching_document_comment_still_reads_the_parents_it_is_checked_against(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    """A document comment hit pays for the parents read, one more query each of projects and initiatives."""
    seed_document(repositories, workspace)
    comment_id = _comment(repositories, workspace, "The zephyr rollout slips a week")

    calls, payload = measure(client, workspace, "zephyr")

    assert [hit["comment_id"] for hit in payload["comments"]] == [comment_id]
    queries = planning_queries(calls)
    assert queries.count(PROJECT_INDEX) == 3, queries
    assert len(queries) == 7, queries

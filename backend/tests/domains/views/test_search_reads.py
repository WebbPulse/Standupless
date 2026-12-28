"""Search read budget: the workspace-wide lists one search drains are read no more than needed.

Until the planning postings are whole, projects, initiatives and documents are
matched in memory, so each list costs a read of every row. The project,
initiative, document and document comment hits share one read of each list, so a
search lists projects and initiatives once however many kinds it answers. Once
they are whole, a search reads the postings, its hits and one bounded query each
of the newest projects, initiatives and documents, so its reads do not grow with
the workspace.
"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient
from webbpulse.testing import DynamoDBReads, count_dynamodb_reads

from app.common.db.dynamo.documents import DOCUMENT_RECENCY_INDEX, Document, DocumentBody
from app.common.db.dynamo.planning import Initiative, initiative_key
from scripts.backfill_planning_search import index_workspace
from tests.domains.helpers import MEMBER, OWNER, sign_in
from tests.domains.views.conftest import TEAM
from tests.domains.views.test_notify_document_comments import seed_document
from tests.domains.views.test_search_document_comments import _comment
from tests.domains.views.test_search_kinds import PROJECT, _initiative, _project

PROJECT_INDEX = "workspace_id-project_order-index"
"""The index every project list is read from once the project order backfill has run."""

ZEPHYR_DOCUMENT = "01JB000000000000000000DOCZ"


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


def test_a_search_lists_projects_and_initiatives_once(client: TestClient, workspace: str, repositories: Any) -> None:
    """Project, initiative and document hits share one read of each list.

    The three queries are the projects, the initiatives and the documents, once each.
    """
    _project(repositories, workspace, PROJECT, TEAM, name="Zephyr rollout")
    _initiative(repositories, workspace, name="Zephyr launch")

    calls, payload = measure(client, workspace, "zephyr")

    assert [row["name"] for row in payload["projects"]] == ["Zephyr rollout"]
    assert [row["name"] for row in payload["initiatives"]] == ["Zephyr launch"]
    queries = planning_queries(calls)
    assert queries.count(PROJECT_INDEX) == 1, queries
    assert len(queries) == 3, queries


def test_a_matching_document_comment_checks_its_parents_without_listing_them_again(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    """A document comment hit checks its document against the lists the other hits already read."""
    seed_document(repositories, workspace)
    comment_id = _comment(repositories, workspace, "The zephyr rollout slips a week")

    calls, payload = measure(client, workspace, "zephyr")

    assert [hit["comment_id"] for hit in payload["comments"]] == [comment_id]
    queries = planning_queries(calls)
    assert queries.count(PROJECT_INDEX) == 1, queries
    assert len(queries) == 3, queries


def _grow(repositories: Any, workspace: str, first: int, count: int) -> None:
    """Add projects, initiatives and documents that do not match the query, each under its own id."""
    for index in range(first, first + count):
        project_id = f"01JB00000000000000000PJX{index:02d}"
        _project(repositories, workspace, project_id, TEAM, name=f"Quiet project {index}")
        repositories.planning.create_initiative(
            Initiative(
                workspace_id=workspace,
                planning_key=initiative_key(f"01JB00000000000000000INX{index:02d}"),
                initiative_id=f"01JB00000000000000000INX{index:02d}",
                name=f"Quiet initiative {index}",
                created_by=OWNER,
            )
        )
        document_id = f"01JB00000000000000000DCX{index:02d}"
        repositories.documents.create(
            Document(
                workspace_id=workspace,
                document_id=document_id,
                parent_kind="project",
                parent_id=project_id,
                title=f"Quiet notes {index}",
                author_id=OWNER,
                updated_by=OWNER,
            ),
            DocumentBody(workspace_id=workspace, document_id=document_id, parent_kind="project", parent_id=project_id),
        )


def test_posted_search_reads_the_same_however_many_rows_a_workspace_has(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    """Once the planning postings are whole, more rows cost a search no more reads.

    The three planning queries are the newest projects, initiatives and documents, once each.
    """
    _project(repositories, workspace, PROJECT, TEAM, name="Zephyr rollout")
    _initiative(repositories, workspace, name="Zephyr launch")
    repositories.documents.create(
        Document(
            workspace_id=workspace,
            document_id=ZEPHYR_DOCUMENT,
            parent_kind="project",
            parent_id=PROJECT,
            title="Zephyr notes",
            author_id=OWNER,
            updated_by=OWNER,
        ),
        DocumentBody(workspace_id=workspace, document_id=ZEPHYR_DOCUMENT, parent_kind="project", parent_id=PROJECT),
    )
    _grow(repositories, workspace, 0, 2)
    index_workspace(repositories, workspace)
    repositories.search_index.mark_planning_ready()
    repositories.documents.mark_recency_ready()

    small, small_payload = measure(client, workspace, "zephyr")
    _grow(repositories, workspace, 2, 10)
    index_workspace(repositories, workspace)
    large, large_payload = measure(client, workspace, "zephyr")

    for payload in (small_payload, large_payload):
        assert [row["name"] for row in payload["projects"]] == ["Zephyr rollout"]
        assert [row["name"] for row in payload["initiatives"]] == ["Zephyr launch"]
        assert [row["document_id"] for row in payload["documents"]] == [ZEPHYR_DOCUMENT]
    assert (large.count, large.keys) == (small.count, small.keys), (small.snapshot(), large.snapshot())
    assert sorted(planning_queries(large), key=str) == [None, None, DOCUMENT_RECENCY_INDEX]

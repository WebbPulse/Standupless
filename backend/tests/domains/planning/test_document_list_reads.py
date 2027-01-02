"""The workspace documents list reads only the rows its page answers, whatever the workspace holds.

Every DynamoDB read the route makes is recorded by `webbpulse.testing`'s
`count_dynamodb_reads`. Each seeded document carries a thousand search terms, so
the workspace's `document#` prefix outgrows one 1 MB query page at the larger
size, which is the shape that makes a whole-prefix read grow with the workspace.
"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient
from webbpulse.testing import DynamoDBReads, count_dynamodb_reads

from app.common.db.dynamo.documents import (
    DOCUMENT_RECENCY_ATTRIBUTE,
    DOCUMENT_RECENCY_READY_KEY,
    document_body_key,
)
from app.common.db.dynamo.planning import MIGRATION_PARTITION
from scripts.backfill_document_recency_index import run
from tests.domains.helpers import GUEST, MEMBER, OWNER, sign_in
from tests.domains.planning.conftest import OTHER_TEAM, WORKSPACE, seed_project

PAGE = 5

TERMS_PER_DOCUMENT = 1000

ALPHABET = "abcdefghijklmnopqrstuvwxyz"


def _base(workspace: str) -> str:
    """The workspace's API root.

    Args:
        workspace: The workspace id.

    Returns:
        The path every route of the workspace sits under.
    """
    return f"/api/workspaces/{workspace}"


def _word(index: int) -> str:
    """A letters-only word, distinct for every index, long enough to make a heavy term list.

    Args:
        index: Which word to spell.

    Returns:
        A twenty-letter word.
    """
    letters = ""
    value = index
    while True:
        value, digit = divmod(value, len(ALPHABET))
        letters = ALPHABET[digit] + letters
        if value == 0:
            break
    return f"w{letters}".ljust(20, "q")


HEAVY_BODY = " ".join(_word(index) for index in range(TERMS_PER_DOCUMENT))


def _parents(client: TestClient, workspace: str) -> list[tuple[str, str]]:
    """One project, one initiative and the member's team, the parents every seeded document cycles through.

    Args:
        client: The planning client, signed in.
        workspace: The workspace to create them in.

    Returns:
        Each parent's kind and id.
    """
    project_id = seed_project(client, workspace)["project_id"]
    initiative = client.post(f"{_base(workspace)}/initiatives", json={"name": "Grow"})
    assert initiative.status_code == 201, initiative.text
    team_id = project_team(client, workspace, project_id)
    return [("project", project_id), ("initiative", initiative.json()["initiative_id"]), ("team", team_id)]


def project_team(client: TestClient, workspace: str, project_id: str) -> str:
    """The first team of one project.

    Args:
        client: The planning client, signed in.
        workspace: The workspace the project is in.
        project_id: The project.

    Returns:
        The id of the project's first team.
    """
    project = client.get(f"{_base(workspace)}/projects/{project_id}")
    assert project.status_code == 200, project.text
    return str(project.json()["team_ids"][0])


def _seed(client: TestClient, workspace: str, parents: list[tuple[str, str]], count: int, body: str) -> list[str]:
    """Write `count` documents through the route, spread across the parents in turn.

    Args:
        client: The planning client, signed in.
        workspace: The workspace to write in.
        parents: The parents to cycle through.
        count: How many documents to write.
        body: Every document's Markdown.

    Returns:
        The new documents' ids, oldest first.
    """
    ids: list[str] = []
    for index in range(count):
        kind, parent_id = parents[index % len(parents)]
        created = client.post(
            f"{_base(workspace)}/{kind}s/{parent_id}/documents", json={"title": f"Doc {index}", "body": body}
        )
        assert created.status_code == 201, created.text
        ids.append(created.json()["document_id"])
    return ids


def _first_page(client: TestClient, workspace: str) -> tuple[DynamoDBReads, dict[str, Any]]:
    """Read the first page of the workspace documents list, recording its DynamoDB reads.

    Args:
        client: The planning client, signed in.
        workspace: The workspace listed.

    Returns:
        The reads the one list call made, and the page it answered.
    """
    with count_dynamodb_reads() as reads:
        response = client.get(f"{_base(workspace)}/documents", params={"limit": PAGE})
    assert response.status_code == 200, response.text
    return reads, response.json()


def test_a_page_reads_the_same_whatever_the_workspace_holds(client: TestClient, workspace: str) -> None:
    """A page of five makes the same reads at 6 heavy documents as at 66, past one 1 MB query page."""
    sign_in(client, MEMBER)
    parents = _parents(client, workspace)
    _seed(client, workspace, parents, PAGE + 1, HEAVY_BODY)

    small, _ = _first_page(client, workspace)
    _seed(client, workspace, parents, 60, HEAVY_BODY)
    large, page = _first_page(client, workspace)

    print(f"small:\n{small.describe()}\nlarge:\n{large.describe()}")
    large.assert_no_growth_over(small)
    large.assert_at_most(8)
    assert len(page["documents"]) == PAGE
    assert page["next_cursor"]


def _walk(client: TestClient, workspace: str, *, limit: int = 2) -> list[str]:
    """Every document id the workspace list answers, page by page, failing on a repeat.

    Args:
        client: The planning client, signed in.
        workspace: The workspace listed.
        limit: The page size asked for.

    Returns:
        The ids in the order the pages answered them.
    """
    seen: list[str] = []
    cursor: str | None = None
    while True:
        params: dict[str, Any] = {"limit": limit} | ({"cursor": cursor} if cursor else {})
        response = client.get(f"{_base(workspace)}/documents", params=params)
        assert response.status_code == 200, response.text
        page = response.json()
        assert len(page["documents"]) <= limit
        seen.extend(row["document_id"] for row in page["documents"])
        cursor = page["next_cursor"]
        if not cursor:
            break
    assert len(seen) == len(set(seen))
    return seen


def _unmark(repositories: Any) -> None:
    """Remove the backfill marker, as in an environment the backfill has not reached.

    Args:
        repositories: The mocked repositories.
    """
    repositories.documents._repository.delete(
        {"workspace_id": MIGRATION_PARTITION, "planning_key": DOCUMENT_RECENCY_READY_KEY}
    )
    repositories.documents._recency_ready = False


def test_pages_walk_the_whole_list_most_recently_edited_first(client: TestClient, workspace: str) -> None:
    """Small pages answer every document once, newest edit first, and an edit moves a document to the front."""
    sign_in(client, MEMBER)
    ids = _seed(client, workspace, _parents(client, workspace), 7, "Plan")

    assert _walk(client, workspace) == list(reversed(ids))
    unpaged = client.get(f"{_base(workspace)}/documents").json()
    assert [row["document_id"] for row in unpaged["documents"]] == list(reversed(ids))
    assert unpaged["next_cursor"] is None

    edited = client.patch(f"{_base(workspace)}/documents/{ids[0]}", json={"title": "Renamed"})
    assert edited.status_code == 200, edited.text
    assert _walk(client, workspace, limit=3) == [ids[0], *reversed(ids[1:])]


def test_pages_skip_documents_the_caller_cannot_read(client: TestClient, workspace: str) -> None:
    """A guest walks only the documents under their own team, however the hidden ones interleave."""
    sign_in(client, OWNER)
    visible_project = seed_project(client, workspace)["project_id"]
    hidden_project = seed_project(client, workspace, team_id=OTHER_TEAM)["project_id"]
    initiative = client.post(f"{_base(workspace)}/initiatives", json={"name": "Grow"}).json()["initiative_id"]
    parents = [
        ("project", visible_project),
        ("project", hidden_project),
        ("initiative", initiative),
        ("team", OTHER_TEAM),
    ]
    ids = _seed(client, workspace, parents, 12, "Plan")

    sign_in(client, GUEST)

    assert _walk(client, workspace) == list(reversed(ids[0::4]))


def test_a_foreign_cursor_starts_from_the_first_page(client: TestClient, workspace: str) -> None:
    """A cursor minted elsewhere answers the first page rather than an error."""
    sign_in(client, MEMBER)
    ids = _seed(client, workspace, _parents(client, workspace), 3, "Plan")
    foreign = client.get(f"{_base(workspace)}/projects", params={"limit": 1}).json()["next_cursor"]

    page = client.get(f"{_base(workspace)}/documents", params={"limit": 1, "cursor": foreign or "junk"})

    assert page.status_code == 200, page.text
    assert [row["document_id"] for row in page.json()["documents"]] == [ids[-1]]


def test_before_the_backfill_the_list_pages_the_prefix_read(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    """Without the marker the list keeps the prefix read, paged by offset in the same order."""
    _unmark(repositories)
    sign_in(client, MEMBER)
    ids = _seed(client, workspace, _parents(client, workspace), 5, "Plan")

    with count_dynamodb_reads() as reads:
        walked = _walk(client, workspace)

    assert walked == list(reversed(ids))
    assert not any(call.index == "workspace_id-document_recency-index" for call in reads.calls)


def test_the_backfill_stamps_old_rows_and_switches_the_list_onto_the_index(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    """Summaries saved before the index gain `document_recency`, other rows stay out, and the list finds them all."""
    _unmark(repositories)
    sign_in(client, MEMBER)
    ids = _seed(client, workspace, _parents(client, workspace), 4, "Plan")
    table = repositories.documents._repository
    for document_id in ids:
        body = table.get({"workspace_id": WORKSPACE, "planning_key": document_body_key(document_id)})
        assert body is not None
        summary_key = f"document#{body['parent_kind']}#{body['parent_id']}#{document_id}"
        table.remove_attributes({"workspace_id": WORKSPACE, "planning_key": summary_key}, [DOCUMENT_RECENCY_ATTRIBUTE])
    stored = list(table.iter_scan())

    dry = run(repositories.documents, stored, dry_run=True)
    tally = run(repositories.documents, stored, dry_run=False)
    again = run(repositories.documents, list(table.iter_scan()), dry_run=False)
    repositories.documents.mark_recency_ready()

    assert (dry.stamped, tally.stamped, again.stamped) == (4, 4, 0)
    assert again.skipped == 4
    assert all(DOCUMENT_RECENCY_ATTRIBUTE not in item for item in table.iter_scan() if item.get("kind") != "document")
    assert _walk(client, workspace) == list(reversed(ids))


def test_the_backfill_keeps_a_document_edited_after_the_scan(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    """A document saved between the scan and its stamp keeps the recency that save wrote."""
    sign_in(client, MEMBER)
    document_id = _seed(client, workspace, _parents(client, workspace), 1, "Plan")[0]
    table = repositories.documents._repository
    summary = next(item for item in table.iter_scan() if item.get("kind") == "document")
    key = {"workspace_id": WORKSPACE, "planning_key": summary["planning_key"]}
    table.remove_attributes(key, [DOCUMENT_RECENCY_ATTRIBUTE])
    stored = list(table.iter_scan())
    edited = client.patch(f"{_base(workspace)}/documents/{document_id}", json={"title": "Renamed"})
    saved = table.get(key)[DOCUMENT_RECENCY_ATTRIBUTE]

    tally = run(repositories.documents, stored, dry_run=False)

    assert edited.status_code == 200, edited.text
    assert saved != summary[DOCUMENT_RECENCY_ATTRIBUTE]
    assert table.get(key)[DOCUMENT_RECENCY_ATTRIBUTE] == saved
    assert (tally.stamped, tally.changed, tally.unstamped) == (0, 1, 0)

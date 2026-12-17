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

from tests.domains.helpers import MEMBER, sign_in
from tests.domains.planning.conftest import seed_project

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

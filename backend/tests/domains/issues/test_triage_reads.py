"""The triage inbox and its summary read a bounded number of pages, however many issues wait.

Every query the issues table answers on the status index is counted by wrapping
the package repository's query. One team is seeded with far more waiting issues
than the default page size, which is the shape that made the inbox drain its whole
partition and the summary page through it a hundred rows at a time.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from webbpulse.dynamodb import Page, Repository, new_ulid

from app.common.db.dynamo.issues import STATUS_UPDATED_INDEX
from app.common.db.dynamo.team_config import default_triage_settings
from tests.domains.helpers import MEMBER, OWNER, add_team_member, sign_in
from tests.domains.issues.conftest import TEAM, WORKSPACE, create_issue

TRIAGE = f"/api/workspaces/{WORKSPACE}/issues/triage"

WAITING = 250

PAGE = 20


class StatusReads:
    """How many queries the status index was asked for.

    Attributes:
        calls: Queries sent to the status index.
    """

    def __init__(self) -> None:
        """Start the count at zero."""
        self.calls = 0


@pytest.fixture
def status_reads(monkeypatch: pytest.MonkeyPatch) -> StatusReads:
    """Count every query on the status index from here on.

    Args:
        monkeypatch: Pytest's patcher, which restores the query afterwards.

    Returns:
        The running count.
    """
    reads = StatusReads()
    original = Repository.query

    def counted(self: Repository, key_condition: Any, **kwargs: Any) -> Page:
        if kwargs.get("index_name") == STATUS_UPDATED_INDEX:
            reads.calls += 1
        return original(self, key_condition, **kwargs)

    monkeypatch.setattr(Repository, "query", counted)
    return reads


@pytest.fixture
def crowded(client: TestClient, repositories: Any, workspace: str) -> Iterator[list[str]]:
    """`TEAM` with triage on and `WAITING` waiting issues, newest updated first.

    One issue is filed through the route and the rest are copies of it written
    straight to the table, each a second apart, so the inbox order is known.

    Args:
        client: The API client.
        repositories: The table repositories.
        workspace: The seeded workspace id.

    Yields:
        The waiting issue ids, newest updated first.
    """
    repositories.team_config.put_triage_settings(
        default_triage_settings(WORKSPACE, TEAM).model_copy(update={"enabled": True})
    )
    add_team_member(repositories, workspace, TEAM, OWNER, "admin")
    sign_in(client, MEMBER)
    filed = repositories.issues.get(WORKSPACE, create_issue(client, WORKSPACE)["id"])
    ids = [filed.issue_id]
    for offset in range(1, WAITING):
        moment = filed.updated_at - timedelta(seconds=offset)
        copy = filed.model_copy(
            update={
                "issue_id": new_ulid(),
                "number": filed.number + offset,
                "created_at": moment,
                "updated_at": moment,
            }
        )
        repositories.issues.create(copy)
        ids.append(copy.issue_id)
    sign_in(client, OWNER)
    yield ids


def test_the_first_page_is_one_read(client: TestClient, crowded: list[str], status_reads: StatusReads) -> None:
    """The inbox answers its first page from one keyed query, newest updated first."""
    response = client.get(TRIAGE, params={"team_id": TEAM, "limit": PAGE})

    assert response.status_code == 200, response.text
    body = response.json()
    assert [row["id"] for row in body["issues"]] == crowded[:PAGE]
    assert body["next_cursor"] is not None
    assert status_reads.calls == 1


def test_the_cursor_walks_every_waiting_issue_once(client: TestClient, crowded: list[str]) -> None:
    """Following the cursor to the end lists each waiting issue exactly once, in order."""
    seen: list[str] = []
    cursor: str | None = None
    while True:
        params: dict[str, Any] = {"team_id": TEAM, "limit": 100}
        if cursor:
            params["cursor"] = cursor
        body = client.get(TRIAGE, params=params).json()
        seen.extend(row["id"] for row in body["issues"])
        cursor = body["next_cursor"]
        if cursor is None:
            break

    assert seen == crowded


def test_a_foreign_cursor_starts_over(client: TestClient, crowded: list[str]) -> None:
    """A cursor that names no position in this inbox serves the first page rather than an error."""
    response = client.get(TRIAGE, params={"team_id": TEAM, "limit": PAGE, "cursor": "not-a-cursor"})

    assert response.status_code == 200, response.text
    assert [row["id"] for row in response.json()["issues"]] == crowded[:PAGE]


def test_a_sparse_filter_reads_at_most_twice(
    client: TestClient, crowded: list[str], repositories: Any, status_reads: StatusReads
) -> None:
    """When the first read leaves the snoozed list short, one more read takes the rest of the inbox."""
    oldest = repositories.issues.get(WORKSPACE, crowded[-1])
    repositories.issues.replace(oldest.model_copy(update={"snoozed_until": oldest.updated_at + timedelta(days=30)}))
    status_reads.calls = 0

    body = client.get(TRIAGE, params={"team_id": TEAM, "snoozed": True, "limit": PAGE}).json()

    assert [row["id"] for row in body["issues"]] == [crowded[-1]]
    assert body["next_cursor"] is None
    assert status_reads.calls == 2


def test_the_summary_counts_from_one_read_per_team(
    client: TestClient, crowded: list[str], status_reads: StatusReads
) -> None:
    """The summary counts a crowded inbox in full from a single query."""
    summary = client.get(f"{TRIAGE}/summary").json()

    assert summary == {"teams": [{"team_id": TEAM, "count": WAITING}]}
    assert status_reads.calls == 1

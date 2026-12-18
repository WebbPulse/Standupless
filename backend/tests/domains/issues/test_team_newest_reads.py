"""`read_team_newest` reads a team to its budget and no further.

The read walks `ws_team-key_number-index` newest first through `iter_all`, bounded by
`max_items`. A budget within one page is one query, and a budget across pages stops
without reading the page after the one that filled it.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import pytest
from botocore.client import BaseClient
from fastapi.testclient import TestClient

from app.common.db.dynamo import issues as issues_module
from app.common.db.dynamo.client import table_name
from app.common.db.dynamo.tables import ISSUES
from tests.domains.helpers import OWNER, sign_in
from tests.domains.issues.conftest import TEAM, create_issue

HELD = 7


@dataclass
class QueryCount:
    """How many queries the issues table answered inside one `_count_queries` block.

    Attributes:
        requests: The number of `Query` calls on the issues table or its indexes.
    """

    requests: int = 0


@contextmanager
def _count_queries(monkeypatch: pytest.MonkeyPatch) -> Iterator[QueryCount]:
    """Count the queries on the issues table, at the botocore call every read goes through.

    Args:
        monkeypatch: The patcher that owns the wrap and undoes it.

    Yields:
        The tally, filled as the block reads.
    """
    count = QueryCount()
    issues_table = table_name(ISSUES)
    original = BaseClient._make_api_call  # pyright: ignore[reportPrivateUsage]

    def counted(self: BaseClient, operation_name: str, api_params: dict[str, Any]) -> Any:
        """Make the call, and tally it when it is a query on the issues table.

        Args:
            self: The botocore client.
            operation_name: The API operation.
            api_params: The operation's parameters.

        Returns:
            The operation's response, unchanged.
        """
        response = original(self, operation_name, api_params)
        if operation_name == "Query" and api_params.get("TableName") == issues_table:
            count.requests += 1
        return response

    with monkeypatch.context() as patch:
        patch.setattr(BaseClient, "_make_api_call", counted)
        yield count


@pytest.fixture
def seeded(client: TestClient, workspace: str) -> str:
    """The workspace with `HELD` issues in `TEAM`.

    Args:
        client: The issues client.
        workspace: The seeded workspace.

    Returns:
        The workspace id.
    """
    sign_in(client, OWNER)
    for index in range(HELD):
        create_issue(client, workspace, title=f"Issue {index}")
    return workspace


def test_a_budget_within_one_page_is_one_query(repositories: Any, seeded: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """A budget below the page size answers the newest issues from a single query."""
    with _count_queries(monkeypatch) as count:
        rows = repositories.issues.read_team_newest(seeded, TEAM, below=None, max_items=3)

    assert [row.number for row in rows] == [7, 6, 5]
    assert count.requests == 1


def test_a_budget_across_pages_stops_at_the_budget(
    repositories: Any, seeded: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A budget past the page size reads only the pages that fill it."""
    monkeypatch.setattr(issues_module, "TEAM_READ_PAGE", 2)

    with _count_queries(monkeypatch) as count:
        rows = repositories.issues.read_team_newest(seeded, TEAM, below=None, max_items=4)

    assert [row.number for row in rows] == [7, 6, 5, 4]
    assert count.requests == 2


def test_the_walk_reads_the_whole_team_when_the_budget_allows(
    repositories: Any, seeded: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A budget larger than the team answers every issue below `below`, across pages."""
    monkeypatch.setattr(issues_module, "TEAM_READ_PAGE", 2)

    rows = repositories.issues.read_team_newest(seeded, TEAM, below=6, max_items=50)

    assert [row.number for row in rows] == [5, 4, 3, 2, 1]

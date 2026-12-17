"""The default issue list reads about one page per team, whatever the teams hold.

The `updated_desc` page merges each team's `ws_team-updated_at-index` instead of
walking every team's issues, so the issues it reads stay near the page size times
the number of teams as the teams grow. Until the team updated backfill writes its
marker the list keeps the walk, and both paths answer the same issues in the same
order.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import pytest
from botocore.client import BaseClient
from fastapi.testclient import TestClient

from app.common.db.dynamo.client import table_name
from app.common.db.dynamo.issues import TEAM_UPDATED_READY_KEY
from app.common.db.dynamo.planning import MIGRATION_PARTITION
from app.common.db.dynamo.tables import ISSUES
from scripts.backfill_project_order_index import ACTIVE
from scripts.backfill_team_updated_index import index_status, run
from tests.domains.helpers import OWNER, sign_in
from tests.domains.issues.conftest import OTHER_TEAM, TEAM, create_issue

PAGE = 5

TEAMS = 2


@dataclass
class IssueReads:
    """The issue rows the issues table's queries answered inside one `_count_issue_reads` block.

    Attributes:
        rows: Every item a `Query` on the issues table or its indexes returned.
        requests: How many such queries were made.
    """

    rows: int = 0
    requests: int = 0


@contextmanager
def _count_issue_reads(monkeypatch: pytest.MonkeyPatch) -> Iterator[IssueReads]:
    """Count the issue rows read through `Query`, at the botocore call every repository read goes through.

    Args:
        monkeypatch: The patcher that owns the wrap and undoes it.

    Yields:
        The tally, filled as the block reads.
    """
    reads = IssueReads()
    issues_table = table_name(ISSUES)
    original = BaseClient._make_api_call  # pyright: ignore[reportPrivateUsage]

    def counted(self: BaseClient, operation_name: str, api_params: dict[str, Any]) -> Any:
        """Make the call, and tally the rows of a query on the issues table."""
        response = original(self, operation_name, api_params)
        if operation_name == "Query" and api_params.get("TableName") == issues_table:
            reads.requests += 1
            reads.rows += len(response.get("Items", []))
        return response

    with monkeypatch.context() as patch:
        patch.setattr(BaseClient, "_make_api_call", counted)
        yield reads


def _grow(client: TestClient, workspace: str, held: int, per_team: int) -> None:
    """Add issues to both teams, alternating, from `held` each until each holds `per_team`.

    Args:
        client: The issues client, signed in.
        workspace: The workspace grown.
        held: How many issues each team holds already.
        per_team: How many issues each team ends with.
    """
    for n in range(held, per_team):
        create_issue(client, workspace, title=f"Here {n}")
        create_issue(client, workspace, team_id=OTHER_TEAM, title=f"There {n}")


def _measure_first_page(
    client: TestClient, workspace: str, monkeypatch: pytest.MonkeyPatch
) -> tuple[IssueReads, "list[str]"]:
    """Read the default list's first page and count the issue rows it read.

    Returns:
        The page's issue reads and the ids it answered.
    """
    with _count_issue_reads(monkeypatch) as reads:
        response = client.get(f"/api/workspaces/{workspace}/issues", params={"limit": PAGE})
    assert response.status_code == 200, response.text
    return reads, [row["id"] for row in response.json()["issues"]]


def _forget_backfill(repositories: Any) -> None:
    """Drop the team updated marker so the list falls back to the team walk."""
    repositories.planning._repository.delete(
        {"workspace_id": MIGRATION_PARTITION, "planning_key": TEAM_UPDATED_READY_KEY}
    )
    repositories.issues._team_updated_ready = False


def _walk(client: TestClient, workspace: str, **params: Any) -> "list[str]":
    """Every issue id the list answers, three to a page, failing on a repeat.

    Args:
        client: The issues client, signed in.
        workspace: The workspace listed.
        **params: The list's filters and sort.

    Returns:
        The ids in the order the pages answered them.
    """
    seen: "list[str]" = []
    cursor = None
    for _ in range(100):
        query: "dict[str, Any]" = {"limit": 3, **params}
        if cursor:
            query["cursor"] = cursor
        body = client.get(f"/api/workspaces/{workspace}/issues", params=query).json()
        seen.extend(row["id"] for row in body["issues"])
        cursor = body["next_cursor"]
        if not cursor:
            break
    assert cursor is None
    assert len(seen) == len(set(seen))
    return seen


def test_a_default_page_reads_about_a_page_per_team_whatever_the_teams_hold(
    client: TestClient, workspace: str, statuses: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A page of five reads at most six issues per team at 8 issues a team and at 40."""
    sign_in(client, OWNER)
    _grow(client, workspace, 0, 8)
    small, small_page = _measure_first_page(client, workspace, monkeypatch)

    _grow(client, workspace, 8, 40)
    large, large_page = _measure_first_page(client, workspace, monkeypatch)

    assert len(small_page) == len(large_page) == PAGE
    assert small.rows <= TEAMS * (PAGE + 1), small
    assert large.rows <= TEAMS * (PAGE + 1), large
    assert large.rows == small.rows, (small, large)


def test_the_walk_before_the_backfill_reads_every_issue(
    client: TestClient, workspace: str, statuses: Any, repositories: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without the marker a page of five reads every issue of every team, and answers the same page."""
    sign_in(client, OWNER)
    _grow(client, workspace, 0, 40)
    _, indexed_page = _measure_first_page(client, workspace, monkeypatch)

    _forget_backfill(repositories)
    walked, walked_page = _measure_first_page(client, workspace, monkeypatch)

    assert walked.rows >= TEAMS * 40, walked
    assert walked_page == indexed_page


@pytest.mark.parametrize(
    "params",
    [{}, {"reverse": True}, {"priority": "urgent"}, {"team_id": TEAM}, {"reverse": True, "priority": "urgent"}],
    ids=["default", "reverse", "filtered", "one-team", "reverse-filtered"],
)
def test_the_indexed_cursor_answers_what_the_walk_answers(
    client: TestClient, workspace: str, statuses: Any, repositories: Any, params: "dict[str, Any]"
) -> None:
    """Paging off the index answers every issue once, in the walk's order, filtered or reversed."""
    sign_in(client, OWNER)
    for n in range(7):
        create_issue(client, workspace, title=f"Here {n}", priority="urgent" if n % 3 == 0 else "low")
        create_issue(client, workspace, team_id=OTHER_TEAM, title=f"There {n}", priority="urgent" if n % 2 else "low")
    indexed = _walk(client, workspace, **params)

    _forget_backfill(repositories)
    walked = _walk(client, workspace, **params)

    assert indexed == walked
    assert indexed


def test_issues_sharing_an_update_time_page_once_each_in_id_order(
    client: TestClient, workspace: str, statuses: Any, repositories: Any
) -> None:
    """A run of issues stamped with the same `updated_at` straddles pages without a gap or a repeat."""
    sign_in(client, OWNER)
    for n in range(4):
        create_issue(client, workspace, title=f"Here {n}")
        create_issue(client, workspace, team_id=OTHER_TEAM, title=f"There {n}")
    store = repositories.issues._repository
    for item in list(store.iter_scan()):
        if item.get("updated_at"):
            store.put({**item, "updated_at": "2026-01-01T00:00:00+00:00"})
    indexed = _walk(client, workspace)

    _forget_backfill(repositories)
    walked = _walk(client, workspace)

    assert indexed == walked
    assert indexed == sorted(indexed, reverse=True)
    assert len(indexed) == 8


def test_the_backfill_switches_the_list_only_once_the_index_is_active(
    client: TestClient, workspace: str, statuses: Any, repositories: Any
) -> None:
    """A dry run, a building index or an unstamped row leaves the walk; an active index switches it, twice alike."""
    sign_in(client, OWNER)
    create_issue(client, workspace, title="Here")
    _forget_backfill(repositories)
    stored = list(repositories.issues._repository.iter_scan())

    dry = run(repositories.issues, stored, ACTIVE, dry_run=True)
    building = run(repositories.issues, stored, "CREATING", dry_run=False)
    unstamped = run(repositories.issues, [{**stored[0], "updated_at": None}], ACTIVE, dry_run=False)
    repositories.issues._team_updated_ready = False
    assert (dry.rows, dry.unstamped, dry.switched) == (1, 0, False)
    assert not building.switched
    assert (unstamped.unstamped, unstamped.switched) == (1, False)
    assert not repositories.issues.team_updated_ready()

    first = run(repositories.issues, stored, ACTIVE, dry_run=False)
    again = run(repositories.issues, stored, ACTIVE, dry_run=False)
    repositories.issues._team_updated_ready = False
    assert first.switched and again.switched
    assert repositories.issues.team_updated_ready()


def test_the_backfill_reads_the_index_status_off_the_issues_table(repositories: Any) -> None:
    """The status check finds the team updated index on the issues table, active in a fresh environment."""
    assert index_status() == ACTIVE

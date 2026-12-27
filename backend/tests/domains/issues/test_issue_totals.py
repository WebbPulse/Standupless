"""The total an issue list's first page carries, and what it costs to read.

A scope the maintained counts hold is answered exactly from them, past the page,
with no read of the issues table beyond the page itself. A status scope over a
team not yet counted is a bounded `Select=COUNT` on its status partitions. Any
other filter answers the page's own size as a floor. Nothing scans.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

import pytest
from boto3.dynamodb.types import TypeSerializer
from botocore.client import BaseClient
from fastapi.testclient import TestClient

from app.common.db.dynamo.client import table_name
from app.common.db.dynamo.tables import ISSUES
from app.common.issue_counts import move_counts
from tests.domains.helpers import GUEST, OWNER, make_private, sign_in
from tests.domains.issues.conftest import OTHER_TEAM, TEAM, create_issue

_SERIALIZER = TypeSerializer()

COUNTED_FIELDS = (
    "issue_id",
    "workspace_id",
    "team_id",
    "status_id",
    "assignee_id",
    "created_by",
    "project_id",
    "in_triage",
    "private",
)


@dataclass
class Reads:
    """The DynamoDB calls one block made.

    Attributes:
        scans: Every `Scan`, on any table.
        issue_counts: The `Select=COUNT` queries on the issues table.
        issue_queries: Every other query on the issues table.
    """

    scans: list[str] = field(default_factory=list)
    issue_counts: int = 0
    issue_queries: int = 0


@contextmanager
def _reads(monkeypatch: pytest.MonkeyPatch) -> Iterator[Reads]:
    """Tally the reads made inside the block, at the botocore call every repository read goes through.

    Args:
        monkeypatch: The patcher that owns the wrap and undoes it.

    Yields:
        The tally, filled as the block reads.
    """
    reads = Reads()
    issues_table = table_name(ISSUES)
    original = BaseClient._make_api_call  # pyright: ignore[reportPrivateUsage]

    def counted(self: BaseClient, operation_name: str, api_params: dict[str, Any]) -> Any:
        """Make the call and tally it."""
        if operation_name == "Scan":
            reads.scans.append(str(api_params.get("TableName")))
        if operation_name == "Query" and api_params.get("TableName") == issues_table:
            if api_params.get("Select") == "COUNT":
                reads.issue_counts += 1
            else:
                reads.issue_queries += 1
        return original(self, operation_name, api_params)

    with monkeypatch.context() as patch:
        patch.setattr(BaseClient, "_make_api_call", counted)
        yield reads


def _seed(repositories: Any, workspace: str, *teams: str) -> None:
    """Start the named teams' counts at zero, as team creation does."""
    repositories.counters.transact_write(
        [repositories.counters.seed_team_issue_counts_action(workspace, team) for team in teams]
    )


def _count(repositories: Any, workspace: str, issue_ids: list[str]) -> None:
    """Move the counts for each issue as its INSERT stream record would."""
    for issue_id in issue_ids:
        stored = repositories.issues.get(workspace, issue_id)
        assert stored is not None
        image = {"workspace_id": workspace, **stored.model_dump(include=set(COUNTED_FIELDS))}
        record = {
            "eventName": "INSERT",
            "eventID": f"seed-{issue_id}",
            "dynamodb": {
                "NewImage": {name: _SERIALIZER.serialize(value) for name, value in image.items() if value is not None}
            },
        }
        move_counts(repositories, record)


def _list(client: TestClient, workspace: str, **params: Any) -> dict[str, Any]:
    """The issue list's body for one query."""
    response = client.get(f"/api/workspaces/{workspace}/issues", params=params)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture
def issues(client: TestClient, workspace: str, statuses: Any) -> dict[str, list[str]]:
    """Three issues in `TEAM`, two assigned to the owner, and two in `OTHER_TEAM`, created uncounted."""
    sign_in(client, OWNER)
    here = [
        create_issue(client, workspace, title="One", assignee_id=OWNER)["id"],
        create_issue(client, workspace, title="Two", assignee_id=OWNER)["id"],
        create_issue(client, workspace, title="Three", status_id=statuses["started"].status_id)["id"],
    ]
    there = [create_issue(client, workspace, team_id=OTHER_TEAM, title=f"There {n}")["id"] for n in range(2)]
    return {TEAM: here, OTHER_TEAM: there}


@pytest.fixture
def counted(repositories: Any, workspace: str, issues: dict[str, list[str]]) -> dict[str, list[str]]:
    """The same issues with both teams' counts seeded and moved."""
    _seed(repositories, workspace, TEAM, OTHER_TEAM)
    _count(repositories, workspace, [*issues[TEAM], *issues[OTHER_TEAM]])
    return issues


def test_a_team_total_is_exact_past_the_page(
    client: TestClient, workspace: str, statuses: Any, counted: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One page of one issue still says the team holds three, per status, and reads only the counts to say it."""
    with _reads(monkeypatch) as reads:
        body = _list(client, workspace, team_id=TEAM, limit=1)

    assert len(body["issues"]) == 1
    assert (body["total"], body["total_is_lower_bound"]) == (3, False)
    started = statuses["started"].status_id
    assert body["status_totals"][started] == 1
    assert sum(body["status_totals"].values()) == 3
    assert reads.scans == []
    assert reads.issue_counts == 0


def test_the_workspace_total_sums_every_visible_team(client: TestClient, workspace: str, counted: Any) -> None:
    """With no team named the total spans every team the caller may see."""
    assert _list(client, workspace, limit=1)["total"] == 5


def test_a_status_filter_counts_only_that_status(
    client: TestClient, workspace: str, statuses: Any, counted: Any
) -> None:
    """Naming a status narrows the total and the per-status counts to it."""
    started = statuses["started"].status_id
    body = _list(client, workspace, team_id=TEAM, status_id=started, limit=1)

    assert (body["total"], body["total_is_lower_bound"]) == (1, False)
    assert body["status_totals"] == {started: 1}


def test_my_assigned_issues_read_the_assignee_slice(
    client: TestClient, workspace: str, counted: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The My issues tab's total comes from the caller's own assignee rows, without a scan or a count query."""
    with _reads(monkeypatch) as reads:
        body = _list(client, workspace, assignee_id="me", limit=1)

    assert (body["total"], body["total_is_lower_bound"]) == (2, False)
    assert reads.scans == []
    assert reads.issue_counts == 0


def test_a_filter_the_counts_do_not_hold_answers_a_floor(client: TestClient, workspace: str, counted: Any) -> None:
    """A label filter has no count, so the first page's size comes back flagged as a floor."""
    body = _list(client, workspace, team_id=TEAM, label_id=["none"], limit=1)

    assert (body["total"], body["total_is_lower_bound"]) == (1, True)
    assert body["status_totals"] is None


def test_a_single_page_is_its_own_exact_total(client: TestClient, workspace: str, counted: Any) -> None:
    """When everything fits on the first page its size is the total, whatever the filter."""
    body = _list(client, workspace, team_id=TEAM, label_id=["none"])

    assert (body["total"], body["total_is_lower_bound"]) == (3, False)


def test_a_single_page_tallies_its_status_totals_without_reading_a_count(
    client: TestClient, workspace: str, statuses: Any, issues: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A scope list that fits on one page answers its per-status totals from that page, uncounted team or not."""
    started = statuses["started"].status_id
    with _reads(monkeypatch) as reads:
        body = _list(client, workspace, team_id=TEAM)

    assert (body["total"], body["total_is_lower_bound"]) == (3, False)
    assert body["status_totals"][started] == 1
    assert sum(body["status_totals"].values()) == 3
    assert reads.issue_counts == 0


def test_later_pages_carry_no_total(client: TestClient, workspace: str, counted: Any) -> None:
    """The client already holds the total from the first page, so a later one sends none."""
    first = _list(client, workspace, team_id=TEAM, limit=1)

    later = _list(client, workspace, team_id=TEAM, limit=1, cursor=first["next_cursor"])

    assert (later["total"], later["status_totals"]) == (None, None)


def test_an_uncounted_team_counts_its_status_partitions(
    client: TestClient, workspace: str, statuses: Any, issues: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Before the counts are seeded a status filter is counted by DynamoDB, a key read per status, never a scan."""
    named = [statuses["backlog"].status_id, statuses["unstarted"].status_id, statuses["started"].status_id]

    with _reads(monkeypatch) as reads:
        body = _list(client, workspace, team_id=TEAM, status_id=named, limit=1)

    assert (body["total"], body["total_is_lower_bound"]) == (3, False)
    assert reads.scans == []
    assert reads.issue_counts > 0


def test_an_uncounted_team_without_a_status_filter_answers_a_floor(
    client: TestClient, workspace: str, issues: Any
) -> None:
    """With no counts and no status to count by, the first page's size is all the list can say."""
    body = _list(client, workspace, team_id=TEAM, limit=1)

    assert (body["total"], body["total_is_lower_bound"]) == (1, True)


def test_hidden_private_asks_leave_the_total_a_floor(
    client: TestClient, workspace: str, repositories: Any, issues: dict[str, list[str]]
) -> None:
    """A reader outside the team's members sees fewer private asks than are counted, so the total drops them."""
    make_private(repositories, workspace, issues[TEAM][2])
    _seed(repositories, workspace, TEAM, OTHER_TEAM)
    _count(repositories, workspace, issues[TEAM])

    body = _list(client, workspace, team_id=TEAM, limit=1)

    assert (body["total"], body["total_is_lower_bound"]) == (2, True)
    assert body["status_totals"] is None


def test_a_guest_total_spans_only_their_teams(client: TestClient, workspace: str, counted: Any) -> None:
    """The counts are kept per team, so a guest's total sums only the team they belong to."""
    sign_in(client, GUEST)

    assert _list(client, workspace, limit=1)["total"] == 3


def test_an_assignee_grouping_counts_every_group_past_the_page(
    client: TestClient, workspace: str, counted: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Grouped by assignee, one page of one issue still says the owner holds two and one is unassigned."""
    with _reads(monkeypatch) as reads:
        body = _list(client, workspace, team_id=TEAM, totals_by="assignee", limit=1)

    assert len(body["issues"]) == 1
    assert body["group_totals"] == {OWNER: 2, "none": 1}
    assert reads.scans == []
    assert reads.issue_counts == 0


def test_a_project_grouping_puts_issues_without_a_project_under_none(
    client: TestClient, workspace: str, counted: Any
) -> None:
    """No issue has a project, so every counted issue is in the `none` group."""
    body = _list(client, workspace, team_id=TEAM, totals_by="project", limit=1)

    assert body["group_totals"] == {"none": 3}


def test_group_totals_follow_the_status_filter(client: TestClient, workspace: str, statuses: Any, counted: Any) -> None:
    """A status filter narrows each group to the issues in that status."""
    started = statuses["started"].status_id

    body = _list(client, workspace, team_id=TEAM, status_id=started, totals_by="assignee", limit=1)

    assert body["group_totals"] == {"none": 1}


def test_group_totals_sum_every_visible_team(client: TestClient, workspace: str, counted: Any) -> None:
    """With no team named each group sums across the teams the caller may see."""
    body = _list(client, workspace, totals_by="assignee", limit=1)

    assert body["group_totals"] == {OWNER: 2, "none": 3}


def test_a_list_sliced_by_the_grouping_is_one_group(client: TestClient, workspace: str, counted: Any) -> None:
    """My assigned issues grouped by assignee are one group holding the whole total."""
    body = _list(client, workspace, assignee_id="me", totals_by="assignee", limit=1)

    assert body["group_totals"] == {OWNER: 2}


def test_a_list_sliced_by_another_field_has_no_group_totals(client: TestClient, workspace: str, counted: Any) -> None:
    """The counts are never crossed, so assigned issues grouped by project cannot be split."""
    body = _list(client, workspace, assignee_id="me", totals_by="project", limit=1)

    assert body["total"] == 2
    assert body["group_totals"] is None


def test_a_filter_the_counts_do_not_hold_has_no_group_totals(client: TestClient, workspace: str, counted: Any) -> None:
    """A label filter has no count, so no group can be counted either."""
    body = _list(client, workspace, team_id=TEAM, label_id=["none"], totals_by="assignee", limit=1)

    assert body["group_totals"] is None


def test_hidden_private_asks_leave_no_group_totals(
    client: TestClient, workspace: str, repositories: Any, issues: dict[str, list[str]]
) -> None:
    """A reader who cannot see every private ask gets no per-group counts, which would reveal them."""
    make_private(repositories, workspace, issues[TEAM][2])
    _seed(repositories, workspace, TEAM, OTHER_TEAM)
    _count(repositories, workspace, issues[TEAM])

    body = _list(client, workspace, team_id=TEAM, totals_by="assignee", limit=1)

    assert body["group_totals"] is None


def test_a_single_page_tallies_its_group_totals(client: TestClient, workspace: str, issues: Any) -> None:
    """A scope list that fits on one page counts its groups from that page, uncounted team or not."""
    body = _list(client, workspace, team_id=TEAM, totals_by="assignee")

    assert body["group_totals"] == {OWNER: 2, "none": 1}


def test_no_totals_by_answers_no_group_totals(client: TestClient, workspace: str, counted: Any) -> None:
    """Group totals are read only when asked for."""
    assert _list(client, workspace, team_id=TEAM, limit=1)["group_totals"] is None


def test_later_pages_carry_no_group_totals(client: TestClient, workspace: str, counted: Any) -> None:
    """The client keeps page one's group totals, so a later page sends none."""
    first = _list(client, workspace, team_id=TEAM, totals_by="assignee", limit=1)

    later = _list(client, workspace, team_id=TEAM, totals_by="assignee", limit=1, cursor=first["next_cursor"])

    assert later["group_totals"] is None

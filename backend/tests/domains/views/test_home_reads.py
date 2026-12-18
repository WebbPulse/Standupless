"""Workspace home read budget: the DynamoDB calls one home costs do not grow with the workspace.

The home is the first thing every session loads, so its cost is held structurally
rather than by a timing: the same caller's home is read over a workspace of
production shape and over one four times its size, in teams, issues and members,
and over a caller on three teams and on six, and each pair must make the same
number of DynamoDB calls. Every section is read from a per-user index, so the
home reads no team's activity feed, no planning row and no release.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from fastapi.testclient import TestClient
from webbpulse.testing import DynamoDBReads, count_dynamodb_reads

from app.common import issue_keys
from tests.domains.helpers import OWNER, add_member, add_team_member, make_team, make_user, sign_in
from tests.domains.views.conftest import TEAM
from tests.domains.views.test_home import home

TEAMS_PER_SIZE = 10
"""How many teams a workspace of size one has, besides the fixture's two."""

ISSUES_PER_SCOPE_TEAM = 12
"""How many issues each of the caller's teams holds at size one."""

ISSUES_PER_OTHER_TEAM = 2
"""How many issues each team outside the caller's scope holds."""

MEMBERS_PER_SIZE = 6
"""How many extra workspace members a workspace of size one has."""

HOME_READ_BUDGET = 11
"""The most DynamoDB calls one home may make, sign-in checks included."""

UNREAD_TABLES = ("activity", "planning", "releases", "workspaces")
"""Tables the home has no section on, so it never reads them."""


SCOPE = [TEAM, "01JB000000000000000000SCP1", "01JB000000000000000000SCP2"]
"""The caller's own teams, the home's scope at every size."""


def team_id(size: int, index: int) -> str:
    """A stable 26 character team id unique to one size and index."""
    return f"01JB0000000000000000T{size}{index:04d}"


def seed_scope(repositories: Any, workspace: str) -> None:
    """Make the caller a member of the `SCOPE` teams, creating the ones the fixture lacks."""
    for index, team in enumerate(SCOPE):
        if team != TEAM:
            make_team(repositories, workspace, team, f"SC{index}")
        add_team_member(repositories, workspace, team, OWNER, "member")


def seed_issues(
    issues_client: TestClient, repositories: Any, workspace: str, team: str, count: int, mine: bool
) -> None:
    """Create `count` issues in one team, every other one assigned to the caller when `mine`.

    In the caller's teams every fourth issue is moved to done, so the focus has
    finished work to leave out.
    """
    today = date.today()
    statuses = {row.category: row for row in repositories.team_config.list_statuses(workspace, team)}
    for index in range(count):
        body: "dict[str, Any]" = {
            "team_id": team,
            "title": f"Issue {index}",
            "status_id": statuses["started" if index % 3 else "unstarted"].status_id,
        }
        if mine and index % 2 == 0:
            body["assignee_id"] = OWNER
            body["due_date"] = (today + timedelta(days=index % 5 - 2)).isoformat()
        response = issues_client.post(f"/api/workspaces/{workspace}/issues", json=body)
        assert response.status_code == 201, response.text
        if mine and index % 4 == 1:
            shipped = issues_client.patch(
                f"/api/workspaces/{workspace}/issues/{response.json()['id']}",
                json={"status_id": statuses["completed"].status_id},
            )
            assert shipped.status_code == 200, shipped.text


def grow_workspace(repositories: Any, issues_client: TestClient, workspace: str, size: int) -> None:
    """Add `size` times the production-shaped base to the workspace.

    The caller's teams stay the `SCOPE` teams; every other dimension grows:
    teams, the issues in every team, the caller's assigned and finished issues
    and the members.
    """
    others = [team_id(size, index) for index in range(TEAMS_PER_SIZE * size)]
    for index, team in enumerate(others):
        make_team(repositories, workspace, team, f"T{size}{index:03d}")
    for index in range(MEMBERS_PER_SIZE * size):
        user = f"01JB00000000000000000U{size}{index:03d}"
        make_user(repositories, user, f"user{size}-{index}@example.com", f"User {index}")
        add_member(repositories, workspace, user, "member")
        add_team_member(repositories, workspace, SCOPE[index % len(SCOPE)], user, "member")

    sign_in(issues_client, OWNER)
    for team in SCOPE:
        seed_issues(issues_client, repositories, workspace, team, ISSUES_PER_SCOPE_TEAM * size, mine=True)
    for team in others:
        seed_issues(issues_client, repositories, workspace, team, ISSUES_PER_OTHER_TEAM, mine=False)


def measure_home(client: TestClient, workspace: str) -> tuple[DynamoDBReads, "dict[str, Any]"]:
    """Read the caller's home with a cold key cache and count the DynamoDB reads it makes.

    One home is read first and not counted, so the one-off table description a
    fresh process makes is left out of both sizes alike.
    """
    sign_in(client, OWNER)
    home(client, workspace)
    issue_keys.clear()
    with count_dynamodb_reads() as calls:
        payload = home(client, workspace)
    return calls, payload


def table_reads(calls: DynamoDBReads, table: str) -> int:
    """How many of the recorded reads named one table."""
    return sum(1 for call in calls.calls if any(name.endswith(table) for name in call.tables))


def test_home_read_count_does_not_grow_with_the_workspace(
    client: TestClient, issues_client: TestClient, repositories: Any, workspace: str
) -> None:
    """Four times the teams, issues and members cost the home no extra DynamoDB read."""
    seed_scope(repositories, workspace)
    grow_workspace(repositories, issues_client, workspace, 1)
    small, small_home = measure_home(client, workspace)

    grow_workspace(repositories, issues_client, workspace, 4)
    large, large_home = measure_home(client, workspace)

    assert small_home["focus"]["open_count"] > 0
    assert large_home["focus"]["open_count"] > small_home["focus"]["open_count"]
    large.assert_no_growth_over(small)
    assert large.total == small.total, (small.snapshot(), large.snapshot())
    assert large.total <= HOME_READ_BUDGET, large.describe()


WIDER_SCOPE = [f"01JB000000000000000000WSC{index}" for index in range(3)]
"""Three more teams the caller joins, doubling the teams they are on."""


def test_home_costs_the_same_however_many_teams_the_caller_is_on(
    client: TestClient, issues_client: TestClient, repositories: Any, workspace: str
) -> None:
    """Doubling the caller's teams adds no DynamoDB read, and none touches a table home has no section on."""
    seed_scope(repositories, workspace)
    grow_workspace(repositories, issues_client, workspace, 1)
    narrow, _ = measure_home(client, workspace)

    for index, team in enumerate(WIDER_SCOPE):
        make_team(repositories, workspace, team, f"WS{index}")
        add_team_member(repositories, workspace, team, OWNER, "member")
    wide, _ = measure_home(client, workspace)

    assert wide.total == narrow.total, (narrow.describe(), wide.describe())
    for table in UNREAD_TABLES:
        assert table_reads(wide, table) == 0, (table, wide.describe())

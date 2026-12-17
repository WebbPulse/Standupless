"""Workspace home read budget: the DynamoDB calls one home costs do not grow with the workspace.

The home is the first thing every session loads, so its cost is held structurally
rather than by a timing: the same caller's home is read over a workspace of
production shape and over one four times its size, in teams, issues, members,
projects, cycles, updates and releases, and the two reads must make the same
number of DynamoDB calls. The caller's own teams stay fixed, because they are the
home's scope and each one is a section of the page.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any

from fastapi.testclient import TestClient
from webbpulse.testing import DynamoDBReads, count_dynamodb_reads

from app.common import issue_keys
from app.common.db.dynamo.activity import TEAM_FEED_INDEX, Activity, ws_issue
from app.common.db.dynamo.planning import ProjectUpdateRow, project_update_key
from tests.domains.helpers import OWNER, add_member, add_team_member, make_team, make_user, sign_in
from tests.domains.views.conftest import TEAM
from tests.domains.views.test_home import home, make_cycle, make_project, make_release

TEAMS_PER_SIZE = 10
"""How many teams a workspace of size one has, besides the fixture's two."""

ISSUES_PER_SCOPE_TEAM = 12
"""How many issues each of the caller's teams holds at size one."""

ISSUES_PER_OTHER_TEAM = 2
"""How many issues each team outside the caller's scope holds."""

MEMBERS_PER_SIZE = 6
"""How many extra workspace members a workspace of size one has."""

PROJECTS_PER_SIZE = 6
"""How many in-flight projects with a recent update a workspace of size one has."""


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

    In the caller's teams every fourth issue is moved to done, so the shipped
    section has a feed to read and issues to resolve.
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
    teams, the issues in every team, the caller's assigned and shipped issues,
    members, projects with updates, cycles and releases.
    """
    today = date.today()
    now = datetime.now(timezone.utc)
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
    for index, team in enumerate(SCOPE + others):
        suffix = f"{index:03d}{size}"
        make_cycle(
            repositories,
            workspace,
            team,
            f"01JB000000000000000000C{suffix}",
            today - timedelta(days=3),
            today + timedelta(days=4),
        )
        make_release(repositories, workspace, team, f"01JB000000000000000000R{suffix}")

    for index in range(PROJECTS_PER_SIZE * size):
        project = f"01JB0000000000000000P{size}{index:04d}"
        update = f"01JB0000000000000000U{size}{index:04d}"
        make_project(
            repositories,
            workspace,
            project,
            (SCOPE + others)[index % (len(others) + len(SCOPE))],
            last_update_at=now - timedelta(days=1, minutes=index),
        )
        repositories.planning.create_project_update(
            ProjectUpdateRow(
                workspace_id=workspace,
                planning_key=project_update_key(project, update),
                update_id=update,
                project_id=project,
                body="On track.",
                health="on_track",
                author_id=OWNER,
            )
        )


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


def test_home_read_count_does_not_grow_with_the_workspace(
    client: TestClient, issues_client: TestClient, repositories: Any, workspace: str
) -> None:
    """Four times the teams, issues, members and projects cost the home no extra DynamoDB read."""
    seed_scope(repositories, workspace)
    grow_workspace(repositories, issues_client, workspace, 1)
    small, small_home = measure_home(client, workspace)

    grow_workspace(repositories, issues_client, workspace, 4)
    large, large_home = measure_home(client, workspace)

    assert small_home["focus"]["open_count"] > 0
    assert small_home["shipped"]["count"] > 0
    assert len(small_home["cycles"]) == len(SCOPE)
    assert len(large_home["pulse"]) > 0
    assert large_home["shipped"]["count"] > small_home["shipped"]["count"]
    large.assert_no_growth_over(small)
    assert large.total == small.total, (small.snapshot(), large.snapshot())


WIDER_SCOPE = [f"01JB000000000000000000WSC{index}" for index in range(3)]
"""Three more teams the caller joins, doubling the home's scope."""


def team_reads(calls: DynamoDBReads, table: str) -> int:
    """How many of the recorded reads named one table."""
    return sum(1 for call in calls.calls if any(name.endswith(table) for name in call.tables))


def test_statuses_and_cycles_cost_the_same_however_many_teams_are_in_scope(
    client: TestClient, issues_client: TestClient, repositories: Any, workspace: str
) -> None:
    """Doubling the caller's teams adds no read of statuses and no per-team cycle read.

    Every visible team's statuses come from one workspace read of the team
    configuration and the cycles from one workspace read of planning, so only the
    sections that are one read a team by design grow with the scope: what shipped
    reads each team's activity feed, and the releases, which share the planning
    table, read each team's newest few.
    """
    seed_scope(repositories, workspace)
    grow_workspace(repositories, issues_client, workspace, 1)
    narrow, narrow_home = measure_home(client, workspace)

    for index, team in enumerate(WIDER_SCOPE):
        make_team(repositories, workspace, team, f"WS{index}")
        add_team_member(repositories, workspace, team, OWNER, "member")
        make_cycle(
            repositories,
            workspace,
            team,
            f"01JB0000000000000000WCYC{index:02d}",
            date.today() - timedelta(days=1),
            date.today() + timedelta(days=6),
        )
    wide, wide_home = measure_home(client, workspace)

    assert len(wide_home["team_ids"]) == len(narrow_home["team_ids"]) + len(WIDER_SCOPE)
    assert len(wide_home["cycles"]) == len(narrow_home["cycles"]) + len(WIDER_SCOPE)
    assert team_reads(wide, "team_config") == team_reads(narrow, "team_config"), wide.describe()
    assert team_reads(wide, "activity") - team_reads(narrow, "activity") == len(WIDER_SCOPE), wide.describe()
    assert team_reads(wide, "planning") - team_reads(narrow, "planning") == len(WIDER_SCOPE), wide.describe()
    assert wide.total - narrow.total == 2 * len(WIDER_SCOPE), (narrow.describe(), wide.describe())
    assert not [call for call in wide.calls if call.index == "ws_team-target_date-index"], wide.describe()


FEED_TEAMS = [TEAM] + [f"01JB000000000000000000FED{index}" for index in range(7)]
"""Eight teams in the caller's scope, each with a busy week of activity."""


def seed_busy_week(repositories: Any, workspace: str, rows_per_team: int) -> None:
    """Write `rows_per_team` activity rows into each of the `FEED_TEAMS` over the last week.

    Most are edits that are not status changes, as in a busy production team,
    and every tenth is a status change, so the feed's filter keeps a few of them.
    """
    now = datetime.now(timezone.utc)
    for team in FEED_TEAMS:
        rows = [
            Activity(
                ws_issue=ws_issue(workspace, f"01JB0000000000{team[-4:]}I{index:05d}"),
                workspace_id=workspace,
                team_id=team,
                issue_id=f"01JB0000000000{team[-4:]}I{index:05d}",
                actor_id=OWNER,
                kind="field_changed",
                field="status_id" if index % 10 == 0 else "title",
                from_value="before",
                to_value="after",
                created_at=now - timedelta(minutes=9 * index + 1),
            )
            for index in range(rows_per_team)
        ]
        repositories.activity.record_many(rows)


def feed_queries(calls: DynamoDBReads) -> int:
    """How many of the recorded reads were pages of the team feed index."""
    return sum(1 for call in calls.calls if call.index == TEAM_FEED_INDEX)


def test_shipped_feed_reads_one_page_a_team_however_busy_the_week(
    client: TestClient, repositories: Any, workspace: str
) -> None:
    """A week of 1,000 activity rows in each of eight teams costs one feed query a team.

    The feed filters for status changes in DynamoDB, and a page `Limit` counts the
    rows read before that filter, so a small page size would make a busy team's
    week cost one query per hundred rows of any kind.
    """
    for index, team in enumerate(FEED_TEAMS):
        if team != TEAM:
            make_team(repositories, workspace, team, f"FD{index}")
        add_team_member(repositories, workspace, team, OWNER, "member")
    seed_busy_week(repositories, workspace, 1000)

    calls, payload = measure_home(client, workspace)

    assert payload["team_ids"] == sorted(FEED_TEAMS)
    assert feed_queries(calls) == len(FEED_TEAMS), calls.describe()

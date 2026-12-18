"""The team, user, view, cycle, project and pulse tools' happy paths."""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from tests.domains.helpers import ADMIN, GUEST, MEMBER, OWNER
from tests.domains.integrations.conftest import OTHER_TEAM, TEAM, WORKSPACE
from tests.domains.integrations.mcp_tool_helpers import answer, mint_for, refusal
from tests.domains.integrations.test_mcp import tool


def test_get_team_carries_statuses_labels_and_role(
    client: TestClient, repositories: Any, planning: dict[str, str]
) -> None:
    """One team with everything an agent needs before writing in it."""
    secret = mint_for(repositories, MEMBER, ("teams:read",))

    team = answer(tool(client, secret, "get_team", {"team_id": TEAM}))

    assert team["key_prefix"] == "ABC"
    assert team["caller_role"] == "member"
    assert team["statuses"]
    assert [row["label_id"] for row in team["labels"]] == [planning["label_id"]]


def test_list_teams_and_statuses(client: TestClient, repositories: Any, workspace: str) -> None:
    """The team listing and one team's statuses."""
    secret = mint_for(repositories, MEMBER, ("teams:read",))

    teams = answer(tool(client, secret, "list_teams", {}))
    statuses = answer(tool(client, secret, "list_statuses", {"team_id": TEAM}))

    assert {row["team_id"] for row in teams["teams"]} == {TEAM, OTHER_TEAM}
    assert [row["position"] for row in statuses["statuses"]] == sorted(row["position"] for row in statuses["statuses"])


def test_labels_list_and_create(client: TestClient, repositories: Any, planning: dict[str, str]) -> None:
    """An admin adds a label, a member may not, and the listing carries it."""
    admin = mint_for(repositories, ADMIN, ("issues:write", "teams:read", "admin"))
    member = mint_for(repositories, MEMBER, ("issues:write",))

    created = answer(tool(client, admin, "create_label", {"team_id": TEAM, "name": "Bug", "color": "#ff0000"}))
    refused = refusal(tool(client, member, "create_label", {"team_id": TEAM, "name": "Nope", "color": "#00ff00"}))
    listed = answer(tool(client, admin, "list_labels", {"team_id": TEAM}))

    assert created["name"] == "Bug"
    assert "may not write" in refused
    assert {row["name"] for row in listed["labels"]} == {"Bug", "Home label"}


def test_list_users_workspace_and_team(client: TestClient, repositories: Any, workspace: str) -> None:
    """The workspace listing carries every member; a team narrows to its memberships."""
    secret = mint_for(repositories, MEMBER, ("teams:read",))

    everyone = answer(tool(client, secret, "list_users", {}))
    team = answer(tool(client, secret, "list_users", {"team_id": TEAM}))

    assert {row["user_id"] for row in everyone["users"]} == {OWNER, ADMIN, MEMBER, GUEST}
    assert "member@example.com" in {row["email"] for row in everyone["users"]}
    assert [row["user_id"] for row in team["users"]] == [GUEST]


def test_list_views(client: TestClient, repositories: Any, planning: dict[str, str]) -> None:
    """Shared team views are readable, and `mine` leaves them out."""
    secret = mint_for(repositories, MEMBER, ("views:read",))

    everything = answer(tool(client, secret, "list_views", {}))
    mine = answer(tool(client, secret, "list_views", {"scope": "mine"}))

    assert [row["view_id"] for row in everything["views"]] == [planning["view_id"]]
    assert (everything["views"][0]["show_sub_issues"], everything["views"][0]["show_completed"]) == (True, True)
    assert mine["views"] == []


def test_cycles_list_and_get(client: TestClient, repositories: Any, planning: dict[str, str]) -> None:
    """A team's cycles list with derived status, and one reads back by id."""
    secret = mint_for(repositories, MEMBER, ("teams:read",))

    listed = answer(tool(client, secret, "list_cycles", {"team_id": TEAM, "status": "active"}))
    one = answer(tool(client, secret, "get_cycle", {"team_id": TEAM, "cycle_id": planning["cycle_id"]}))

    assert [row["cycle_id"] for row in listed["cycles"]] == [planning["cycle_id"]]
    assert one["status"] == "active"


def test_projects_list_get_and_milestones(client: TestClient, repositories: Any, planning: dict[str, str]) -> None:
    """Projects list, one reads back with its milestones, and milestones list alone."""
    secret = mint_for(repositories, MEMBER, ("teams:read",))

    listed = answer(tool(client, secret, "list_projects", {"team_id": TEAM}))
    one = answer(tool(client, secret, "get_project", {"project_id": planning["project_id"]}))
    milestones = answer(tool(client, secret, "list_project_milestones", {"project_id": planning["project_id"]}))

    assert [row["project_id"] for row in listed["projects"]] == [planning["project_id"]]
    assert [row["milestone_id"] for row in one["milestones"]] == [planning["milestone_id"]]
    assert [row["milestone_id"] for row in milestones["milestones"]] == [planning["milestone_id"]]


def test_projects_create_and_update(client: TestClient, repositories: Any, workspace: str) -> None:
    """A member creates a project on their team and then renames and dates it."""
    secret = mint_for(repositories, MEMBER, ("issues:write",))

    created = answer(tool(client, secret, "create_project", {"name": "Launch", "team_ids": [TEAM]}))
    updated = answer(
        tool(
            client,
            secret,
            "update_project",
            {"project_id": created["project_id"], "name": "Launch v2", "target_date": "2026-12-01", "lead_id": "me"},
        )
    )
    cleared = answer(tool(client, secret, "update_project", {"project_id": created["project_id"], "lead_id": None}))

    assert created["status"] == "backlog"
    assert (updated["name"], updated["target_date"], updated["lead_id"]) == ("Launch v2", "2026-12-01", MEMBER)
    assert cleared["lead_id"] is None


def test_project_activity_lists_what_the_tools_changed(client: TestClient, repositories: Any, workspace: str) -> None:
    """A create, a status move and a new milestone read back through the feed, each by the key's owner."""
    writer = mint_for(repositories, MEMBER, ("projects:write", "milestones:write"))
    reader = mint_for(repositories, MEMBER, ("projects:read",))

    created = answer(tool(client, writer, "create_project", {"name": "Launch", "team_ids": [TEAM]}))
    project_id = created["project_id"]
    answer(tool(client, writer, "update_project", {"project_id": project_id, "status": "in_progress"}))
    answer(tool(client, writer, "create_milestone", {"project_id": project_id, "name": "Beta"}))
    listed = answer(tool(client, reader, "list_project_activity", {"project_id": project_id}))

    kinds = sorted(row["kind"] for row in listed["activity"])
    assert kinds == ["created", "field_changed", "milestone_added"]
    changed = next(row for row in listed["activity"] if row["kind"] == "field_changed")
    assert (changed["field"], changed["from"], changed["to"]) == ("status", "backlog", "in_progress")
    assert {row["actor_id"] for row in listed["activity"]} == {MEMBER}
    assert listed["next_cursor"] is None


def test_projects_carry_health_priority_look_and_members(client: TestClient, repositories: Any, workspace: str) -> None:
    """The Linear project properties are written and cleared through the tools like the route."""
    secret = mint_for(repositories, MEMBER, ("issues:write",))

    created = answer(
        tool(
            client,
            secret,
            "create_project",
            {
                "name": "Styled",
                "team_ids": [TEAM],
                "icon": "rocket",
                "color": "#A855F7",
                "health": "at_risk",
                "priority": "high",
                "member_ids": ["me"],
            },
        )
    )
    cleared = answer(
        tool(
            client,
            secret,
            "update_project",
            {"project_id": created["project_id"], "health": None, "icon": None, "member_ids": []},
        )
    )
    refused = refusal(tool(client, secret, "create_project", {"name": "Bad", "team_ids": [TEAM], "health": "fine"}))

    assert (created["icon"], created["color"], created["health"], created["priority"]) == (
        "rocket",
        "#a855f7",
        "at_risk",
        "high",
    )
    assert created["member_ids"] == [MEMBER]
    assert (cleared["health"], cleared["icon"], cleared["color"], cleared["member_ids"]) == (None, None, "#a855f7", [])
    assert refused


def test_project_updates_are_posted_and_listed_newest_first(
    client: TestClient, repositories: Any, planning: dict[str, str]
) -> None:
    """Posting through the tool sets the project's health, and the feed reads it back."""
    writer = mint_for(repositories, MEMBER, ("issues:write",))
    reader = mint_for(repositories, MEMBER, ("teams:read",))
    project_id = planning["project_id"]

    first = answer(
        tool(
            client, writer, "create_project_update", {"project_id": project_id, "body": "Kickoff", "health": "on_track"}
        )
    )
    second = answer(
        tool(client, writer, "create_project_update", {"project_id": project_id, "body": "Late", "health": "at_risk"})
    )
    refused = refusal(
        tool(client, writer, "create_project_update", {"project_id": project_id, "body": "x", "health": "fine"})
    )
    listed = answer(tool(client, reader, "list_project_updates", {"project_id": project_id}))

    assert (first["health"], first["author_id"]) == ("on_track", MEMBER)
    assert {row["update_id"] for row in listed["updates"]} == {first["update_id"], second["update_id"]}
    assert listed["updates"][0]["created_at"] >= listed["updates"][1]["created_at"]
    assert repositories.planning.get_project(WORKSPACE, project_id).health == "at_risk"
    assert refused


def test_the_pulse_lists_followed_updates_and_follows_change_it(
    client: TestClient, repositories: Any, planning: dict[str, str]
) -> None:
    """A followed project's update reaches the caller's Pulse unread, and unfollowing drops it."""
    poster = mint_for(repositories, ADMIN, ("projects:write",))
    writer = mint_for(repositories, MEMBER, ("projects:write",))
    reader = mint_for(repositories, MEMBER, ("projects:read",))
    project_id = planning["project_id"]

    followed = answer(tool(client, writer, "follow_project", {"project_id": project_id}))
    update = {"project_id": project_id, "body": "Shipped", "health": "on_track"}
    answer(tool(client, poster, "create_project_update", update))
    listed = answer(tool(client, reader, "list_pulse", {}))
    marked = answer(tool(client, writer, "mark_pulse_read", {}))
    after_read = answer(tool(client, reader, "list_pulse", {}))
    unfollowed = answer(tool(client, writer, "unfollow_project", {"project_id": project_id}))
    after_unfollow = answer(tool(client, reader, "list_pulse", {}))

    assert (followed["project_id"], followed["following"], followed["explicit"]) == (project_id, True, True)
    assert [row["body"] for row in listed["items"]] == ["Shipped"]
    assert listed["items"][0]["unread"] is True
    assert listed["unread"] == 1
    assert marked["read_at"]
    assert after_read["unread"] == 0
    assert unfollowed["following"] is False
    assert after_unfollow["items"] == []


def test_the_popular_pulse_reads_through_the_tool(
    client: TestClient, repositories: Any, planning: dict[str, str]
) -> None:
    """The popular scope lists an unfollowed project's update, and an unknown scope is refused."""
    poster = mint_for(repositories, ADMIN, ("projects:write",))
    reader = mint_for(repositories, MEMBER, ("projects:read",))
    update = {"project_id": planning["project_id"], "body": "Shipped", "health": "on_track"}
    answer(tool(client, poster, "create_project_update", update))

    popular = answer(tool(client, reader, "list_pulse", {"scope": "popular"}))

    assert [row["body"] for row in popular["items"]] == ["Shipped"]
    assert popular["next_cursor"] is None
    assert refusal(tool(client, reader, "list_pulse", {"scope": "trending"}))


def test_a_guest_cannot_create_a_project_on_a_team_they_cannot_see(
    client: TestClient, repositories: Any, workspace: str
) -> None:
    """The guest's membership bounds a project write exactly as it bounds the route."""
    secret = mint_for(repositories, GUEST, ("issues:write",))

    refused = refusal(tool(client, secret, "create_project", {"name": "Nope", "team_ids": [OTHER_TEAM]}))

    assert refused

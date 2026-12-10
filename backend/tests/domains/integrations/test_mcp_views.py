"""The saved view and inbox MCP tools: happy paths, role enforcement and identifiers.

Each tool runs the view or inbox route's own `app.common` path, so the refusals
asserted here are the route's: a 404 reads as not visible, a 403 as a credential
that may not write there.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.common.db.dynamo.inbox import Notification, expires_at, inbox_partition
from app.common.db.dynamo.views import SavedView, personal_view_key
from app.common.team_refs import team_not_found_message
from app.domains.integrations.mcp.toolkit import NOT_VISIBLE
from app.domains.integrations.mcp.tools import TOOLS_BY_NAME
from tests.domains.helpers import ADMIN, GUEST, MEMBER, OWNER, add_team_member
from tests.domains.integrations.conftest import OTHER_WORKSPACE, TEAM, WORKSPACE, seed_issue
from tests.domains.integrations.mcp_isolation.views import FOREIGN_NOTIFICATION, seed
from tests.domains.integrations.test_mcp import tool
from tests.domains.integrations.test_mcp_tools import answer, mint_for, refusal

VIEWS = ("views:read", "views:write")

INBOX = ("notifications:read", "notifications:write")

FORBIDDEN_TEXT = "may not write there"

THEIRS = "01N000000000000000000THEIR"


def put_notification(
    repositories: Any, recipient_id: str, notification_id: str, *, minutes: int = 0, kind: str = "assigned"
) -> None:
    """Write one unread inbox row straight in, so no consumer has to run."""
    created_at = datetime.now(timezone.utc) - timedelta(hours=1) + timedelta(minutes=minutes)
    repositories.inbox.create(
        Notification(
            ws_user=inbox_partition(WORKSPACE, recipient_id),
            notification_id=notification_id,
            workspace_id=WORKSPACE,
            kind=kind,
            issue_id="01JB0000000000000000000IS1",
            issue_key="ABC-1",
            issue_title="An issue",
            team_id=TEAM,
            actor_id=OWNER,
            actor_name="Olive Owner",
            recipient_id=recipient_id,
            created_at=created_at,
            unread_at=created_at.isoformat(),
            expires_at=expires_at(created_at),
        )
    )


def personal_view(repositories: Any, owner_id: str, name: str) -> str:
    """One personal view owned by `owner_id`, returning its id."""
    view = SavedView(workspace_id=WORKSPACE, view_key="", name=name, owner_id=owner_id)
    view.view_key = personal_view_key(owner_id, view.view_id)
    repositories.views.create(view)
    return view.view_id


def owners_team_view(client: TestClient, repositories: Any) -> str:
    """A team view on TEAM created by the owner through the tool, returning its id."""
    secret = mint_for(repositories, OWNER, VIEWS)
    return answer(tool(client, secret, "create_view", {"name": "Triage", "team_id": TEAM}))["view_id"]


@pytest.fixture
def inbox(repositories: Any, workspace: str) -> tuple[str, str]:
    """Two unread notifications for the member and one for the owner."""
    put_notification(repositories, MEMBER, "01N0000000000000000000A001", minutes=0)
    put_notification(repositories, MEMBER, "01N0000000000000000000B002", minutes=5)
    put_notification(repositories, OWNER, THEIRS)
    return "01N0000000000000000000A001", "01N0000000000000000000B002"


def test_create_view_personal_and_on_a_team_by_key(client: TestClient, repositories: Any, workspace: str) -> None:
    """A view is personal without a team, and shared on a team named by its key."""
    secret = mint_for(repositories, MEMBER, VIEWS)

    mine = answer(
        tool(
            client,
            secret,
            "create_view",
            {"name": "My bugs", "filter": {"assignee_id": "me", "priority": ["urgent", "high"]}, "layout": "board"},
        )
    )
    shared = answer(tool(client, secret, "create_view", {"name": "Team board", "team_id": "abc"}))

    assert (mine["scope"], mine["owner_id"], mine["layout"], mine["kind"]) == ("personal", MEMBER, "board", "board")
    assert mine["filter"] == {"assignee_id": "me", "priority": ["urgent", "high"]}
    assert (shared["scope"], shared["team_id"]) == ("team", TEAM)


def test_create_view_refuses_what_the_route_refuses(client: TestClient, repositories: Any, workspace: str) -> None:
    """A guest outside a team cannot share a view on it, and a bad filter key is named."""
    guest = mint_for(repositories, GUEST, VIEWS)
    member = mint_for(repositories, MEMBER, VIEWS)

    outside = refusal(tool(client, guest, "create_view", {"name": "Nope", "team_id": "XYZ"}))
    bad_filter = refusal(tool(client, member, "create_view", {"name": "Nope", "filter": {"colour": "red"}}))
    orphan = refusal(tool(client, member, "create_view", {"name": "Nope", "sub_group_by": "label"}))

    assert outside == team_not_found_message("XYZ")
    assert "colour" in bad_filter
    assert "sub_group_by needs group_by" in orphan


def test_update_view_by_name_sets_and_clears_grouping(client: TestClient, repositories: Any, workspace: str) -> None:
    """A view named by its name is patched field by field, and null clears a grouping."""
    secret = mint_for(repositories, MEMBER, VIEWS)
    answer(tool(client, secret, "create_view", {"name": "Mine"}))

    grouped = answer(tool(client, secret, "update_view", {"view_id": "mine", "group_by": "status", "sort": "key_asc"}))
    cleared = answer(tool(client, secret, "update_view", {"view_id": grouped["view_id"], "group_by": None}))
    switch = refusal(tool(client, secret, "update_view", {"view_id": "Mine", "show_completed": None}))

    assert (grouped["group_by"], grouped["sort"], grouped["name"]) == ("status", "key_asc", "Mine")
    assert (cleared["group_by"], cleared["sort"]) == (None, "key_asc")
    assert "show_completed" in switch


def test_a_view_saves_a_project_grouping_and_a_reversed_status_order(
    client: TestClient, repositories: Any, workspace: str
) -> None:
    """The new groupings and the ordering direction pass through create and update."""
    secret = mint_for(repositories, MEMBER, VIEWS)

    created = answer(
        tool(
            client,
            secret,
            "create_view",
            {"name": "Planned", "group_by": "project", "sub_group_by": "cycle", "sort": "status_asc"},
        )
    )
    reversed_view = answer(
        tool(client, secret, "update_view", {"view_id": created["view_id"], "ordering_reversed": True})
    )
    cleared = refusal(tool(client, secret, "update_view", {"view_id": created["view_id"], "ordering_reversed": None}))

    assert (created["group_by"], created["sub_group_by"], created["sort"]) == ("project", "cycle", "status_asc")
    assert created["ordering_reversed"] is False
    assert reversed_view["ordering_reversed"] is True
    assert "ordering_reversed" in cleared


def test_a_view_saves_order_completed_by_recency(client: TestClient, repositories: Any, workspace: str) -> None:
    """The switch defaults off and passes through create and update."""
    secret = mint_for(repositories, MEMBER, VIEWS)

    created = answer(tool(client, secret, "create_view", {"name": "Recent done"}))
    turned = answer(
        tool(client, secret, "update_view", {"view_id": created["view_id"], "order_completed_by_recency": True})
    )

    assert created["order_completed_by_recency"] is False
    assert turned["order_completed_by_recency"] is True


def test_update_view_is_the_owners_or_a_team_admins(client: TestClient, repositories: Any, workspace: str) -> None:
    """A member may not change another's team view; a workspace admin and a team admin may."""
    view_id = owners_team_view(client, repositories)

    member = refusal(
        tool(client, mint_for(repositories, MEMBER, VIEWS), "update_view", {"view_id": view_id, "name": "X"})
    )
    admin = answer(
        tool(client, mint_for(repositories, ADMIN, (*VIEWS, "admin")), "update_view", {"view_id": view_id, "name": "A"})
    )
    add_team_member(repositories, WORKSPACE, TEAM, MEMBER, "admin")
    promoted = answer(
        tool(client, mint_for(repositories, MEMBER, VIEWS), "update_view", {"view_id": view_id, "name": "B"})
    )

    assert FORBIDDEN_TEXT in member
    assert (admin["name"], promoted["name"]) == ("A", "B")


def test_update_view_hands_a_team_view_to_a_member_by_email(
    client: TestClient, repositories: Any, workspace: str
) -> None:
    """The owner hands a team view over by email; a team admin who does not own it may not."""
    view_id = owners_team_view(client, repositories)
    add_team_member(repositories, WORKSPACE, TEAM, MEMBER, "admin")

    refused = refusal(
        tool(client, mint_for(repositories, MEMBER, VIEWS), "update_view", {"view_id": view_id, "owner_id": "me"})
    )
    handed = answer(
        tool(
            client,
            mint_for(repositories, OWNER, VIEWS),
            "update_view",
            {"view_id": view_id, "owner_id": "member@example.com"},
        )
    )

    assert FORBIDDEN_TEXT in refused
    assert handed["owner_id"] == MEMBER


def test_another_members_personal_view_is_not_visible(client: TestClient, repositories: Any, workspace: str) -> None:
    """A personal view is found only by its owner, by id or by name."""
    view_id = personal_view(repositories, OWNER, "Owner only")
    secret = mint_for(repositories, ADMIN, VIEWS)

    by_id = refusal(tool(client, secret, "update_view", {"view_id": view_id, "name": "Taken"}))
    by_name = refusal(tool(client, secret, "delete_view", {"view_id": "Owner only"}))

    assert by_id == NOT_VISIBLE
    assert by_name == NOT_VISIBLE


def test_ambiguous_view_names_ask_for_an_id(client: TestClient, repositories: Any, workspace: str) -> None:
    """Two readable views sharing a name are not guessed between."""
    personal_view(repositories, MEMBER, "Twin")
    personal_view(repositories, MEMBER, "Twin")

    text = refusal(tool(client, mint_for(repositories, MEMBER, VIEWS), "delete_view", {"view_id": "Twin"}))

    assert "view_id" in text


def test_delete_view(client: TestClient, repositories: Any, workspace: str) -> None:
    """The owner deletes their view by name; a guest in the team may not delete the owner's team view."""
    view_id = owners_team_view(client, repositories)
    personal_view(repositories, MEMBER, "Scratch")

    guest = refusal(tool(client, mint_for(repositories, GUEST, VIEWS), "delete_view", {"view_id": view_id}))
    deleted = answer(tool(client, mint_for(repositories, MEMBER, VIEWS), "delete_view", {"view_id": "scratch"}))

    assert FORBIDDEN_TEXT in guest
    assert deleted["deleted"] is True and deleted["name"] == "Scratch"
    assert repositories.views.list_personal(WORKSPACE, MEMBER) == []
    assert TOOLS_BY_NAME["delete_view"].descriptor()["annotations"]["destructiveHint"] is True


def test_list_notifications_reads_only_the_callers_inbox(
    client: TestClient, repositories: Any, inbox: tuple[str, str]
) -> None:
    """Newest first, the caller's own rows only, with the unread count."""
    secret = mint_for(repositories, MEMBER, INBOX)

    listed = answer(tool(client, secret, "list_notifications", {}))
    paged = answer(tool(client, secret, "list_notifications", {"limit": 1}))
    both = refusal(tool(client, secret, "list_notifications", {"unread": True, "snoozed": True}))

    assert [row["notification_id"] for row in listed["notifications"]] == [inbox[1], inbox[0]]
    assert listed["unread_count"] == 2
    assert paged["next_cursor"] and len(paged["notifications"]) == 1
    assert "cannot be combined" in both


def test_mark_read_unread_and_all(client: TestClient, repositories: Any, inbox: tuple[str, str]) -> None:
    """Marking moves only the caller's rows, and another member's id changes nothing."""
    secret = mint_for(repositories, MEMBER, INBOX)

    one = answer(tool(client, secret, "mark_notification_read", {"notification_ids": inbox[0]}))
    foreign = answer(tool(client, secret, "mark_notification_read", {"notification_ids": [THEIRS]}))
    unread = answer(tool(client, secret, "list_notifications", {"unread": True}))
    back = answer(tool(client, secret, "mark_notification_unread", {"notification_ids": [inbox[0]]}))
    everything = answer(tool(client, secret, "mark_all_notifications_read", {}))

    assert (one["updated"], foreign["updated"]) == (1, 0)
    assert [row["notification_id"] for row in unread["notifications"]] == [inbox[1]]
    assert back["updated"] == 1
    assert everything["updated"] == 2
    assert repositories.inbox.get(WORKSPACE, OWNER, THEIRS).unread is True


def test_mark_all_read_keeps_to_the_kinds_named(client: TestClient, repositories: Any, workspace: str) -> None:
    """`kinds` narrows mark all read, so the types left out stay unread."""
    put_notification(repositories, MEMBER, "01N0000000000000000000A001", minutes=0, kind="mentioned")
    put_notification(repositories, MEMBER, "01N0000000000000000000B002", minutes=5, kind="assigned")
    secret = mint_for(repositories, MEMBER, INBOX)

    narrowed = answer(tool(client, secret, "mark_all_notifications_read", {"kinds": "mentioned"}))
    unknown = refusal(tool(client, secret, "mark_all_notifications_read", {"kinds": ["nonsense"]}))

    assert narrowed["updated"] == 1
    assert repositories.inbox.get(WORKSPACE, MEMBER, "01N0000000000000000000A001").unread is False
    assert repositories.inbox.get(WORKSPACE, MEMBER, "01N0000000000000000000B002").unread is True
    assert "Unknown notification kind" in unknown


def test_the_bucket_keeps_to_one_tab_of_the_split_inbox(client: TestClient, repositories: Any, workspace: str) -> None:
    """`bucket` lists or marks only the Priority or Other tab, and the answer counts both."""
    put_notification(repositories, MEMBER, "01N0000000000000000000A001", minutes=0, kind="mentioned")
    put_notification(repositories, MEMBER, "01N0000000000000000000B002", minutes=5, kind="commented")
    secret = mint_for(repositories, MEMBER, INBOX)

    priority = answer(tool(client, secret, "list_notifications", {"bucket": "priority"}))
    other = answer(tool(client, secret, "list_notifications", {"bucket": "other"}))
    unknown = refusal(tool(client, secret, "list_notifications", {"bucket": "starred"}))
    marked = answer(tool(client, secret, "mark_all_notifications_read", {"bucket": "other"}))

    assert [row["notification_id"] for row in priority["notifications"]] == ["01N0000000000000000000A001"]
    assert [row["notification_id"] for row in other["notifications"]] == ["01N0000000000000000000B002"]
    assert (priority["priority_unread_count"], priority["other_unread_count"]) == (1, 1)
    assert priority["priority_inbox"] is True and "mentioned" in priority["priority_kinds"]
    assert "bucket must be one of" in unknown
    assert marked["updated"] == 1
    assert repositories.inbox.get(WORKSPACE, MEMBER, "01N0000000000000000000A001").unread is True


def test_snooze_notification(client: TestClient, repositories: Any, inbox: tuple[str, str]) -> None:
    """A snoozed row leaves the inbox and lists under snoozed; a past or naive moment is refused."""
    secret = mint_for(repositories, MEMBER, INBOX)
    until = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()

    snoozed = answer(tool(client, secret, "snooze_notification", {"notification_ids": inbox[1], "until": until}))
    listed = answer(tool(client, secret, "list_notifications", {}))
    hidden = answer(tool(client, secret, "list_notifications", {"snoozed": True}))
    past = refusal(
        tool(client, secret, "snooze_notification", {"notification_ids": inbox[0], "until": "2020-01-01T00:00:00Z"})
    )
    naive = refusal(
        tool(client, secret, "snooze_notification", {"notification_ids": inbox[0], "until": "2099-01-01T00:00"})
    )

    assert snoozed["updated"] == 1
    assert [row["notification_id"] for row in listed["notifications"]] == [inbox[0]]
    assert [row["notification_id"] for row in hidden["notifications"]] == [inbox[1]]
    assert "future" in past
    assert "timezone" in naive


def test_delete_notification(client: TestClient, repositories: Any, inbox: tuple[str, str]) -> None:
    """The caller deletes their own row; another member's id is not visible."""
    secret = mint_for(repositories, MEMBER, INBOX)

    deleted = answer(tool(client, secret, "delete_notification", {"notification_id": inbox[0]}))
    foreign = refusal(tool(client, secret, "delete_notification", {"notification_id": THEIRS}))

    assert deleted["deleted"] is True
    assert repositories.inbox.get(WORKSPACE, MEMBER, inbox[0]) is None
    assert foreign == NOT_VISIBLE
    assert repositories.inbox.get(WORKSPACE, OWNER, THEIRS) is not None
    assert TOOLS_BY_NAME["delete_notification"].descriptor()["annotations"]["destructiveHint"] is True


def test_delete_all_notifications(client: TestClient, repositories: Any, inbox: tuple[str, str]) -> None:
    """The bulk delete takes the read rows or all of them, and only from the caller's own inbox."""
    secret = mint_for(repositories, MEMBER, INBOX)
    answer(tool(client, secret, "mark_notification_read", {"notification_ids": [inbox[0]]}))

    read = answer(tool(client, secret, "delete_all_notifications", {"read_only": True}))
    after_read = answer(tool(client, secret, "list_notifications", {}))
    everything = answer(tool(client, secret, "delete_all_notifications", {}))
    after_all = answer(tool(client, secret, "list_notifications", {}))
    unknown = refusal(tool(client, secret, "delete_all_notifications", {"kinds": ["nonsense"]}))

    assert read["deleted"] == 1
    assert [row["notification_id"] for row in after_read["notifications"]] == [inbox[1]]
    assert everything["deleted"] == 1
    assert after_all["notifications"] == []
    assert "Unknown notification kind" in unknown
    assert repositories.inbox.get(WORKSPACE, OWNER, THEIRS) is not None
    assert TOOLS_BY_NAME["delete_all_notifications"].descriptor()["annotations"]["destructiveHint"] is True


def test_delete_all_notifications_for_completed_issues_only(
    client: TestClient, repositories: Any, inbox: tuple[str, str]
) -> None:
    """`completed_only` reaches the clear, so rows whose issue is not finished survive it."""
    secret = mint_for(repositories, MEMBER, INBOX)

    cleared = answer(tool(client, secret, "delete_all_notifications", {"completed_only": True}))
    after = answer(tool(client, secret, "list_notifications", {}))

    assert cleared["deleted"] == 0
    assert sorted(row["notification_id"] for row in after["notifications"]) == sorted(inbox)
    schema = TOOLS_BY_NAME["delete_all_notifications"].descriptor()["inputSchema"]["properties"]
    assert schema["completed_only"]["type"] == "boolean"


def test_mark_tools_leave_another_workspaces_notification_alone(
    client: TestClient, repositories: Any, inbox: tuple[str, str]
) -> None:
    """A foreign workspace's id changes nothing there, though the owner holds that inbox too."""
    seed(repositories, OTHER_WORKSPACE, TEAM)
    secret = mint_for(repositories, OWNER, INBOX)
    until = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()

    read = answer(tool(client, secret, "mark_notification_read", {"notification_ids": [FOREIGN_NOTIFICATION]}))
    snoozed = answer(
        tool(client, secret, "snooze_notification", {"notification_ids": [FOREIGN_NOTIFICATION], "until": until})
    )
    answer(tool(client, secret, "mark_all_notifications_read", {}))
    answer(tool(client, secret, "delete_all_notifications", {"include_snoozed": True}))

    stored = repositories.inbox.get(OTHER_WORKSPACE, OWNER, FOREIGN_NOTIFICATION)
    assert (read["updated"], snoozed["updated"]) == (0, 0)
    assert stored.unread is True and not stored.snoozed()


def test_a_view_takes_is_blocked_as_a_json_boolean_and_selects_the_list_rows(
    client: TestClient, repositories: Any, workspace: str
) -> None:
    """create_view and update_view store `is_blocked` as text, and the stored filter selects what list_issues does."""
    blocker = seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS1", "ABC", 1)
    blocked = seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS2", "ABC", 2)
    seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS3", "ABC", 3)
    secret = mint_for(repositories, MEMBER, (*VIEWS, "issues:read", "issues:write"))
    answer(
        tool(
            client,
            secret,
            "create_issue_relation",
            {"issue_id": blocker.issue_id, "type": "blocks", "target_issue_id": blocked.issue_id},
        )
    )

    created = answer(
        tool(client, secret, "create_view", {"name": "Blocked", "team_id": TEAM, "filter": {"is_blocked": True}})
    )
    listed = answer(tool(client, secret, "list_issues", {"team_id": TEAM, "is_blocked": True}))
    from_view = answer(tool(client, secret, "list_issues", {"team_id": TEAM, **created["filter"]}))
    updated = answer(
        tool(client, secret, "update_view", {"view_id": created["view_id"], "filter": {"is_blocked": False}})
    )
    unblocked = answer(tool(client, secret, "list_issues", {"team_id": TEAM, **updated["filter"]}))

    assert created["filter"] == {"is_blocked": "true"}
    assert updated["filter"] == {"is_blocked": "false"}
    assert [row["issue_id"] for row in listed["issues"]] == [blocked.issue_id]
    assert [row["issue_id"] for row in from_view["issues"]] == [blocked.issue_id]
    assert blocked.issue_id not in {row["issue_id"] for row in unblocked["issues"]}
    assert len(unblocked["issues"]) == 2


def test_list_issues_takes_match_and_nested_groups(client: TestClient, repositories: Any, workspace: str) -> None:
    """Match any keeps a row meeting one condition, and a nested group counts as one condition."""
    urgent = seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS1", "ABC", 1)
    low = seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS2", "ABC", 2)
    seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS3", "ABC", 3)
    repositories.issues.replace(urgent.model_copy(update={"priority": "urgent"}))
    repositories.issues.replace(low.model_copy(update={"priority": "low", "assignee_id": MEMBER}))
    secret = mint_for(repositories, MEMBER, ("issues:read",))

    either = answer(
        tool(
            client, secret, "list_issues", {"team_id": TEAM, "match": "any", "priority": "urgent", "assignee_id": "me"}
        )
    )
    grouped = answer(
        tool(
            client,
            secret,
            "list_issues",
            {
                "team_id": TEAM,
                "groups": [
                    {"match": "any", "priority": "urgent", "groups": [{"priority": "low", "assignee_id": "me"}]}
                ],
            },
        )
    )
    deep = refusal(
        tool(
            client,
            secret,
            "list_issues",
            {"team_id": TEAM, "groups": [{"groups": [{"groups": [{"priority": "low"}]}]}]},
        )
    )

    assert {row["issue_id"] for row in either["issues"]} == {urgent.issue_id, low.issue_id}
    assert {row["issue_id"] for row in grouped["issues"]} == {urgent.issue_id, low.issue_id}
    assert "levels deep" in deep


def test_a_project_view_is_saved_listed_and_rearranged(client: TestClient, repositories: Any, workspace: str) -> None:
    """A project view keeps its filter, a patch moves only the named arrangement fields, and list_views narrows."""
    secret = mint_for(repositories, MEMBER, VIEWS)

    created = answer(
        tool(
            client,
            secret,
            "create_view",
            {
                "name": "Roadmap",
                "entity": "projects",
                "filter": {"status": ["planned", "in_progress"], "sub_teams": True},
                "projects_display": {"layout": "timeline", "zoom": "quarter"},
            },
        )
    )
    answer(tool(client, secret, "create_view", {"name": "Bugs"}))
    moved = answer(tool(client, secret, "update_view", {"view_id": "Roadmap", "projects_display": {"group": "lead"}}))
    listed = answer(tool(client, secret, "list_views", {"entity": "projects"}))
    bad = refusal(tool(client, secret, "create_view", {"name": "Nope", "entity": "projects", "filter": {"q": "x"}}))

    assert created["entity"] == "projects"
    assert created["filter"] == {"status": ["planned", "in_progress"], "sub_teams": "true"}
    assert (created["projects_display"]["layout"], created["projects_display"]["zoom"]) == ("timeline", "quarter")
    assert (moved["projects_display"]["group"], moved["projects_display"]["layout"]) == ("lead", "timeline")
    assert [(row["name"], row["entity"]) for row in listed["views"]] == [("Roadmap", "projects")]
    assert listed["views"][0]["projects_display"]["group"] == "lead"
    assert "q" in bad


def test_a_view_groups_by_a_label_group_through_the_tools(
    client: TestClient, repositories: Any, workspace: str
) -> None:
    """The tools take `label_group:<id>` for a grouping and refuse a malformed one."""
    secret = mint_for(repositories, MEMBER, VIEWS)

    created = answer(tool(client, secret, "create_view", {"name": "By area", "group_by": "label_group:grp-area"}))
    updated = answer(
        tool(client, secret, "update_view", {"view_id": created["view_id"], "sub_group_by": "label_group:grp-type"})
    )
    bad = refusal(tool(client, secret, "create_view", {"name": "Nope", "group_by": "label_group:"}))

    assert created["group_by"] == "label_group:grp-area"
    assert updated["sub_group_by"] == "label_group:grp-type"
    assert "group_by" in bad


def test_team_notification_subscription_tools(client: TestClient, repositories: Any, workspace: str) -> None:
    """The member turns team events on by team key and reads them back; a guest cannot reach a team they are outside."""
    secret = mint_for(repositories, MEMBER, VIEWS)

    before = answer(tool(client, secret, "get_team_notification_subscription", {"team_id": "ABC"}))
    after = answer(
        tool(client, secret, "set_team_notification_subscription", {"team_id": "ABC", "issue_created": True})
    )
    read = answer(tool(client, secret, "get_team_notification_subscription", {"team_id": TEAM}))
    cleared = answer(
        tool(client, secret, "set_team_notification_subscription", {"team_id": "ABC", "issue_created": False})
    )
    guest = refusal(
        tool(
            client,
            mint_for(repositories, GUEST, VIEWS),
            "set_team_notification_subscription",
            {"team_id": "XYZ", "triage": True},
        )
    )

    assert before == {"team_id": TEAM, "issue_created": False, "triage": False, "completed": False, "cancelled": False}
    assert after["issue_created"] is True and after["triage"] is False
    assert read == after
    assert cleared["issue_created"] is False
    assert repositories.views.team_subscriptions(WORKSPACE, TEAM) == []
    assert team_not_found_message("XYZ") in guest

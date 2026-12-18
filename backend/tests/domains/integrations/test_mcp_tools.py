"""The issue tools' happy paths, and how MCP changes are attributed.

Each tool reads and writes through the same `app.common` path its HTTP route runs,
so these tests hold the MCP end of that contract: a tool answers what its route
would to the same caller, refuses before reading when the credential lacks its
scope, and never reaches a row of a workspace other than the one its key is bound
to, even for a person who is a member of both.

Each tool's scope refusal and workspace isolation live in the
`test_mcp_tool_scopes_*` and `test_mcp_tool_isolation_*` modules.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.common.db.dynamo.base import utc_now
from app.common.db.dynamo.issues import Issue
from app.common.db.dynamo.planning import Project, project_key
from tests.domains.helpers import MEMBER, OWNER
from tests.domains.integrations.conftest import OTHER_TEAM, TEAM, WORKSPACE, seed_issue
from tests.domains.integrations.mcp_tool_helpers import answer, mint_for, refusal
from tests.domains.integrations.mcp_tool_helpers import seed_planning as seed_planning
from tests.domains.integrations.test_mcp import tool


def test_list_issues_pages_with_a_cursor(client: TestClient, repositories: Any, issue: Issue) -> None:
    """A page of one answers a cursor, and the cursor reaches the next issue."""
    seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS3", "ABC", 2)
    secret = mint_for(repositories, MEMBER, ("issues:read",))

    first = answer(tool(client, secret, "list_issues", {"team_id": TEAM, "limit": 1, "sort": "key_asc"}))
    second = answer(
        tool(
            client,
            secret,
            "list_issues",
            {"team_id": TEAM, "limit": 1, "sort": "key_asc", "cursor": first["next_cursor"]},
        )
    )

    assert [row["issue_key"] for row in first["issues"]] == ["ABC-1"]
    assert [row["issue_key"] for row in second["issues"]] == ["ABC-2"]
    assert second["next_cursor"] is None


def test_list_issues_by_several_projects_fills_its_first_page_past_the_scan_budget(
    client: TestClient, repositories: Any, workspace: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Projects whose issues sit past the first stretch of the walk answer them all on page one, with no cursor.

    With no team named, the first stretch used to read only the unrelated team,
    so the tool answered an empty page with a cursor (STUP-1012, STUP-1041).
    """
    from app.common import issue_writes

    monkeypatch.setattr(issue_writes, "TEAM_SCAN_BUDGET", 2)
    for number in range(1, 4):
        seed_issue(repositories, WORKSPACE, TEAM, f"01JB000000000000000000ISA{number}", "ABC", number)
    projects: list[str] = []
    expected: set[str] = set()
    for index in range(3):
        project = Project(
            workspace_id=WORKSPACE, planning_key="", team_ids=[OTHER_TEAM], name=f"Plan {index}", created_by=OWNER
        )
        project.planning_key = project_key(project.project_id)
        repositories.planning.create_project(project)
        projects.append(project.project_id)
        number = index + 1
        row = seed_issue(repositories, WORKSPACE, OTHER_TEAM, f"01JB000000000000000000ISB{number}", "XYZ", number)
        repositories.issues.replace(row.model_copy(update={"project_id": project.project_id}))
        expected.add(row.issue_id)
    secret = mint_for(repositories, OWNER, ("issues:read",))

    page = answer(tool(client, secret, "list_issues", {"project_id": projects, "fields": ["project_id"]}))

    assert {row["issue_id"] for row in page["issues"]} == expected
    assert page["next_cursor"] is None


def test_list_issues_reverses_the_sort(client: TestClient, repositories: Any, issue: Issue) -> None:
    """`reverse` turns the key order around, the newest number first."""
    seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS3", "ABC", 2)
    secret = mint_for(repositories, MEMBER, ("issues:read",))

    rows = answer(tool(client, secret, "list_issues", {"team_id": TEAM, "sort": "key_asc", "reverse": True}))["issues"]

    assert [row["issue_key"] for row in rows] == ["ABC-2", "ABC-1"]


def test_list_issues_names_the_parent_of_a_sub_issue_listed_apart(
    client: TestClient, repositories: Any, issue: Issue
) -> None:
    """A sub-issue filtered away from its parent still carries the parent's key and title."""
    child = seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS3", "ABC", 2)
    repositories.issues.replace(child.model_copy(update={"parent_id": issue.issue_id}))
    secret = mint_for(repositories, MEMBER, ("issues:read",))

    rows = answer(tool(client, secret, "list_issues", {"team_id": TEAM, "parent_id": issue.issue_id}))["issues"]

    assert [(row["issue_key"], row["parent_key"], row["parent_title"]) for row in rows] == [
        ("ABC-2", "ABC-1", "An issue")
    ]


def test_search_issues_names_the_parent_of_a_sub_issue(client: TestClient, repositories: Any, issue: Issue) -> None:
    """A sub-issue a search finds carries its parent's key and title, even when the parent does not match."""
    child = seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS3", "ABC", 2)
    repositories.issues.replace(child.model_copy(update={"parent_id": issue.issue_id, "title": "A findable step"}))
    secret = mint_for(repositories, MEMBER, ("issues:read",))

    rows = answer(tool(client, secret, "search_issues", {"team_id": TEAM, "query": "findable"}))["issues"]

    assert [(row["issue_key"], row["parent_id"], row["parent_key"], row["parent_title"]) for row in rows] == [
        ("ABC-2", issue.issue_id, "ABC-1", "An issue")
    ]


@pytest.mark.parametrize(
    ("name", "arguments"),
    [("list_issues", {"team_id": TEAM}), ("search_issues", {"team_id": TEAM, "query": "An issue"})],
)
def test_listing_summaries_carry_the_label_ids(
    client: TestClient,
    repositories: Any,
    issue: Issue,
    planning: dict[str, str],
    name: str,
    arguments: dict[str, Any],
) -> None:
    """A labelled issue's summary names its labels by id, so a sweep needs no read per issue."""
    repositories.issues.replace(issue.model_copy(update={"label_ids": [planning["label_id"]]}))
    secret = mint_for(repositories, MEMBER, ("issues:read",))

    rows = answer(tool(client, secret, name, arguments))["issues"]

    assert [(row["issue_key"], row["label_ids"]) for row in rows] == [("ABC-1", [planning["label_id"]])]


def test_list_issues_filters_by_cycle_project_label_and_status(
    client: TestClient, repositories: Any, issue: Issue, planning: dict[str, str]
) -> None:
    """The list filters narrow the same way the HTTP list's do."""
    placed = seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS4", "ABC", 2)
    repositories.issues.replace(
        placed.model_copy(
            update={
                "cycle_id": planning["cycle_id"],
                "project_id": planning["project_id"],
                "label_ids": [planning["label_id"]],
            }
        )
    )
    secret = mint_for(repositories, MEMBER, ("issues:read",))

    for arguments in (
        {"cycle_id": planning["cycle_id"]},
        {"project_id": planning["project_id"]},
        {"label_id": [planning["label_id"]]},
        {"status_category": "backlog", "cycle_id": planning["cycle_id"]},
    ):
        found = answer(tool(client, secret, "list_issues", arguments))
        assert [row["issue_id"] for row in found["issues"]] == [placed.issue_id], arguments

    none = answer(tool(client, secret, "list_issues", {"cycle_id": "none"}))
    assert [row["issue_id"] for row in none["issues"]] == [issue.issue_id]


def test_list_my_issues_answers_only_the_callers(client: TestClient, repositories: Any, issue: Issue) -> None:
    """Only issues assigned to the caller come back."""
    mine = seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS5", "ABC", 2)
    repositories.issues.replace(mine.model_copy(update={"assignee_id": MEMBER}))
    secret = mint_for(repositories, MEMBER, ("issues:read",))

    found = answer(tool(client, secret, "list_my_issues", {}))

    assert [row["issue_id"] for row in found["issues"]] == [mine.issue_id]


def test_get_insights_answers_the_routes_breakdown(client: TestClient, repositories: Any, issue: Issue) -> None:
    """The tool groups the same issues the route would, with names resolved."""
    mine = seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS5", "ABC", 2)
    repositories.issues.replace(mine.model_copy(update={"assignee_id": MEMBER, "priority": "high"}))
    repositories.workspaces.set_billing(WORKSPACE, plan="business")
    secret = mint_for(repositories, MEMBER, ("issues:read",))

    found = answer(tool(client, secret, "get_insights", {"team_id": TEAM, "group_by": "priority"}))

    assert found["total"] == 2
    assert found["group_by"] == "priority"
    assert {group["key"]: group["value"] for group in found["groups"]}["high"] == 1

    refused = tool(client, secret, "get_insights", {"group_by": "mood"}).json()
    assert refused["result"]["isError"] is True


def test_get_insights_needs_business_beyond_the_plain_count(
    client: TestClient, repositories: Any, issue: Issue
) -> None:
    """On Free the tool answers the status tally and refuses any other breakdown with the plan to move to."""
    secret = mint_for(repositories, MEMBER, ("issues:read",))

    counted = answer(tool(client, secret, "get_insights", {"team_id": TEAM, "group_by": "status_category"}))
    text = refusal(tool(client, secret, "get_insights", {"team_id": TEAM, "group_by": "priority"}))

    assert counted["issue_count"] == 1
    assert "Business" in text


def test_get_issue_reads_by_key(client: TestClient, repositories: Any, issue: Issue) -> None:
    """A key such as ABC-1 resolves to the same issue its id does."""
    secret = mint_for(repositories, MEMBER, ("issues:read",))

    found = answer(tool(client, secret, "get_issue", {"issue_key": "ABC-1"}))

    assert found["issue_id"] == issue.issue_id
    assert found["parent_id"] is None


def test_create_issue_places_it_in_a_cycle_project_and_parent(
    client: TestClient, repositories: Any, issue: Issue, planning: dict[str, str]
) -> None:
    """Create takes the parent by key and the cycle, project and milestone by id."""
    secret = mint_for(repositories, MEMBER, ("issues:write",))

    created = answer(
        tool(
            client,
            secret,
            "create_issue",
            {
                "team_id": TEAM,
                "title": "A child",
                "parent_id": "ABC-1",
                "cycle_id": planning["cycle_id"],
                "project_id": planning["project_id"],
                "project_milestone_id": planning["milestone_id"],
                "assignee_id": "me",
                "label_ids": [planning["label_id"]],
            },
        )
    )

    assert created["issue_id"] != issue.issue_id
    assert created["parent_id"] == issue.issue_id
    assert created["cycle_id"] == planning["cycle_id"]
    assert created["project_milestone_id"] == planning["milestone_id"]
    assert created["assignee_id"] == MEMBER


def test_create_issue_refuses_what_the_route_refuses(client: TestClient, repositories: Any, workspace: str) -> None:
    """A payload the route would 422 is a tool error naming the problem."""
    secret = mint_for(repositories, MEMBER, ("issues:write",))

    blank = refusal(tool(client, secret, "create_issue", {"team_id": TEAM, "title": "   "}))
    unknown_cycle = refusal(tool(client, secret, "create_issue", {"team_id": TEAM, "title": "x", "cycle_id": "nope"}))

    assert "title" in blank
    assert "cycle" in unknown_cycle.lower()


def test_update_issue_sets_and_clears_parent_cycle_and_project(
    client: TestClient, repositories: Any, issue: Issue, planning: dict[str, str]
) -> None:
    """A named field is written, a null clears it, and an absent one is left alone."""
    child = seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS6", "ABC", 2)
    secret = mint_for(repositories, MEMBER, ("issues:write",))

    placed = answer(
        tool(
            client,
            secret,
            "update_issue",
            {
                "issue_id": child.issue_id,
                "parent_id": issue.issue_id,
                "cycle_id": planning["cycle_id"],
                "project_id": planning["project_id"],
                "priority": "high",
            },
        )
    )
    cleared = answer(
        tool(
            client,
            secret,
            "update_issue",
            {"issue_id": "ABC-2", "parent_id": None, "cycle_id": None, "project_id": None},
        )
    )

    assert (placed["parent_id"], placed["cycle_id"], placed["project_id"]) == (
        issue.issue_id,
        planning["cycle_id"],
        planning["project_id"],
    )
    assert (cleared["parent_id"], cleared["cycle_id"], cleared["project_id"]) == (None, None, None)
    assert cleared["priority"] == "high"


def test_assign_issue_assigns_and_unassigns(client: TestClient, repositories: Any, issue: Issue) -> None:
    """`me` assigns the caller and a null unassigns."""
    secret = mint_for(repositories, MEMBER, ("issues:write",))

    assigned = answer(tool(client, secret, "assign_issue", {"issue_id": issue.issue_id, "assignee_id": "me"}))
    unassigned = answer(tool(client, secret, "assign_issue", {"issue_id": issue.issue_id, "assignee_id": None}))

    assert assigned["assignee_id"] == MEMBER
    assert unassigned["assignee_id"] is None


def test_list_deleted_issues_and_restore_issue(client: TestClient, repositories: Any, issue: Issue) -> None:
    """A trashed issue is gone from list_issues, listed in the trash with its deleter, and restorable."""
    repositories.issues.soft_delete(issue, OWNER, utc_now())
    secret = mint_for(repositories, OWNER, ("issues:read", "issues:write"))

    hidden = answer(tool(client, secret, "list_issues", {"team_id": TEAM}))
    trash = answer(tool(client, secret, "list_deleted_issues", {"team_id": TEAM}))
    fetched = answer(tool(client, secret, "get_issue", {"issue_key": "ABC-1"}))
    restored = answer(tool(client, secret, "restore_issue", {"issue_id": "ABC-1"}))
    again = answer(tool(client, secret, "restore_issue", {"issue_id": issue.issue_id}))
    listed = answer(tool(client, secret, "list_issues", {"team_id": TEAM}))
    emptied = answer(tool(client, secret, "list_deleted_issues", {"team_id": TEAM}))

    assert issue.issue_id not in {row["issue_id"] for row in hidden["issues"]}
    assert [(row["issue_id"], row["deleted_by"]) for row in trash["issues"]] == [(issue.issue_id, OWNER)]
    assert trash["retention_days"] == 30
    assert fetched["deleted_at"] is not None
    assert restored["deleted_at"] is None
    assert again["deleted_at"] is None
    assert issue.issue_id in {row["issue_id"] for row in listed["issues"]}
    assert emptied["issues"] == []


def test_restore_issue_refuses_someone_who_may_not_delete(client: TestClient, repositories: Any, issue: Issue) -> None:
    """A member who neither created the issue nor administers the team cannot restore it."""
    repositories.issues.soft_delete(issue, OWNER, utc_now())
    secret = mint_for(repositories, MEMBER, ("issues:read", "issues:write"))

    refused = refusal(tool(client, secret, "restore_issue", {"issue_id": "ABC-1"}))

    assert refused
    assert repositories.issues.get(WORKSPACE, issue.issue_id) is None


def test_archive_and_unarchive_issue(client: TestClient, repositories: Any, issue: Issue) -> None:
    """Archiving hides the issue from list_issues until asked for; unarchiving brings it back."""
    secret = mint_for(repositories, MEMBER, ("issues:read", "issues:write"))

    archived = answer(tool(client, secret, "archive_issue", {"issue_id": "ABC-1"}))
    again = answer(tool(client, secret, "archive_issue", {"issue_id": issue.issue_id}))
    hidden = answer(tool(client, secret, "list_issues", {"team_id": TEAM}))
    shown = answer(tool(client, secret, "list_issues", {"team_id": TEAM, "include_archived": True}))
    found = answer(tool(client, secret, "search_issues", {"team_id": TEAM, "query": issue.title}))
    fetched = answer(tool(client, secret, "get_issue", {"issue_key": "ABC-1"}))
    restored = answer(tool(client, secret, "unarchive_issue", {"issue_id": "ABC-1"}))
    listed = answer(tool(client, secret, "list_issues", {"team_id": TEAM}))

    assert archived["archived_at"] is not None
    assert again["archived_at"] == archived["archived_at"]
    assert issue.issue_id not in {row["issue_id"] for row in hidden["issues"]}
    assert issue.issue_id in {row["issue_id"] for row in shown["issues"]}
    assert issue.issue_id in {row["issue_id"] for row in found["issues"]}
    assert fetched["archived_at"] == archived["archived_at"]
    assert restored["archived_at"] is None
    assert issue.issue_id in {row["issue_id"] for row in listed["issues"]}


def test_include_archived_must_be_a_boolean(client: TestClient, repositories: Any, issue: Issue) -> None:
    """A string where a boolean belongs is refused rather than read as true."""
    secret = mint_for(repositories, MEMBER, ("issues:read",))

    assert "include_archived" in refusal(tool(client, secret, "list_issues", {"include_archived": "yes"}))


def test_comments_add_reply_and_list(client: TestClient, repositories: Any, issue: Issue) -> None:
    """A comment and a reply to it list back in order, the reply naming its parent."""
    secret = mint_for(repositories, MEMBER, ("comments:write", "issues:read"))

    top = answer(tool(client, secret, "add_comment", {"issue_id": "ABC-1", "body": "First"}))
    reply = answer(
        tool(
            client,
            secret,
            "add_comment",
            {"issue_id": issue.issue_id, "body": "Second", "parent_comment_id": top["comment_id"]},
        )
    )
    listed = answer(tool(client, secret, "list_comments", {"issue_id": issue.issue_id}))
    nested = refusal(
        tool(
            client,
            secret,
            "add_comment",
            {"issue_id": issue.issue_id, "body": "Third", "parent_comment_id": reply["comment_id"]},
        )
    )

    assert [row["body"] for row in listed["comments"]] == ["First", "Second"]
    assert listed["comments"][1]["parent_comment_id"] == top["comment_id"]
    assert nested


def test_relations_record_both_directions(client: TestClient, repositories: Any, issue: Issue) -> None:
    """`A blocks B` reads back from B as `blocked_by A`."""
    other = seed_issue(repositories, WORKSPACE, TEAM, "01JB0000000000000000000IS7", "ABC", 2)
    secret = mint_for(repositories, MEMBER, ("issues:write", "issues:read"))

    created = answer(
        tool(
            client,
            secret,
            "create_issue_relation",
            {"issue_id": "ABC-1", "type": "blocks", "target_issue_id": "ABC-2"},
        )
    )
    inverse = answer(tool(client, secret, "list_issue_relations", {"issue_id": other.issue_id}))

    assert created["type"] == "blocks"
    assert created["target_issue_key"] == "ABC-2"
    assert [(row["type"], row["target_issue_id"]) for row in inverse["relations"]] == [("blocked_by", issue.issue_id)]


def test_a_change_over_mcp_is_attributed_to_mcp(client: TestClient, repositories: Any, issue: Issue) -> None:
    """An API key used on the MCP endpoint is an MCP client, and history says so."""
    secret = mint_for(repositories, MEMBER, ("issues:write", "issues:read", "comments:write"))

    answer(tool(client, secret, "update_issue", {"issue_id": issue.issue_id, "title": "Renamed by an agent"}))
    answer(tool(client, secret, "add_comment", {"issue_id": issue.issue_id, "body": "From an agent"}))
    feed = answer(tool(client, secret, "list_issue_activity", {"issue_id": issue.issue_id}))
    comments = answer(tool(client, secret, "list_comments", {"issue_id": issue.issue_id}))

    changed = [row for row in feed["activity"] if row["kind"] == "field_changed"]
    assert changed and {row["source"] for row in changed} == {"mcp"}
    assert [row["source"] for row in comments["comments"]] == ["mcp"]


def test_issue_activity_filters_on_the_source(client: TestClient, repositories: Any, issue: Issue) -> None:
    """The activity tool takes the same source filter the route does."""
    secret = mint_for(repositories, MEMBER, ("issues:write", "issues:read"))
    answer(tool(client, secret, "update_issue", {"issue_id": issue.issue_id, "priority": "high"}))

    mcp_rows = answer(tool(client, secret, "list_issue_activity", {"issue_id": issue.issue_id, "source": "mcp"}))
    web_rows = answer(tool(client, secret, "list_issue_activity", {"issue_id": issue.issue_id, "source": "web"}))

    assert [row["kind"] for row in mcp_rows["activity"]] == ["field_changed"]
    assert web_rows["activity"] == []

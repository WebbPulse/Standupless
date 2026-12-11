"""The workspace status and label MCP tools and the team override tools.

They run the routes' `team_workflow` functions and capability checks, so these
hold that a workspace admin manages the shared set, a member cannot, and a team
admin hides or renames an inherited record in one team only.
"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from app.domains.integrations.mcp.transport import INSUFFICIENT_SCOPE
from tests.domains.helpers import ADMIN, MEMBER
from tests.domains.integrations.conftest import WORKSPACE
from tests.domains.integrations.test_mcp import tool
from tests.domains.integrations.test_mcp_tools import answer, mint_for, refusal


def test_a_workspace_admin_manages_the_shared_statuses(client: TestClient, repositories: Any, workspace: str) -> None:
    """Create, rename by name and list the workspace set; every team then carries it."""
    secret = mint_for(repositories, ADMIN, ("statuses:write", "statuses:read", "admin"))

    created = answer(tool(client, secret, "create_workspace_status", {"name": "Review", "category": "started"}))
    renamed = answer(tool(client, secret, "update_workspace_status", {"status": "review", "name": "QA"}))
    listed = answer(tool(client, secret, "list_workspace_statuses", {}))
    team_rows = answer(tool(client, secret, "list_statuses", {"team_id": "ABC"}))["statuses"]

    assert created["scope"] == "workspace"
    assert renamed["name"] == "QA"
    assert [row["status_id"] for row in listed["statuses"]] == [created["status_id"]]
    assert created["status_id"] in {row["status_id"] for row in team_rows}


def test_a_member_cannot_write_the_shared_set(client: TestClient, repositories: Any, workspace: str) -> None:
    """Workspace writes hold the route's admin capability, and need `admin` beside the write scope."""
    member = mint_for(repositories, MEMBER, ("labels:write", "labels:read"))
    admin = mint_for(repositories, ADMIN, ("labels:write",))
    body = {"name": "Bug", "color": "#eb5757"}

    assert tool(client, member, "create_workspace_label", body).json()["error"]["code"] == INSUFFICIENT_SCOPE
    assert tool(client, admin, "create_workspace_label", body).json()["error"]["code"] == INSUFFICIENT_SCOPE
    assert repositories.team_config.list_workspace_labels(WORKSPACE) == []


def test_a_team_admin_overrides_an_inherited_label(client: TestClient, repositories: Any, workspace: str) -> None:
    """Rename, hide and reset in one team, leaving the other team's view alone."""
    owner = mint_for(repositories, ADMIN, ("labels:write", "labels:read", "admin"))
    label = answer(tool(client, owner, "create_workspace_label", {"name": "Bug", "color": "#eb5757"}))

    renamed = answer(tool(client, owner, "override_team_label", {"team_id": "ABC", "label": "Bug", "name": "Defect"}))
    hidden = answer(tool(client, owner, "override_team_label", {"team_id": "ABC", "label": "Defect", "hidden": True}))
    listed = answer(tool(client, owner, "list_labels", {"team_id": "ABC"}))["labels"]
    reset = answer(tool(client, owner, "reset_team_label_override", {"team_id": "ABC", "label": label["label_id"]}))

    assert (renamed["name"], renamed["inherited_name"]) == ("Defect", "Bug")
    assert hidden["hidden"] is True
    assert label["label_id"] not in {row["label_id"] for row in listed}
    assert (reset["name"], reset["hidden"]) == ("Bug", False)


def test_a_team_status_takes_no_override(client: TestClient, repositories: Any, workspace: str) -> None:
    """Only inherited records can be hidden or renamed."""
    secret = mint_for(repositories, ADMIN, ("statuses:write", "admin"))
    message = refusal(
        tool(client, secret, "override_team_status", {"team_id": "ABC", "status": "Done", "hidden": True})
    )
    assert "inherited" in message


def test_workspace_label_tools_take_a_group(client: TestClient, repositories: Any, workspace: str) -> None:
    """A workspace label joins a group by name and leaves it with an empty group, and teams inherit both."""
    owner = mint_for(repositories, ADMIN, ("labels:write", "labels:read", "admin"))
    group = answer(
        tool(client, owner, "create_workspace_label", {"name": "Type", "color": "#eb5757", "is_group": True})
    )
    child = answer(tool(client, owner, "create_workspace_label", {"name": "Bug", "color": "#eb5757", "group": "type"}))
    team_rows = answer(tool(client, owner, "list_labels", {"team_id": "ABC"}))["labels"]
    ungrouped = answer(tool(client, owner, "update_workspace_label", {"label": "Type/Bug", "group": ""}))
    regrouped = answer(tool(client, owner, "update_workspace_label", {"label": "Bug", "group": "Type"}))

    assert group["is_group"] is True
    assert child["parent_id"] == group["label_id"]
    assert {row["label_id"]: row["parent_id"] for row in team_rows}[child["label_id"]] == group["label_id"]
    assert ungrouped["parent_id"] is None
    assert regrouped["parent_id"] == group["label_id"]


def test_merge_workspace_labels_needs_admin_and_folds_the_label(
    client: TestClient, repositories: Any, workspace: str
) -> None:
    """A workspace admin merges one workspace label into another by name; a member may not."""
    owner = mint_for(repositories, ADMIN, ("labels:write", "labels:read", "admin"))
    member = mint_for(repositories, MEMBER, ("labels:write", "admin"))
    bug = answer(tool(client, owner, "create_workspace_label", {"name": "Bug", "color": "#eb5757"}))
    answer(tool(client, owner, "create_workspace_label", {"name": "Defect", "color": "#eb5757"}))

    refused = tool(client, member, "merge_workspace_labels", {"label": "Defect", "into": "Bug"})
    merged = answer(tool(client, owner, "merge_workspace_labels", {"label": "defect", "into": "bug"}))

    assert refused.json()["error"]["code"] == INSUFFICIENT_SCOPE
    assert merged["complete"] is True
    assert merged["target"]["label_id"] == bug["label_id"]
    assert [row.label_id for row in repositories.team_config.list_workspace_labels(WORKSPACE)] == [bug["label_id"]]


def test_the_status_tools_carry_a_description(client: TestClient, repositories: Any, workspace: str) -> None:
    """Create, update and override statuses with a description, and a null clears it."""
    secret = mint_for(repositories, ADMIN, ("statuses:write", "statuses:read", "admin"))

    shared = answer(
        tool(
            client,
            secret,
            "create_workspace_status",
            {"name": "Review", "category": "started", "description": "Waiting on a reviewer"},
        )
    )
    reworded = answer(
        tool(client, secret, "update_workspace_status", {"status": "Review", "description": "Waiting on review"})
    )
    own = answer(
        tool(
            client,
            secret,
            "create_status",
            {"team_id": "ABC", "name": "Staging", "category": "started", "description": "Merged into staging"},
        )
    )
    cleared = answer(
        tool(client, secret, "update_status", {"team_id": "ABC", "status": "Staging", "description": None})
    )
    local = answer(
        tool(
            client,
            secret,
            "override_team_status",
            {"team_id": "ABC", "status": "Review", "description": "Two approvals needed"},
        )
    )

    assert shared["description"] == "Waiting on a reviewer"
    assert reworded["description"] == "Waiting on review"
    assert own["description"] == "Merged into staging"
    assert cleared["description"] is None
    assert (local["description"], local["inherited_description"]) == ("Two approvals needed", "Waiting on review")

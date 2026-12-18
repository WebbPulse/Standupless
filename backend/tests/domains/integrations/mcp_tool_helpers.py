"""Shared helpers for the MCP tool tests: keys, answers, seeded rows and per-tool arguments."""

from __future__ import annotations

import json
from typing import Any

from app.common.api.schemas.teams import LabelCreate
from app.common.db.dynamo.planning import Cycle, Project, ProjectMilestone, cycle_key, milestone_key, project_key
from app.common.db.dynamo.views import SavedView, team_view_key
from app.common.labels import create_label
from app.domains.integrations.mcp.tools import TOOLS_BY_NAME
from tests.domains.helpers import OWNER
from tests.domains.integrations.conftest import WORKSPACE
from tests.domains.integrations.mcp_isolation import AREA_ARGUMENTS

FOREIGN_TEAM = "01JB000000000000000000PRJ9"

FOREIGN_ISSUE = "01JB0000000000000000000IS9"

SECRET_WORD = "Classified"


def mint_for(repositories: Any, user_id: str, scopes: tuple[str, ...], tenant_id: str = WORKSPACE) -> str:
    """One API key bound to one workspace, returning its plaintext."""
    from webbpulse.identity.api_keys import mint as mint_key

    return mint_key(
        user_id=user_id,
        tenant_id=tenant_id,
        scopes=scopes,
        name="A tools key",
        store=repositories.api_keys,
        created_by=OWNER,
    ).plaintext


def answer(response: Any) -> Any:
    """The parsed JSON a successful tool call answered."""
    body = response.json()
    assert "error" not in body, body
    assert body["result"]["isError"] is False, body
    return json.loads(body["result"]["content"][0]["text"])


def refusal(response: Any) -> str:
    """The text of a tool call that ran and refused."""
    body = response.json()
    assert "error" not in body, body
    assert body["result"]["isError"] is True, body
    return body["result"]["content"][0]["text"]


def seed_planning(repositories: Any, workspace_id: str, team_id: str, name: str) -> dict[str, str]:
    """One label, cycle, project, milestone and shared view on a team, named `name`."""
    label = create_label(repositories, workspace_id, team_id, LabelCreate(name=f"{name} label", color="#5e6ad2"))
    cycle = Cycle(
        workspace_id=workspace_id,
        planning_key="",
        team_id=team_id,
        name=f"{name} cycle",
        start_date="2026-01-01",
        end_date="2099-12-31",
        created_by=OWNER,
    )
    cycle.planning_key = cycle_key(team_id, cycle.cycle_id)
    repositories.planning.create_cycle(cycle)
    project = Project(
        workspace_id=workspace_id,
        planning_key="",
        team_ids=[team_id],
        name=f"{name} project",
        created_by=OWNER,
    )
    project.planning_key = project_key(project.project_id)
    repositories.planning.create_project(project)
    milestone = ProjectMilestone(
        workspace_id=workspace_id,
        planning_key="",
        project_id=project.project_id,
        name=f"{name} milestone",
        sort_order="V",
        created_by=OWNER,
    )
    milestone.planning_key = milestone_key(project.project_id, milestone.milestone_id)
    repositories.planning.create_milestone(milestone)
    view = SavedView(
        workspace_id=workspace_id,
        view_key="",
        name=f"{name} view",
        team_id=team_id,
        owner_id=OWNER,
    )
    view.view_key = team_view_key(team_id, view.view_id)
    repositories.views.create(view)
    return {
        "label_id": label.label_id,
        "cycle_id": cycle.cycle_id,
        "project_id": project.project_id,
        "milestone_id": milestone.milestone_id,
        "view_id": view.view_id,
    }


def foreign_arguments(name: str, foreign: dict[str, str], home_issue: str) -> dict[str, Any]:
    """Arguments naming the other workspace's rows, one set per tool.

    A tool missing here fails with a `KeyError`, so a new tool cannot skip its
    isolation case.
    """
    team = foreign["team_id"]
    issue = foreign["issue_id"]
    merged: dict[str, dict[str, Any]] = {
        "list_issues": {"team_id": team},
        "list_my_issues": {"team_id": team},
        "get_insights": {"team_id": team},
        "search_issues": {"team_id": team, "query": SECRET_WORD},
        "get_issue": {"issue_id": issue},
        "create_issue": {"team_id": team, "title": "Should not land"},
        "update_issue": {"issue_id": issue, "title": "Should not land"},
        "assign_issue": {"issue_id": issue, "assignee_id": "me"},
        "archive_issue": {"issue_id": issue},
        "unarchive_issue": {"issue_id": issue},
        "restore_issue": {"issue_id": issue},
        "list_deleted_issues": {"team_id": team},
        "move_issue": {"issue_id": issue, "team_id": team},
        "duplicate_issue": {"issue_id": issue},
        "convert_issue_to_project": {"issue_id": issue},
        "list_comments": {"issue_id": issue},
        "add_comment": {"issue_id": issue, "body": "Should not land"},
        "list_github_thread_targets": {"issue_id": issue},
        "sync_comment_thread": {"issue_id": issue, "comment_id": "01M0000000000000000000000"},
        "unsync_comment_thread": {"issue_id": issue, "comment_id": "01M0000000000000000000000"},
        "resolve_comment_thread": {"issue_id": issue, "comment_id": "01M0000000000000000000000"},
        "unresolve_comment_thread": {"issue_id": issue, "comment_id": "01M0000000000000000000000"},
        "list_issue_relations": {"issue_id": issue},
        "list_issue_activity": {"issue_id": issue},
        "list_issue_description_versions": {"issue_id": issue},
        "restore_issue_description": {"issue_id": issue, "version_id": "01M0000000000000000000000"},
        "create_issue_relation": {"issue_id": home_issue, "type": "blocks", "target_issue_id": issue},
        "list_teams": {},
        "get_team": {"team_id": team},
        "list_statuses": {"team_id": team},
        "list_labels": {"team_id": team},
        "create_label": {"team_id": team, "name": "Should not land", "color": "#000000"},
        "list_users": {"team_id": team},
        "list_views": {"scope": "team", "team_id": team},
        "list_cycles": {"team_id": team},
        "get_cycle": {"team_id": team, "cycle_id": foreign["cycle_id"]},
        "list_projects": {"team_id": team},
        "get_project": {"project_id": foreign["project_id"]},
        "create_project": {"name": "Should not land", "team_ids": [team]},
        "update_project": {"project_id": foreign["project_id"], "name": "Should not land"},
        "list_project_milestones": {"project_id": foreign["project_id"]},
        "list_project_relations": {"project_id": foreign["project_id"]},
        "create_project_relation": {
            "project_id": foreign["project_id"],
            "type": "blocks",
            "target_project_id": foreign["project_id"],
        },
        "delete_project_relation": {"project_id": foreign["project_id"], "target_project_id": foreign["project_id"]},
        "list_project_updates": {"project_id": foreign["project_id"]},
        "list_project_activity": {"project_id": foreign["project_id"]},
        "create_project_update": {
            "project_id": foreign["project_id"],
            "body": "Should not land",
            "health": "off_track",
        },
    }
    for area in AREA_ARGUMENTS:
        merged.update(area(foreign, home_issue))
    return merged[name]


SCOPE_PARTS = 4
"""How many modules the per-tool scope refusal sweep is split across."""

ISOLATION_PARTS = 8
"""How many modules the per-tool workspace isolation sweep is split across; its cases cost more."""


def tool_names_part(index: int, parts: int) -> list[str]:
    """One contiguous slice of the sorted tool names, for one module of a per-tool sweep.

    The slices of every index from 0 to `parts - 1` together hold every tool
    exactly once, so splitting a sweep across modules cannot drop a tool.

    Args:
        index: Which slice, from 0 to `parts - 1`.
        parts: How many slices the sweep is split into.

    Returns:
        The tool names in that slice, sorted.
    """
    names = sorted(TOOLS_BY_NAME)
    return names[index * len(names) // parts : (index + 1) * len(names) // parts]

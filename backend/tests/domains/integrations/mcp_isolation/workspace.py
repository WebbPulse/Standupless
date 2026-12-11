"""Isolation arguments for the workspace settings, members, invites, export, import and audit log MCP tools."""

from __future__ import annotations

from typing import Any

from app.common.db.dynamo.invites import Invite, default_expiry, hash_token, new_invite_id
from app.common.db.dynamo.users import User
from tests.domains.helpers import OUTSIDER, OWNER, add_member

FOREIGN_INVITE_EMAIL = "classified-invitee@example.com"

FOREIGN_EXPORT_ID = "01JB0000000000000000EXPRT9"

FOREIGN_DOMAIN = "classified-domain.example"

FOREIGN_AGENT_ID = "classified-agent-0000"

FOREIGN_IMPORT_ID = "01JB0000000000000000IMPRT9"

ISOLATION_LINEAR_KEY = "lin_api_isolation_fake_0000000000000000"

ISOLATION_SHORTCUT_TOKEN = "00000000-0000-4000-8000-0000000150a7"
ISOLATION_ASANA_TOKEN = "2/isolation/fake:0000000000000000"

ISOLATION_JIRA_SIGNIN = {
    "site_url": "https://isolation-example.atlassian.net",
    "email": "isolation@example.com",
    "token": "fake-jira-isolation-token-0000",
}

ANSWERS_AT_HOME: frozenset[str] = frozenset(
    {
        "get_workspace",
        "update_workspace",
        "update_workspace_display_defaults",
        "list_workspace_members",
        "list_agents",
        "list_invites",
        "invite_member",
        "export_workspace",
        "list_workspace_exports",
        "list_approved_domains",
        "remove_approved_domain",
        "list_audit_events",
        "list_github_import_repositories",
        "set_my_status",
    }
)


def seed(repositories: Any, workspace_id: str, team_id: str) -> dict[str, str]:
    """One outstanding invite and one approved domain in the other workspace, and the member only it holds."""
    invite = repositories.invites.create(
        Invite(
            workspace_id=workspace_id,
            invite_id=new_invite_id(),
            email=FOREIGN_INVITE_EMAIL,
            role="member",
            invited_by=OWNER,
            token_hash=hash_token("a-foreign-invite-token"),
            expires_at=default_expiry(),
        )
    )
    repositories.memberships.add_approved_domain(workspace_id, FOREIGN_DOMAIN, added_by=OWNER)
    repositories.users.create(
        User(id=FOREIGN_AGENT_ID, email=f"agent-{FOREIGN_AGENT_ID}@agents.standupless.invalid", kind="app")
    )
    add_member(repositories, workspace_id, FOREIGN_AGENT_ID, "app")
    return {"invite_id": invite.invite_id, "member_id": OUTSIDER, "agent_id": FOREIGN_AGENT_ID}


def arguments(foreign: dict[str, str], home_issue: str) -> dict[str, dict[str, Any]]:
    """Arguments naming the other workspace's rows, one set per tool."""
    return {
        "get_workspace": {},
        "update_workspace": {"name": "Isolation rename"},
        "update_workspace_display_defaults": {"projects_display": {"layout": "board"}},
        "list_workspace_members": {},
        "list_agents": {},
        "get_agent": {"agent_id": foreign["agent_id"]},
        "update_agent": {"agent_id": foreign["agent_id"], "aliases": ["isolated"]},
        "list_invites": {},
        "invite_member": {"email": "isolation@example.com", "role": "member"},
        "update_member_role": {"user": foreign["member_id"], "role": "admin"},
        "remove_member": {"user": foreign["member_id"]},
        "suspend_member": {"user": foreign["member_id"]},
        "reactivate_member": {"user": foreign["member_id"]},
        "revoke_invite": {"invite": foreign["invite_id"]},
        "export_workspace": {},
        "list_workspace_exports": {},
        "get_workspace_export": {"export_id": FOREIGN_EXPORT_ID},
        "list_approved_domains": {},
        "add_approved_domain": {"domain": FOREIGN_DOMAIN},
        "remove_approved_domain": {"domain": FOREIGN_DOMAIN},
        "list_audit_events": {"actor": foreign["member_id"]},
        "list_linear_teams": {"api_key": ISOLATION_LINEAR_KEY},
        "import_linear_workspace": {
            "api_key": ISOLATION_LINEAR_KEY,
            "teams": [{"linear_team_id": "team-isolation", "team_id": foreign["team_id"]}],
        },
        "list_asana_projects": {"token": ISOLATION_ASANA_TOKEN},
        "preview_asana_import": {
            "token": ISOLATION_ASANA_TOKEN,
            "projects": [{"project_gid": "1200000000000001", "team_id": foreign["team_id"]}],
        },
        "import_asana_workspace": {
            "token": ISOLATION_ASANA_TOKEN,
            "projects": [{"project_gid": "1200000000000001", "team_id": foreign["team_id"]}],
        },
        "list_jira_projects": ISOLATION_JIRA_SIGNIN,
        "preview_jira_import": {
            **ISOLATION_JIRA_SIGNIN,
            "projects": [{"project_key": "ISO", "team_id": foreign["team_id"]}],
        },
        "import_jira_workspace": {
            **ISOLATION_JIRA_SIGNIN,
            "projects": [{"project_key": "ISO", "team_id": foreign["team_id"]}],
        },
        "preview_issue_import": {"team_id": foreign["team_id"], "preset": "generic", "file": "Title\nIsolation\n"},
        "import_issues_from_file": {"team_id": foreign["team_id"], "preset": "generic", "file": "Title\nIsolation\n"},
        "list_shortcut_teams": {"api_token": ISOLATION_SHORTCUT_TOKEN},
        "preview_shortcut_import": {
            "api_token": ISOLATION_SHORTCUT_TOKEN,
            "teams": [{"shortcut_team_id": "team-isolation", "team_id": foreign["team_id"]}],
        },
        "import_shortcut_workspace": {
            "api_token": ISOLATION_SHORTCUT_TOKEN,
            "teams": [{"shortcut_team_id": "team-isolation", "team_id": foreign["team_id"]}],
        },
        "list_github_import_repositories": {},
        "import_github_issues": {"repository_id": "424242", "team_id": foreign["team_id"]},
        "get_workspace_import": {"import_id": FOREIGN_IMPORT_ID},
        "cancel_workspace_import": {"import_id": FOREIGN_IMPORT_ID},
        "set_my_status": {"emoji": "🌴", "text": "Isolation"},
    }

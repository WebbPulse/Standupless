"""Isolation arguments for the agent session tools.

Each names the other workspace's issue or a session on it. The issue never
resolves through a key bound to this workspace, and a session is looked up under
the key's own workspace, so every call refuses and none answers from home.
"""

from __future__ import annotations

from typing import Any

from app.common.db.dynamo.agent_sessions import AgentSession
from tests.domains.helpers import OWNER

ANSWERS_AT_HOME: frozenset[str] = frozenset()


def seed(repositories: Any, workspace_id: str, team_id: str) -> dict[str, str]:
    """One agent session on the other workspace's first issue.

    Args:
        repositories: The mocked bundle.
        workspace_id: The other workspace.
        team_id: Its team.

    Returns:
        The session's id under `agent_session_id`.
    """
    source = repositories.issues.get_by_number(workspace_id, team_id, 1)
    session = repositories.agent_sessions.create_session(
        AgentSession(workspace_id=workspace_id, issue_id=source.issue_id, agent_id=OWNER, creator_id=OWNER)
    )
    return {"agent_session_id": session.session_id}


def arguments(foreign: dict[str, str], home_issue: str) -> dict[str, dict[str, Any]]:
    """Arguments naming the other workspace's rows, one set per tool.

    Args:
        foreign: The other workspace's seeded ids.
        home_issue: An issue of the key's own workspace.

    Returns:
        The arguments by tool name.
    """
    issue = foreign["issue_id"]
    session = foreign["agent_session_id"]
    return {
        "list_agent_sessions": {"issue_id": issue},
        "get_agent_session": {"session_id": session},
        "create_agent_session": {"issue_id": issue, "agent_id": OWNER},
        "append_agent_activity": {"session_id": session, "type": "prompt", "body": "Should not land"},
        "update_agent_session": {"session_id": session, "plan": [{"content": "Should not land", "status": "pending"}]},
    }

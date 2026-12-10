"""Isolation arguments for the pull request unlink MCP tool."""

from __future__ import annotations

from typing import Any

ANSWERS_AT_HOME: frozenset[str] = frozenset()


def seed(repositories: Any, workspace_id: str, team_id: str) -> dict[str, str]:
    """No extra rows: the tool names the other workspace's issue, which is refused before any link is read.

    Args:
        repositories: The repositories, unused.
        workspace_id: The other workspace, unused.
        team_id: The other workspace's team, unused.

    Returns:
        No rows.
    """
    return {}


def arguments(foreign: dict[str, str], home_issue: str) -> dict[str, dict[str, Any]]:
    """Arguments naming the other workspace's issue and a link on it.

    Args:
        foreign: The other workspace's rows by name.
        home_issue: The key's own issue, unused.

    Returns:
        One set of arguments per tool.
    """
    issue = foreign["issue_id"]
    return {"unlink_pull_request": {"issue_id": issue, "link_id": f"PR_node#{issue}", "revert_status": True}}

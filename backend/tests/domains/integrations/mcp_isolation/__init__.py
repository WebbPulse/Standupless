"""Per-area isolation arguments for the MCP tools, merged by `test_mcp_tools`.

Each area module exports `arguments(foreign, home_issue)`, a map from tool name to
arguments naming the other workspace's rows, and `seed(repositories, workspace_id, team_id)`, extra foreign
rows by id, and `ANSWERS_AT_HOME`, the tools that
take no foreign id and so answer from the key's own workspace instead of refusing.
"""

from __future__ import annotations

from typing import Any, Callable

from tests.domains.integrations.mcp_isolation import (
    agent_profiles,
    agent_sessions,
    channels,
    comments,
    customers,
    dashboards,
    documents,
    drafts,
    favorites,
    initiatives,
    issues,
    planning,
    pulse,
    recurring,
    releases,
    reviews,
    sync,
    teams,
    templates,
    transitions,
    triage,
    views,
    workflow,
    workspace,
)

AREAS = (
    issues,
    planning,
    initiatives,
    pulse,
    documents,
    customers,
    releases,
    reviews,
    sync,
    teams,
    transitions,
    triage,
    channels,
    views,
    dashboards,
    favorites,
    drafts,
    workspace,
    workflow,
    templates,
    recurring,
    agent_profiles,
    comments,
    agent_sessions,
)

AREA_ARGUMENTS: tuple[Callable[[dict[str, str], str], dict[str, dict[str, Any]]], ...] = tuple(
    area.arguments for area in AREAS
)

AREA_SEEDS: tuple[Callable[[Any, str, str], dict[str, str]], ...] = tuple(area.seed for area in AREAS)

ANSWERS_AT_HOME: frozenset[str] = frozenset(name for area in AREAS for name in area.ANSWERS_AT_HOME)

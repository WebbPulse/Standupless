"""MCP lookups confirm an id with a point read and read a list only to resolve a name.

The list reads are counted by wrapping the planning repository's methods, so each
test holds how many times a tool drained a list on its common path: none when the
agent sends ids, one when it sends a name or a short id.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.common.api.schemas.planning import project_slug_id
from app.common.db.dynamo.issues import Issue
from tests.domains.helpers import MEMBER
from tests.domains.integrations.conftest import TEAM, WORKSPACE
from tests.domains.integrations.test_mcp import tool
from tests.domains.integrations.test_mcp_tools import answer, mint_for, seed_planning

ISSUES = ("issues:read", "issues:write", "cycles:read", "projects:read")

PROJECTS = ("projects:read",)

LISTS = ("list_projects", "list_cycles", "list_milestones")


@pytest.fixture
def planning(repositories: Any, workspace: str) -> dict[str, str]:
    """A cycle, project and milestone on the team every role can see."""
    return seed_planning(repositories, workspace, TEAM, "Home")


@pytest.fixture
def list_reads(repositories: Any, monkeypatch: pytest.MonkeyPatch) -> Iterator[Counter[str]]:
    """Count calls to the planning repository's list reads.

    Args:
        repositories: The mocked repositories, whose planning repository class is wrapped.
        monkeypatch: Swaps each list read for a counting one.

    Yields:
        How many times each list read ran, by method name.
    """
    counts: Counter[str] = Counter()
    planning_class = type(repositories.planning)
    for name in LISTS:
        original = getattr(planning_class, name)

        def counted(self: Any, *args: Any, _name: str = name, _original: Any = original, **kwargs: Any) -> Any:
            """Run the list read and count it."""
            counts[_name] += 1
            return _original(self, *args, **kwargs)

        monkeypatch.setattr(planning_class, name, counted)
    yield counts


def test_a_bulk_update_by_ids_reads_no_lists(
    client: TestClient, repositories: Any, issue: Issue, planning: dict[str, str], list_reads: Counter[str]
) -> None:
    """Cycle, project and milestone ids are each confirmed by one point read, never a list."""
    secret = mint_for(repositories, MEMBER, ISSUES)
    patch = {
        "issue_ids": ["ABC-1"],
        "cycle_id": planning["cycle_id"],
        "project_id": planning["project_id"],
        "project_milestone_id": planning["milestone_id"],
    }
    list_reads.clear()

    body = answer(tool(client, secret, "bulk_update_issues", patch))

    assert [row["cycle_id"] for row in body["issues"]] == [planning["cycle_id"]]
    stored = repositories.issues.get(WORKSPACE, issue.issue_id)
    assert stored.project_id == planning["project_id"]
    assert stored.project_milestone_id == planning["milestone_id"]
    assert all(list_reads[name] == 0 for name in LISTS), dict(list_reads)


def test_a_bulk_update_by_names_still_resolves_them(
    client: TestClient, repositories: Any, issue: Issue, planning: dict[str, str], list_reads: Counter[str]
) -> None:
    """A name is not an id, so it falls back to one list read per kind and resolves as before."""
    secret = mint_for(repositories, MEMBER, ISSUES)
    patch = {
        "issue_ids": ["ABC-1"],
        "cycle_id": "Home cycle",
        "project_id": "Home project",
        "project_milestone_id": "Home milestone",
    }
    list_reads.clear()

    answer(tool(client, secret, "bulk_update_issues", patch))

    stored = repositories.issues.get(WORKSPACE, issue.issue_id)
    assert stored.cycle_id == planning["cycle_id"]
    assert stored.project_id == planning["project_id"]
    assert stored.project_milestone_id == planning["milestone_id"]
    assert list_reads["list_cycles"] == 1
    assert list_reads["list_projects"] == 1
    assert list_reads["list_milestones"] == 1


def test_a_project_by_short_id_reads_the_project_list_once(
    client: TestClient, repositories: Any, workspace: str, planning: dict[str, str], list_reads: Counter[str]
) -> None:
    """A short id misses the name match and the slug match reuses the same read."""
    secret = mint_for(repositories, MEMBER, PROJECTS)
    list_reads.clear()

    project = answer(tool(client, secret, "get_project", {"project_id": project_slug_id(planning["project_id"])}))

    assert project["project_id"] == planning["project_id"]
    assert list_reads["list_projects"] == 1


def test_a_project_by_id_reads_no_list(
    client: TestClient, repositories: Any, workspace: str, planning: dict[str, str], list_reads: Counter[str]
) -> None:
    """An id is confirmed with a point read and never reaches the project list."""
    secret = mint_for(repositories, MEMBER, PROJECTS)
    list_reads.clear()

    project = answer(tool(client, secret, "get_project", {"project_id": planning["project_id"]}))

    assert project["project_id"] == planning["project_id"]
    assert list_reads["list_projects"] == 0

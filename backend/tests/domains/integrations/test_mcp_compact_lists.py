"""The MCP summary listings answer a compact row per issue when asked.

A large agent sweep pages hundreds of issues or bulk-writes fifty at a time, so
list_issues, search_issues and bulk_update_issues take `fields` to narrow every
summary to the named fields, always keeping issue_id and issue_key, and
bulk_update_issues also takes `summary_only` to answer just the count. With
neither, the answer is the full summary it always was.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.common.db.dynamo.issues import Issue
from app.domains.integrations.mcp.toolkit import SUMMARY_FIELDS
from tests.domains.helpers import MEMBER
from tests.domains.integrations.conftest import TEAM, WORKSPACE, seed_issue
from tests.domains.integrations.test_mcp import tool
from tests.domains.integrations.test_mcp_tools import answer, mint_for, refusal

SECOND = "01JB0000000000000000000IC2"

WRITE = ("issues:read", "issues:write")

LISTINGS: list[tuple[str, dict[str, Any]]] = [
    ("list_issues", {"team_id": TEAM, "sort": "key_asc"}),
    ("search_issues", {"team_id": TEAM, "query": "An issue", "sort": "key_asc"}),
]


@pytest.fixture
def second(repositories: Any, issue: Issue) -> Issue:
    """A second issue in the shared team, keyed `ABC-2`, labelled and with `ABC-1` as its parent."""
    seeded = seed_issue(repositories, WORKSPACE, TEAM, SECOND, "ABC", 2)
    labelled = seeded.model_copy(update={"parent_id": issue.issue_id, "label_ids": ["01JB00000000000000000LABL1"]})
    repositories.issues.replace(labelled)
    return labelled


@pytest.mark.parametrize(("name", "arguments"), LISTINGS)
def test_a_listing_answers_every_summary_field_unless_asked(
    client: TestClient, repositories: Any, second: Issue, name: str, arguments: dict[str, Any]
) -> None:
    """With no fields, each row is the full summary, every field it has always carried."""
    secret = mint_for(repositories, MEMBER, ("issues:read",))

    rows = answer(tool(client, secret, name, arguments))["issues"]

    assert [row["issue_key"] for row in rows] == ["ABC-1", "ABC-2"]
    assert all(set(row) == set(SUMMARY_FIELDS) for row in rows)


@pytest.mark.parametrize(("name", "arguments"), LISTINGS)
def test_a_listing_narrows_each_summary_to_the_fields_asked(
    client: TestClient, repositories: Any, second: Issue, name: str, arguments: dict[str, Any]
) -> None:
    """Named fields come back with issue_id and issue_key, and nothing else."""
    secret = mint_for(repositories, MEMBER, ("issues:read",))

    found = answer(tool(client, secret, name, {**arguments, "fields": ["label_ids", "parent_key"]}))

    assert found["issues"] == [
        {"issue_id": "01JB0000000000000000000IS1", "issue_key": "ABC-1", "label_ids": [], "parent_key": None},
        {"issue_id": SECOND, "issue_key": "ABC-2", "label_ids": second.label_ids, "parent_key": "ABC-1"},
    ]
    assert "next_cursor" in found


@pytest.mark.parametrize("name", ["list_issues", "search_issues", "bulk_update_issues"])
def test_an_unknown_field_is_refused_with_the_valid_names(
    client: TestClient, repositories: Any, issue: Issue, name: str
) -> None:
    """A field no summary carries is refused, and the message lists every field that is."""
    secret = mint_for(repositories, MEMBER, WRITE)
    arguments: dict[str, Any] = {"fields": ["issue_key", "body"]}
    if name == "bulk_update_issues":
        arguments.update({"issue_ids": ["ABC-1"], "priority": "high"})

    text = refusal(tool(client, secret, name, arguments))

    assert "Unknown summary fields: body" in text
    assert ", ".join(SUMMARY_FIELDS) in text
    assert repositories.issues.get(WORKSPACE, issue.issue_id).priority != "high"


def test_bulk_update_issues_narrows_each_written_summary(
    client: TestClient, repositories: Any, issue: Issue, second: Issue
) -> None:
    """A labelling sweep asks for keys and labels and confirms its write from the compact answer."""
    secret = mint_for(repositories, MEMBER, WRITE)

    result = answer(
        tool(
            client,
            secret,
            "bulk_update_issues",
            {"issue_ids": ["ABC-1", "ABC-2"], "priority": "low", "fields": ["issue_key", "priority"]},
        )
    )

    assert result == {
        "issues": [
            {"issue_id": issue.issue_id, "issue_key": "ABC-1", "priority": "low"},
            {"issue_id": SECOND, "issue_key": "ABC-2", "priority": "low"},
        ],
        "skipped": [],
    }


def test_bulk_update_issues_summary_only_answers_the_count(
    client: TestClient, repositories: Any, issue: Issue, second: Issue
) -> None:
    """summary_only answers how many issues were written and the ids skipped, and still writes them all."""
    secret = mint_for(repositories, MEMBER, WRITE)

    result = answer(
        tool(
            client,
            secret,
            "bulk_update_issues",
            {"issue_ids": ["ABC-1", "ABC-2"], "priority": "urgent", "summary_only": True},
        )
    )

    assert result == {"updated": 2, "skipped": []}
    for issue_id in (issue.issue_id, SECOND):
        assert repositories.issues.get(WORKSPACE, issue_id).priority == "urgent"


def test_bulk_update_issues_answers_in_full_unless_asked(
    client: TestClient, repositories: Any, issue: Issue, second: Issue
) -> None:
    """With neither fields nor summary_only, each written issue comes back as its full summary."""
    secret = mint_for(repositories, MEMBER, WRITE)

    result = answer(
        tool(client, secret, "bulk_update_issues", {"issue_ids": ["ABC-1", "ABC-2"], "summary_only": False})
    )

    assert [set(row) for row in result["issues"]] == [set(SUMMARY_FIELDS), set(SUMMARY_FIELDS)]


def test_bulk_update_issues_refuses_fields_with_summary_only(
    client: TestClient, repositories: Any, issue: Issue
) -> None:
    """The two compact forms cannot be combined, and the refusal writes nothing."""
    secret = mint_for(repositories, MEMBER, WRITE)

    text = refusal(
        tool(
            client,
            secret,
            "bulk_update_issues",
            {"issue_ids": ["ABC-1"], "priority": "high", "fields": ["priority"], "summary_only": True},
        )
    )

    assert text == "give fields or summary_only, not both"
    assert repositories.issues.get(WORKSPACE, issue.issue_id).priority != "high"

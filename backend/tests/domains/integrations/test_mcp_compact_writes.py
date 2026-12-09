"""The MCP write tools answer a compact acknowledgement unless asked for the body.

An agent that just sent a body does not need it echoed back, so create_issue,
update_issue, triage_issue, add_comment, update_comment and update_document leave
`body` out by default and keep `body_version`. `include_body: true` restores it,
and a stale body save still refuses with the current body in its message.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.common.body_versions import BODY_CHANGED, body_version
from app.common.db.dynamo.issues import Issue
from tests.domains.helpers import MEMBER, OWNER, add_team_member
from tests.domains.integrations.conftest import TEAM, WORKSPACE
from tests.domains.integrations.test_mcp import tool
from tests.domains.integrations.test_mcp_tools import answer, mint_for, refusal

ISSUE_SCOPES = ("issues:read", "issues:write", "teams:read", "teams:write")
COMMENT_SCOPES = ("issues:read", "comments:read", "comments:write")
DOCUMENT_SCOPES = ("teams:read", "teams:write", "projects:read", "projects:write")
LONG_BODY = "A long body the caller already holds. " * 40

OPT_IN: list[dict[str, Any]] = [{}, {"include_body": True}]


def _shape(arguments: dict[str, Any], result: dict[str, Any], body: str) -> None:
    """Assert the answer carries the body exactly when `include_body` was sent true.

    Args:
        arguments: The opt-in arguments the call sent.
        result: The tool's answer.
        body: The body the record holds.
    """
    if arguments.get("include_body") is True:
        assert result["body"] == body
    else:
        assert "body" not in result


@pytest.mark.parametrize("opt_in", OPT_IN)
def test_create_issue_answers_without_the_body_unless_asked(
    client: TestClient, repositories: Any, workspace: str, opt_in: dict[str, Any]
) -> None:
    """A created issue answers its key, version, hints and duplicates, and its body only on request."""
    secret = mint_for(repositories, MEMBER, ISSUE_SCOPES)

    created = answer(
        tool(client, secret, "create_issue", {"team_id": "ABC", "title": "Compact", "body": LONG_BODY, **opt_in})
    )

    _shape(opt_in, created, LONG_BODY)
    assert created["issue_key"].startswith("ABC-")
    assert created["body_version"] == body_version(LONG_BODY)
    assert created["hints"]
    assert "possible_duplicates" in created
    assert "sub_issues" in created


@pytest.mark.parametrize("opt_in", OPT_IN)
def test_update_issue_answers_without_the_body_unless_asked(
    client: TestClient, repositories: Any, issue: Issue, opt_in: dict[str, Any]
) -> None:
    """An updated issue answers its new version, and its body only on request."""
    secret = mint_for(repositories, MEMBER, ISSUE_SCOPES)

    updated = answer(tool(client, secret, "update_issue", {"issue_id": issue.issue_id, "body": LONG_BODY, **opt_in}))

    _shape(opt_in, updated, LONG_BODY)
    assert updated["body_version"] == body_version(LONG_BODY)
    assert updated["issue_key"] == "ABC-1"


def test_update_issue_conflict_still_names_the_current_body(
    client: TestClient, repositories: Any, issue: Issue
) -> None:
    """A stale save refuses with the body that is there now, compact answers or not."""
    secret = mint_for(repositories, MEMBER, ISSUE_SCOPES)
    first = answer(tool(client, secret, "update_issue", {"issue_id": issue.issue_id, "body": "First"}))
    answer(
        tool(
            client,
            secret,
            "update_issue",
            {"issue_id": issue.issue_id, "body": "Theirs", "base_body_version": first["body_version"]},
        )
    )

    text = refusal(
        tool(
            client,
            secret,
            "update_issue",
            {"issue_id": issue.issue_id, "body": "Mine", "base_body_version": first["body_version"]},
        )
    )

    assert BODY_CHANGED in text
    assert "Theirs" in text and body_version("Theirs") in text


@pytest.mark.parametrize("opt_in", OPT_IN)
def test_triage_issue_answers_without_the_body_unless_asked(
    client: TestClient, repositories: Any, workspace: str, opt_in: dict[str, Any]
) -> None:
    """An accepted issue answers its status and hints, and its body only on request."""
    repositories.workspaces.set_billing(WORKSPACE, plan="standard")
    add_team_member(repositories, WORKSPACE, TEAM, OWNER, "admin")
    owner = mint_for(repositories, OWNER, ISSUE_SCOPES)
    answer(tool(client, owner, "update_team_triage_settings", {"team_id": "ABC", "enabled": True}))
    waiting = answer(tool(client, owner, "create_issue", {"team_id": "ABC", "title": "Waiting", "body": LONG_BODY}))
    assert waiting["in_triage"] is True

    accepted = answer(
        tool(client, owner, "triage_issue", {"issue_id": waiting["issue_id"], "action": "accept", **opt_in})
    )

    _shape(opt_in, accepted, LONG_BODY)
    assert accepted["in_triage"] is False
    assert accepted["body_version"] == body_version(LONG_BODY)
    assert "hints" in accepted


@pytest.mark.parametrize("opt_in", OPT_IN)
def test_add_and_update_comment_answer_without_the_body_unless_asked(
    client: TestClient, repositories: Any, issue: Issue, opt_in: dict[str, Any]
) -> None:
    """An issue comment written or rewritten answers its ids, and its body only on request."""
    secret = mint_for(repositories, MEMBER, COMMENT_SCOPES)

    added = answer(tool(client, secret, "add_comment", {"issue_id": "ABC-1", "body": LONG_BODY, **opt_in}))
    edited = answer(
        tool(
            client,
            secret,
            "update_comment",
            {"issue_id": "ABC-1", "comment_id": added["comment_id"], "body": "Edited", **opt_in},
        )
    )

    _shape(opt_in, added, LONG_BODY)
    _shape(opt_in, edited, "Edited")
    assert added["issue_id"] == issue.issue_id
    assert edited["edited_at"] is not None
    stored = repositories.comments.get(WORKSPACE, issue.issue_id, added["comment_id"])
    assert stored is not None and stored.body == "Edited"


@pytest.mark.parametrize("opt_in", OPT_IN)
def test_document_writes_answer_without_the_body_unless_asked(
    client: TestClient, repositories: Any, workspace: str, opt_in: dict[str, Any]
) -> None:
    """A document comment and an updated document answer without their bodies unless asked."""
    secret = mint_for(repositories, MEMBER, (*DOCUMENT_SCOPES, "comments:read", "comments:write"))
    created = answer(tool(client, secret, "create_document", {"team_id": TEAM, "title": "Runbook", "body": "First"}))
    document_id = created["document_id"]

    updated = answer(tool(client, secret, "update_document", {"document_id": document_id, "body": LONG_BODY, **opt_in}))
    commented = answer(tool(client, secret, "add_comment", {"document_id": document_id, "body": "Noted", **opt_in}))

    _shape(opt_in, updated, LONG_BODY)
    _shape(opt_in, commented, "Noted")
    assert updated["body_version"] == body_version(LONG_BODY)
    assert commented["document_id"] == document_id


def test_update_document_conflict_still_names_the_current_body(
    client: TestClient, repositories: Any, workspace: str
) -> None:
    """A stale document save refuses with the body that is there now."""
    secret = mint_for(repositories, MEMBER, DOCUMENT_SCOPES)
    created = answer(tool(client, secret, "create_document", {"team_id": TEAM, "title": "Runbook", "body": "First"}))
    answer(
        tool(
            client,
            secret,
            "update_document",
            {"document_id": created["document_id"], "body": "Theirs", "base_body_version": created["body_version"]},
        )
    )

    text = refusal(
        tool(
            client,
            secret,
            "update_document",
            {"document_id": created["document_id"], "body": "Mine", "base_body_version": created["body_version"]},
        )
    )

    assert BODY_CHANGED in text
    assert "Theirs" in text and body_version("Theirs") in text


def test_get_issue_still_answers_the_body(client: TestClient, repositories: Any, issue: Issue) -> None:
    """Reads are untouched: get_issue carries the body without being asked."""
    secret = mint_for(repositories, MEMBER, ISSUE_SCOPES)
    answer(tool(client, secret, "update_issue", {"issue_id": issue.issue_id, "body": LONG_BODY}))

    read = answer(tool(client, secret, "get_issue", {"issue_id": "ABC-1"}))

    assert read["body"] == LONG_BODY

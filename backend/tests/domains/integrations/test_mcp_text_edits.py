"""The MCP update tools' `edits`: targeted replacements in place of a full body.

update_issue, update_document and update_comment take `edits: [{old_text,
new_text}]`, applied in order to the stored body. Each old_text must occur
exactly once at the point its edit runs, or the whole call is refused and nothing
is written. A `base_body_version` that no longer matches refuses with the
current body, and the answer stays compact.
"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from app.common.body_versions import BODY_CHANGED, body_version
from app.common.db.dynamo.issues import Issue
from tests.domains.helpers import MEMBER
from tests.domains.integrations.conftest import TEAM, WORKSPACE
from tests.domains.integrations.test_mcp import tool
from tests.domains.integrations.test_mcp_tools import answer, mint_for, refusal

ISSUE_SCOPES = ("issues:read", "issues:write")
COMMENT_SCOPES = ("issues:read", "comments:read", "comments:write")
DOCUMENT_SCOPES = ("teams:read", "teams:write", "projects:read", "projects:write", "comments:read", "comments:write")
BODY = "## Plan\nShip 80% of the work.\n\n## Risks\nNone known.\n"


def _seed_issue_body(client: TestClient, secret: str, issue: Issue) -> dict[str, Any]:
    """Give the seeded issue `BODY` through the full-body path.

    Args:
        client: The integrations test client.
        secret: A credential that may write the issue.
        issue: The seeded issue.

    Returns:
        The update's answer.
    """
    return answer(tool(client, secret, "update_issue", {"issue_id": issue.issue_id, "body": BODY}))


def _stored_body(repositories: Any, issue: Issue) -> str:
    """The issue's description as stored.

    Args:
        repositories: The repository bundle.
        issue: The seeded issue.

    Returns:
        The stored description, empty when there is none.
    """
    stored = repositories.issues.get(WORKSPACE, issue.issue_id)
    assert stored is not None
    return stored.body or ""


def test_update_issue_applies_edits_and_answers_compactly(client: TestClient, repositories: Any, issue: Issue) -> None:
    """One edit rewrites one passage, leaves the rest, and the answer carries the new version without the body."""
    secret = mint_for(repositories, MEMBER, ISSUE_SCOPES)
    _seed_issue_body(client, secret, issue)

    updated = answer(
        tool(
            client,
            secret,
            "update_issue",
            {"issue_id": issue.issue_id, "edits": [{"old_text": "80%", "new_text": "90%"}]},
        )
    )

    expected = BODY.replace("80%", "90%")
    assert _stored_body(repositories, issue) == expected
    assert updated["body_version"] == body_version(expected)
    assert "body" not in updated


def test_update_issue_applies_edits_in_order(client: TestClient, repositories: Any, issue: Issue) -> None:
    """A later edit sees the text an earlier one wrote, so it can match what that edit introduced."""
    secret = mint_for(repositories, MEMBER, ISSUE_SCOPES)
    _seed_issue_body(client, secret, issue)

    answer(
        tool(
            client,
            secret,
            "update_issue",
            {
                "issue_id": issue.issue_id,
                "edits": [
                    {"old_text": "None known.", "new_text": "Vendor delay."},
                    {"old_text": "Vendor delay.", "new_text": "Vendor delay, owned by Mel."},
                ],
            },
        )
    )

    assert _stored_body(repositories, issue) == BODY.replace("None known.", "Vendor delay, owned by Mel.")


def test_update_issue_refuses_an_edit_that_matches_nothing(client: TestClient, repositories: Any, issue: Issue) -> None:
    """An old_text the body lacks refuses the call, names the edit and its count, and writes nothing."""
    secret = mint_for(repositories, MEMBER, ISSUE_SCOPES)
    _seed_issue_body(client, secret, issue)

    text = refusal(
        tool(
            client,
            secret,
            "update_issue",
            {
                "issue_id": issue.issue_id,
                "edits": [{"old_text": "80%", "new_text": "90%"}, {"old_text": "missing", "new_text": "x"}],
            },
        )
    )

    assert "edits[1].old_text occurs 0 times" in text
    assert _stored_body(repositories, issue) == BODY


def test_update_issue_refuses_an_edit_that_matches_twice(client: TestClient, repositories: Any, issue: Issue) -> None:
    """An old_text that occurs more than once is ambiguous, so the call is refused and nothing is written."""
    secret = mint_for(repositories, MEMBER, ISSUE_SCOPES)
    _seed_issue_body(client, secret, issue)

    text = refusal(
        tool(
            client,
            secret,
            "update_issue",
            {"issue_id": issue.issue_id, "edits": [{"old_text": "## ", "new_text": "# "}]},
        )
    )

    assert "edits[0].old_text occurs 2 times" in text
    assert _stored_body(repositories, issue) == BODY


def test_update_issue_refuses_edits_against_a_stale_version(
    client: TestClient, repositories: Any, issue: Issue
) -> None:
    """Edits sent against a version a teammate has since replaced are refused with the current body."""
    secret = mint_for(repositories, MEMBER, ISSUE_SCOPES)
    first = _seed_issue_body(client, secret, issue)
    answer(tool(client, secret, "update_issue", {"issue_id": issue.issue_id, "body": "Theirs 80%"}))

    text = refusal(
        tool(
            client,
            secret,
            "update_issue",
            {
                "issue_id": issue.issue_id,
                "edits": [{"old_text": "80%", "new_text": "90%"}],
                "base_body_version": first["body_version"],
            },
        )
    )

    assert BODY_CHANGED in text and "Theirs 80%" in text
    assert _stored_body(repositories, issue) == "Theirs 80%"


def test_update_issue_refuses_body_and_edits_together(client: TestClient, repositories: Any, issue: Issue) -> None:
    """body and edits are two ways to say the same thing, so naming both is refused."""
    secret = mint_for(repositories, MEMBER, ISSUE_SCOPES)
    _seed_issue_body(client, secret, issue)

    text = refusal(
        tool(
            client,
            secret,
            "update_issue",
            {"issue_id": issue.issue_id, "body": "Whole", "edits": [{"old_text": "80%", "new_text": "90%"}]},
        )
    )

    assert "not both" in text
    assert _stored_body(repositories, issue) == BODY


def test_update_document_applies_edits_and_guards_the_version(
    client: TestClient, repositories: Any, workspace: str
) -> None:
    """A document takes edits as one new version, refuses a stale one, and refuses a missing match."""
    secret = mint_for(repositories, MEMBER, DOCUMENT_SCOPES)
    created = answer(tool(client, secret, "create_document", {"team_id": TEAM, "title": "Design", "body": BODY}))
    document_id = created["document_id"]

    edited = answer(
        tool(
            client,
            secret,
            "update_document",
            {
                "document_id": document_id,
                "edits": [{"old_text": "80%", "new_text": "90%"}],
                "base_body_version": created["body_version"],
            },
        )
    )
    stale = refusal(
        tool(
            client,
            secret,
            "update_document",
            {
                "document_id": document_id,
                "edits": [{"old_text": "None known.", "new_text": "Some."}],
                "base_body_version": created["body_version"],
            },
        )
    )
    unmatched = refusal(
        tool(
            client,
            secret,
            "update_document",
            {"document_id": document_id, "edits": [{"old_text": "80%", "new_text": "x"}]},
        )
    )
    current = answer(tool(client, secret, "get_document", {"document_id": document_id}))

    expected = BODY.replace("80%", "90%")
    assert "body" not in edited
    assert edited["body_version"] == body_version(expected)
    assert BODY_CHANGED in stale and expected in stale
    assert "edits[0].old_text occurs 0 times" in unmatched
    assert current["body"] == expected


def test_update_comment_applies_edits_on_an_issue_and_a_document(
    client: TestClient, repositories: Any, issue: Issue
) -> None:
    """An issue comment and a document comment each take edits in place of a whole new body."""
    secret = mint_for(repositories, MEMBER, (*COMMENT_SCOPES, *DOCUMENT_SCOPES))
    on_issue = answer(tool(client, secret, "add_comment", {"issue_id": "ABC-1", "body": "Coverage is 80% today."}))
    document = answer(tool(client, secret, "create_document", {"team_id": TEAM, "title": "Notes", "body": "Notes"}))
    on_document = answer(
        tool(client, secret, "add_comment", {"document_id": document["document_id"], "body": "Owner: Mel"})
    )

    issue_edit = answer(
        tool(
            client,
            secret,
            "update_comment",
            {
                "issue_id": "ABC-1",
                "comment_id": on_issue["comment_id"],
                "edits": [{"old_text": "80%", "new_text": "90%"}],
            },
        )
    )
    document_edit = answer(
        tool(
            client,
            secret,
            "update_comment",
            {
                "document_id": document["document_id"],
                "comment_id": on_document["comment_id"],
                "edits": [{"old_text": "Mel", "new_text": "Ada"}],
                "include_body": True,
            },
        )
    )

    stored = repositories.comments.get(WORKSPACE, issue.issue_id, on_issue["comment_id"])
    assert stored is not None and stored.body == "Coverage is 90% today."
    assert "body" not in issue_edit and issue_edit["edited_at"] is not None
    assert document_edit["body"] == "Owner: Ada"


def test_update_comment_refuses_a_bad_edit_and_writes_nothing(
    client: TestClient, repositories: Any, issue: Issue
) -> None:
    """A second edit that matches twice refuses the call, so the first edit does not land either."""
    secret = mint_for(repositories, MEMBER, COMMENT_SCOPES)
    comment = answer(tool(client, secret, "add_comment", {"issue_id": "ABC-1", "body": "a b a"}))

    text = refusal(
        tool(
            client,
            secret,
            "update_comment",
            {
                "issue_id": "ABC-1",
                "comment_id": comment["comment_id"],
                "edits": [{"old_text": "b", "new_text": "c"}, {"old_text": "a", "new_text": "z"}],
            },
        )
    )
    missing = refusal(
        tool(client, secret, "update_comment", {"issue_id": "ABC-1", "comment_id": comment["comment_id"]})
    )

    stored = repositories.comments.get(WORKSPACE, issue.issue_id, comment["comment_id"])
    assert "edits[1].old_text occurs 2 times" in text
    assert "body or edits" in missing
    assert stored is not None and stored.body == "a b a"

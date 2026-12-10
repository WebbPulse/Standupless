"""Attaching to an issue with an API key, held to the scope that writes the issue.

An agent or the CLI presents a personal API key, so a key that can write an issue
can upload a file through the same presign and commit a browser uses, link a URL to
it and remove an attachment it added, and a key without `issues:write` is refused
before anything is signed or recorded.
"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from tests.domains.discussion.conftest import put_object
from tests.domains.helpers import MEMBER, OWNER, sign_out

BODY = b"release notes"


def present_key(client: TestClient, repositories: Any, workspace: str, scopes: tuple[str, ...]) -> None:
    """Make every later request on this client arrive as a member's API key with these scopes."""
    from webbpulse.identity.api_keys import mint as mint_key

    secret = mint_key(
        user_id=MEMBER,
        tenant_id=workspace,
        scopes=scopes,
        name="A CLI key",
        store=repositories.api_keys,
        created_by=OWNER,
    ).plaintext
    sign_out(client)
    client.headers["authorization"] = f"Bearer {secret}"


def attach_url(client: TestClient, workspace: str, issue_id: str) -> Any:
    """Link one URL to the issue."""
    return client.post(
        f"/api/workspaces/{workspace}/attachments/url",
        json={"issue_id": issue_id, "url": "https://example.com/spec"},
    )


def test_an_issues_write_key_attaches_a_url(client: TestClient, repositories: Any, workspace: str, issue: Any) -> None:
    """A key carrying issues:write links a URL to the issue as its minter."""
    present_key(client, repositories, workspace, ("issues:write",))

    response = attach_url(client, workspace, issue.issue_id)

    assert response.status_code == 201, response.text
    assert response.json()["uploaded_by"] == MEMBER
    assert response.json()["url"] == "https://example.com/spec"


def test_a_key_without_issues_write_cannot_attach_a_url(
    client: TestClient, repositories: Any, workspace: str, issue: Any
) -> None:
    """A read-only key is refused with the scope error and nothing is recorded."""
    present_key(client, repositories, workspace, ("issues:read",))

    response = attach_url(client, workspace, issue.issue_id)

    assert response.status_code == 403, response.text
    assert response.json()["error_code"] == "INSUFFICIENT_SCOPE"
    assert "issues:write" in response.json()["message"]
    assert not repositories.attachments.list_for_issue(workspace, issue.issue_id).items


def presign(client: TestClient, workspace: str, issue_id: str) -> Any:
    """Ask for an upload ticket for one small file."""
    return client.post(
        f"/api/workspaces/{workspace}/attachments/uploads",
        json={"issue_id": issue_id, "filename": "notes.txt", "content_type": "text/plain", "size_bytes": len(BODY)},
    )


def test_an_issues_write_key_uploads_commits_and_deletes(
    client: TestClient, repositories: Any, workspace: str, issue: Any, attachments_bucket: str
) -> None:
    """The presign, the commit and the delete all open for a key carrying issues:write."""
    present_key(client, repositories, workspace, ("issues:read", "issues:write"))

    ticket = presign(client, workspace, issue.issue_id)
    assert ticket.status_code == 201, ticket.text
    put_object(ticket.json()["s3_key"], BODY, "text/plain")
    committed = client.post(
        f"/api/workspaces/{workspace}/attachments",
        json={"issue_id": issue.issue_id, "upload_id": ticket.json()["upload_id"], "ticket": ticket.json()["ticket"]},
    )
    assert committed.status_code == 201, committed.text
    assert committed.json()["uploaded_by"] == MEMBER

    deleted = client.delete(
        f"/api/workspaces/{workspace}/attachments/{committed.json()['attachment_id']}",
        params={"issue_id": issue.issue_id},
    )

    assert deleted.status_code == 204, deleted.text
    assert not repositories.attachments.list_for_issue(workspace, issue.issue_id).items


def test_a_key_without_issues_write_cannot_presign(
    client: TestClient, repositories: Any, workspace: str, issue: Any, attachments_bucket: str
) -> None:
    """A read-only key is refused with the scope error before any URL is signed."""
    present_key(client, repositories, workspace, ("issues:read",))

    response = presign(client, workspace, issue.issue_id)

    assert response.status_code == 403, response.text
    assert response.json()["error_code"] == "INSUFFICIENT_SCOPE"


def test_a_key_without_issues_write_cannot_commit(
    client: TestClient, repositories: Any, workspace: str, issue: Any, attachments_bucket: str
) -> None:
    """The commit is held to the same scope, so a ticket alone cannot be spent by a narrower key."""
    present_key(client, repositories, workspace, ("issues:read",))

    response = client.post(
        f"/api/workspaces/{workspace}/attachments",
        json={"issue_id": issue.issue_id, "upload_id": "01JB0000000000000000000UP1", "ticket": "unused"},
    )

    assert response.status_code == 403, response.text
    assert response.json()["error_code"] == "INSUFFICIENT_SCOPE"


def test_a_key_without_issues_write_cannot_delete(
    client: TestClient, repositories: Any, workspace: str, issue: Any
) -> None:
    """A read-only key cannot remove even a link its own user added."""
    present_key(client, repositories, workspace, ("issues:read", "issues:write"))
    link = attach_url(client, workspace, issue.issue_id)
    present_key(client, repositories, workspace, ("issues:read",))

    response = client.delete(
        f"/api/workspaces/{workspace}/attachments/{link.json()['attachment_id']}",
        params={"issue_id": issue.issue_id},
    )

    assert response.status_code == 403, response.text
    assert response.json()["error_code"] == "INSUFFICIENT_SCOPE"
    assert repositories.attachments.list_for_issue(workspace, issue.issue_id).items

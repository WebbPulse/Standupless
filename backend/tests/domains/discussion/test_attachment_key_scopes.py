"""Attaching to an issue with an API key, held to the scope that writes the issue.

An agent or the CLI presents a personal API key, so a key that can write an issue
can link a URL to it, and a key without `issues:write` is refused before anything
is recorded.
"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from tests.domains.helpers import MEMBER, OWNER, sign_out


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

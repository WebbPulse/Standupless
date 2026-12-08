"""A personal API key stays inside the workspace it was minted in.

The workspace-scoped routes already refuse a key outside its workspace through
`require`. These cover the three routes with no workspace in their path, where a
key could otherwise list its owner's other workspaces, create a new one, or
accept an invite into another.
"""

from __future__ import annotations

from typing import Any, Iterator

import pytest
from fastapi.testclient import TestClient

from app.common.api.dependencies.authz import bound_workspace_of
from app.common.composition.domains import DOMAINS
from app.common.composition.wiring import build_domain_app
from tests.domains.helpers import (
    MEMBER,
    OUTSIDER,
    OWNER,
    add_member,
    make_user,
    make_workspace,
    sign_in,
    sign_out,
)

WORKSPACE = "01JB00000000000000000000WS"

OTHER_WORKSPACE = "01JB0000000000000000000WS2"

OUTSIDER_EMAIL = f"{OUTSIDER.lower()}@example.com"

REFUSED = "API_KEY_ACTOR_REFUSED"


def signed_up(repositories: Any, *user_ids: str) -> None:
    """Give each caller the verified user row that creating and joining require.

    Args:
        repositories: The mocked repository bundle.
        *user_ids: The callers to sign up.
    """
    for user_id in user_ids:
        make_user(repositories, user_id, f"{user_id.lower()}@example.com")
        repositories.users.update(user_id, email_verified=True)


def mint_personal_key(repositories: Any, user_id: str, workspace_id: str) -> str:
    """Mint a personal key bound to one workspace, the way the create route does.

    Args:
        repositories: The mocked repository bundle.
        user_id: The person the key acts for.
        workspace_id: The workspace the key is bound to.

    Returns:
        The key's one plaintext copy.
    """
    from webbpulse.identity.api_keys import mint

    return mint(
        user_id=user_id,
        tenant_id=workspace_id,
        scopes=("teams:read", "members:read", "members:write"),
        name="Bound key",
        store=repositories.api_keys,
        created_by=user_id,
    ).plaintext


def present_key(client: TestClient, secret: str) -> None:
    """Make every later request on this client present the key and no session.

    Args:
        client: The test client.
        secret: The key's plaintext.
    """
    sign_out(client)
    client.headers["authorization"] = f"Bearer {secret}"


@pytest.fixture
def client(repositories: Any) -> Iterator[TestClient]:
    """A client for the workspaces application, bound to the mocked tables.

    Args:
        repositories: The mocked repository bundle.

    Yields:
        The test client.
    """
    from app.common.api.dependencies.repositories import bind_repositories

    app = build_domain_app(DOMAINS["workspaces"])
    bind_repositories(app, repositories)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def two_workspaces(repositories: Any) -> None:
    """A member who belongs to two workspaces, neither of which they own.

    Args:
        repositories: The mocked repository bundle.
    """
    make_workspace(repositories, WORKSPACE, "bound", OWNER)
    make_workspace(repositories, OTHER_WORKSPACE, "other", OWNER)
    add_member(repositories, WORKSPACE, MEMBER, "member")
    add_member(repositories, OTHER_WORKSPACE, MEMBER, "admin")
    signed_up(repositories, OWNER, MEMBER)


def test_a_session_carries_no_bound_workspace() -> None:
    """A person's session names no workspace, so nothing narrows it."""
    assert bound_workspace_of({"sub": MEMBER}) == ""


def test_a_tenant_claim_is_the_bound_workspace() -> None:
    """A key's or MCP token's tenant claim is the workspace it is held to."""
    assert bound_workspace_of({"sub": MEMBER, "tenant_id": f" {WORKSPACE} "}) == WORKSPACE


@pytest.mark.usefixtures("two_workspaces")
def test_a_personal_key_lists_only_its_bound_workspace(client: TestClient, repositories: Any) -> None:
    """The key's owner belongs to two workspaces, and the key sees only its own."""
    present_key(client, mint_personal_key(repositories, MEMBER, WORKSPACE))

    response = client.get("/api/workspaces")

    assert response.status_code == 200
    rows = response.json()["workspaces"]
    assert [row["id"] for row in rows] == [WORKSPACE]
    assert rows[0]["role"] == "member"


@pytest.mark.usefixtures("two_workspaces")
def test_a_personal_key_lists_nothing_once_its_owner_leaves(client: TestClient, repositories: Any) -> None:
    """Narrowing never falls back to the owner's other workspaces."""
    secret = mint_personal_key(repositories, MEMBER, WORKSPACE)
    repositories.memberships.delete(WORKSPACE, MEMBER)
    present_key(client, secret)

    response = client.get("/api/workspaces")

    assert response.status_code == 200
    assert response.json() == {"workspaces": []}


@pytest.mark.usefixtures("two_workspaces")
def test_an_mcp_token_lists_only_its_bound_workspace(client: TestClient) -> None:
    """A delegated token carrying a tenant claim is narrowed the same way a key is."""
    sign_in(client, MEMBER, scope="issues:read", tenant_id=OTHER_WORKSPACE)

    rows = client.get("/api/workspaces").json()["workspaces"]

    assert [row["id"] for row in rows] == [OTHER_WORKSPACE]


@pytest.mark.usefixtures("two_workspaces")
def test_a_session_still_lists_every_workspace(client: TestClient) -> None:
    """A signed in person sees each workspace they belong to, as before."""
    sign_in(client, MEMBER)

    rows = client.get("/api/workspaces").json()["workspaces"]

    assert sorted(row["id"] for row in rows) == sorted([WORKSPACE, OTHER_WORKSPACE])


@pytest.mark.usefixtures("two_workspaces")
def test_a_personal_key_cannot_create_a_workspace(client: TestClient, repositories: Any) -> None:
    """Creating a workspace needs a session, and the refusal writes nothing."""
    present_key(client, mint_personal_key(repositories, MEMBER, WORKSPACE))

    response = client.post("/api/workspaces", json={"name": "Escape", "slug": "escape"})

    assert response.status_code == 403
    assert response.json()["error_code"] == REFUSED
    owned = [m.workspace_id for m in repositories.memberships.list_workspaces_for_user(MEMBER) if m.role == "owner"]
    assert owned == []


@pytest.mark.usefixtures("two_workspaces")
def test_a_session_still_creates_a_workspace(client: TestClient, repositories: Any) -> None:
    """A signed in person creates a workspace and owns it, as before."""
    sign_in(client, MEMBER)

    response = client.post("/api/workspaces", json={"name": "Mine", "slug": "mine"})

    assert response.status_code == 201
    created = response.json()["id"]
    assert repositories.memberships.get(created, MEMBER).role == "owner"


def invite_outsider(client: TestClient, repositories: Any) -> str:
    """Have the owner invite the outsider to the bound workspace, and return the token.

    The outsider also owns a workspace of their own, which their key is bound to.

    Args:
        client: The test client.
        repositories: The mocked repository bundle.

    Returns:
        The invite token.
    """
    make_workspace(repositories, WORKSPACE, "inviting", OWNER)
    make_workspace(repositories, OTHER_WORKSPACE, "outsiders", OUTSIDER)
    signed_up(repositories, OWNER, OUTSIDER)
    sign_in(client, OWNER)
    response = client.post(f"/api/workspaces/{WORKSPACE}/invites", json={"email": OUTSIDER_EMAIL, "role": "member"})
    assert response.status_code == 201, response.text
    return str(response.json()["token"])


def test_a_personal_key_cannot_accept_an_invite(client: TestClient, repositories: Any) -> None:
    """A key bound to the outsider's workspace cannot join them to another one."""
    token = invite_outsider(client, repositories)
    present_key(client, mint_personal_key(repositories, OUTSIDER, OTHER_WORKSPACE))

    response = client.post("/api/invites/accept", json={"token": token})

    assert response.status_code == 403
    assert response.json()["error_code"] == REFUSED
    assert repositories.memberships.get(WORKSPACE, OUTSIDER) is None


def test_a_session_still_accepts_an_invite(client: TestClient, repositories: Any) -> None:
    """The invited person, signed in, joins as before."""
    token = invite_outsider(client, repositories)
    sign_in(client, OUTSIDER)

    response = client.post("/api/invites/accept", json={"token": token})

    assert response.status_code == 201
    assert repositories.memberships.get(WORKSPACE, OUTSIDER).role == "member"

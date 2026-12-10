"""Agent API keys: an admin mints one from the agent's routes, and it acts as the agent.

The key's subject is the agent's user id, so it reads `/users/me` as the agent
with `kind` `app`, everything written with it is the agent's and reads with the
`app` actor kind, it reaches no other workspace, and deactivating the agent
closes it.
"""

from __future__ import annotations

from typing import Any, Iterator

import pytest
from fastapi.testclient import TestClient

from app.common.composition.domains import DOMAINS
from app.common.composition.wiring import build_domain_app
from app.common.db.dynamo.api_keys import AGENT_KEY_KIND
from tests.common.access.test_key_creator_liveness import TEAM, WORKSPACE, as_key, as_person
from tests.domains.helpers import (
    ADMIN,
    GUEST,
    MEMBER,
    OWNER,
    add_member,
    add_team_member,
    make_team,
    make_user,
    make_workspace,
)

OTHER_WORKSPACE = "01JB00000000000000000000W2"

OTHER_TEAM = "01JB000000000000000000PRJ9"

KEY_BODY = {"name": "Agent key", "scopes": ["issues:read", "issues:write", "comments:write"]}


@pytest.fixture
def client(repositories: Any) -> Iterator[TestClient]:
    """A client carrying every domain, so minting, the account route and issues share one app.

    Args:
        repositories: The all-carrying mocked bundle.

    Yields:
        The test client.
    """
    from app.common.api.dependencies.repositories import bind_repositories

    app = build_domain_app(list(DOMAINS.values()))
    bind_repositories(app, repositories)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def workspace(repositories: Any) -> str:
    """A workspace with one member of each role and one team, beside a second workspace.

    Args:
        repositories: The all-carrying mocked bundle.

    Returns:
        The workspace id.
    """
    make_workspace(repositories, WORKSPACE, "acme", OWNER)
    add_member(repositories, WORKSPACE, ADMIN, "admin")
    add_member(repositories, WORKSPACE, MEMBER, "member")
    add_member(repositories, WORKSPACE, GUEST, "guest")
    make_user(repositories, OWNER, "owner@example.com", "Olive Owner")
    make_user(repositories, ADMIN, "admin@example.com", "Adam Admin")
    make_user(repositories, MEMBER, "member@example.com", "Mo Member")
    make_user(repositories, GUEST, "guest@example.com", "Gale Guest")
    make_team(repositories, WORKSPACE, TEAM, "ABC")
    add_team_member(repositories, WORKSPACE, TEAM, MEMBER, "member")
    make_workspace(repositories, OTHER_WORKSPACE, "other", OWNER)
    make_team(repositories, OTHER_WORKSPACE, OTHER_TEAM, "OTH")
    return WORKSPACE


def create_agent(client: TestClient) -> str:
    """Create one agent as the admin and return its user id.

    Args:
        client: The test client.

    Returns:
        The agent's user id.
    """
    as_person(client, ADMIN)
    response = client.post(f"/api/workspaces/{WORKSPACE}/agents", json={"name": "triage-bot"})
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def mint_agent_key(client: TestClient, agent_id: str) -> dict[str, Any]:
    """Mint one key for the agent as the admin and return the created key.

    Args:
        client: The test client.
        agent_id: The agent's user id.

    Returns:
        The created key, plaintext included.
    """
    as_person(client, ADMIN)
    response = client.post(f"/api/workspaces/{WORKSPACE}/agents/{agent_id}/api-keys", json=KEY_BODY)
    assert response.status_code == 201, response.text
    created: dict[str, Any] = response.json()
    return created


def test_an_admin_mints_a_key_that_acts_as_the_agent(client: TestClient, workspace: str, repositories: Any) -> None:
    """The stored key's subject is the agent and its kind is `agent`; the admin is only its creator."""
    agent_id = create_agent(client)

    created = mint_agent_key(client, agent_id)

    assert created["kind"] == "agent"
    assert created["created_by"] == ADMIN
    stored = repositories.api_keys.get_by_id(WORKSPACE, created["key_id"])
    assert stored.user_id == agent_id
    assert stored.kind == AGENT_KEY_KIND


@pytest.mark.parametrize("caller", [MEMBER, GUEST])
def test_only_an_admin_mints_an_agent_key(client: TestClient, workspace: str, caller: str) -> None:
    """A member or guest is refused before anything is minted."""
    agent_id = create_agent(client)
    as_person(client, caller)

    response = client.post(f"/api/workspaces/{WORKSPACE}/agents/{agent_id}/api-keys", json=KEY_BODY)

    assert response.status_code == 403, response.text


def test_a_key_cannot_mint_an_agent_key(client: TestClient, workspace: str) -> None:
    """Minting needs a signed in admin; an agent key cannot mint itself another."""
    agent_id = create_agent(client)
    as_key(client, mint_agent_key(client, agent_id)["secret"])

    response = client.post(f"/api/workspaces/{WORKSPACE}/agents/{agent_id}/api-keys", json=KEY_BODY)

    assert response.status_code == 403, response.text


def test_a_person_gets_no_agent_key(client: TestClient, workspace: str) -> None:
    """The agent key routes answer 404 for an id that names a person."""
    as_person(client, ADMIN)

    response = client.post(f"/api/workspaces/{WORKSPACE}/agents/{MEMBER}/api-keys", json=KEY_BODY)

    assert response.status_code == 404, response.text


def test_the_general_key_route_mints_no_agent_key(client: TestClient, workspace: str) -> None:
    """`agent` is not a kind the general key route takes, so the agent's routes are the only way in."""
    as_person(client, ADMIN)

    response = client.post(f"/api/workspaces/{WORKSPACE}/api-keys", json={**KEY_BODY, "kind": "agent"})

    assert response.status_code == 422, response.text


def test_an_agent_key_reads_the_agent_as_me(client: TestClient, workspace: str) -> None:
    """`/users/me` with the key names the agent, with kind `app`."""
    agent_id = create_agent(client)
    as_key(client, mint_agent_key(client, agent_id)["secret"])

    response = client.get("/api/users/me")

    assert response.status_code == 200, response.text
    assert response.json()["id"] == agent_id
    assert response.json()["kind"] == "app"


def test_a_person_reads_kind_user(client: TestClient, workspace: str) -> None:
    """A person's own account reads with kind `user`."""
    as_person(client, MEMBER)

    assert client.get("/api/users/me").json()["kind"] == "user"


def test_work_done_with_an_agent_key_is_the_agents(client: TestClient, workspace: str) -> None:
    """An issue and a comment made with the key are authored by the agent, and its history reads `app`."""
    agent_id = create_agent(client)
    as_key(client, mint_agent_key(client, agent_id)["secret"])

    issue = client.post(f"/api/workspaces/{WORKSPACE}/issues", json={"team_id": TEAM, "title": "Found by the agent"})
    assert issue.status_code == 201, issue.text
    issue_id = issue.json()["id"]
    assert issue.json()["created_by"] == agent_id
    comment = client.post(f"/api/workspaces/{WORKSPACE}/issues/{issue_id}/comments", json={"body": "Looking"})
    assert comment.status_code == 201, comment.text
    assert comment.json()["author_id"] == agent_id
    changed = client.patch(f"/api/workspaces/{WORKSPACE}/issues/{issue_id}", json={"priority": "high"})
    assert changed.status_code == 200, changed.text

    as_person(client, MEMBER)
    activity = client.get(f"/api/workspaces/{WORKSPACE}/issues/{issue_id}/activity")

    assert activity.status_code == 200, activity.text
    rows = activity.json()["activity"]
    assert rows
    assert {row["actor_id"] for row in rows} == {agent_id}
    assert {row["actor_kind"] for row in rows} == {"app"}


def test_a_persons_history_still_reads_user(client: TestClient, workspace: str) -> None:
    """Marking agents leaves a person's changes as `user`."""
    as_person(client, MEMBER)
    issue = client.post(f"/api/workspaces/{WORKSPACE}/issues", json={"team_id": TEAM, "title": "By a person"})
    assert issue.status_code == 201, issue.text

    activity = client.get(f"/api/workspaces/{WORKSPACE}/issues/{issue.json()['id']}/activity")

    assert {row["actor_kind"] for row in activity.json()["activity"]} == {"user"}


def test_an_agent_key_reaches_no_other_workspace(client: TestClient, workspace: str) -> None:
    """The key is bound to its workspace, so another workspace refuses it."""
    agent_id = create_agent(client)
    as_key(client, mint_agent_key(client, agent_id)["secret"])

    listed = client.get(f"/api/workspaces/{OTHER_WORKSPACE}/teams")
    created = client.post(f"/api/workspaces/{OTHER_WORKSPACE}/issues", json={"team_id": OTHER_TEAM, "title": "Nope"})

    assert listed.status_code in (401, 403, 404), listed.text
    assert created.status_code in (401, 403, 404), created.text


def test_an_admin_lists_and_revokes_an_agent_key(client: TestClient, workspace: str) -> None:
    """The agent's listing shows its key, and a revoked key stops authenticating."""
    agent_id = create_agent(client)
    created = mint_agent_key(client, agent_id)
    base = f"/api/workspaces/{WORKSPACE}/agents/{agent_id}/api-keys"

    listed = client.get(base)
    assert listed.status_code == 200, listed.text
    assert [key["key_id"] for key in listed.json()["api_keys"]] == [created["key_id"]]

    assert client.delete(f"{base}/{created['key_id']}").status_code == 204
    assert client.get(base).json()["api_keys"][0]["revoked_at"] is not None
    as_key(client, created["secret"])
    assert client.get("/api/users/me").status_code == 401


def test_a_member_cannot_list_or_revoke_an_agent_key(client: TestClient, workspace: str) -> None:
    """Listing and revoking are an admin's, like minting."""
    agent_id = create_agent(client)
    created = mint_agent_key(client, agent_id)
    base = f"/api/workspaces/{WORKSPACE}/agents/{agent_id}/api-keys"
    as_person(client, MEMBER)

    assert client.get(base).status_code == 403
    assert client.delete(f"{base}/{created['key_id']}").status_code == 403


def test_the_agent_routes_revoke_only_the_agents_keys(client: TestClient, workspace: str) -> None:
    """A personal key's id under an agent's routes is not found, so it is not revoked there."""
    agent_id = create_agent(client)
    as_person(client, ADMIN)
    personal = client.post(f"/api/workspaces/{WORKSPACE}/api-keys", json={**KEY_BODY, "kind": "user"}).json()

    response = client.delete(f"/api/workspaces/{WORKSPACE}/agents/{agent_id}/api-keys/{personal["key_id"]}")

    assert response.status_code == 404, response.text


def test_deactivating_the_agent_revokes_its_keys(client: TestClient, workspace: str, repositories: Any) -> None:
    """Every key the agent held is revoked, so none outlives it."""
    agent_id = create_agent(client)
    created = mint_agent_key(client, agent_id)
    as_person(client, ADMIN)

    assert client.delete(f"/api/workspaces/{WORKSPACE}/agents/{agent_id}").status_code == 204

    assert repositories.api_keys.get_by_id(WORKSPACE, created["key_id"]).is_revoked
    as_key(client, created["secret"])
    assert client.get("/api/users/me").status_code == 401

"""A workspace key's write scope stands in for team admin on team-admin routes.

A workspace key acts as the service principal with the fixed `member` role and no
team membership, so the team-admin role check alone refused it on every label,
status and team settings route whatever scopes it carried (STUP-938). For a
workspace key, a route whose `ROUTE_SCOPES` entry is a plain write scope now
admits it on a team it can reach. A personal key and a session keep the
team-admin rule, and a refusal names the role the caller lacks.
"""

from __future__ import annotations

from typing import Any, Iterator, Optional

import pytest
from fastapi.testclient import TestClient

from app.common.composition.domains import DOMAINS
from app.common.composition.wiring import build_domain_app
from tests.domains.helpers import (
    ADMIN,
    MEMBER,
    OWNER,
    add_member,
    add_team_member,
    make_team,
    make_user,
    make_workspace,
    sign_in,
    sign_out,
)

WORKSPACE = "01JB00000000000000000000WS"

TEAM = "01JB000000000000000000PRJ1"

OTHER_TEAM = "01JB000000000000000000PRJ2"

BASE = f"/api/workspaces/{WORKSPACE}"


@pytest.fixture
def client(repositories: Any) -> Iterator[TestClient]:
    """A client carrying every domain, so minting and team administration share one app.

    Args:
        repositories: The in-memory repository bundle.

    Yields:
        A test client over the merged application.
    """
    from app.common.api.dependencies.repositories import bind_repositories

    app = build_domain_app(list(DOMAINS.values()))
    bind_repositories(app, repositories)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def workspace(repositories: Any) -> str:
    """A workspace with an owner, an admin, a plain member of one team, and two teams.

    Args:
        repositories: The in-memory repository bundle.

    Returns:
        The workspace id.
    """
    make_workspace(repositories, WORKSPACE, "acme", OWNER)
    add_member(repositories, WORKSPACE, ADMIN, "admin")
    add_member(repositories, WORKSPACE, MEMBER, "member")
    make_user(repositories, OWNER, "owner@example.com", "Olive Owner")
    make_user(repositories, ADMIN, "admin@example.com", "Adam Admin")
    make_user(repositories, MEMBER, "member@example.com", "Mo Member")
    make_team(repositories, WORKSPACE, TEAM, "ABC")
    make_team(repositories, WORKSPACE, OTHER_TEAM, "XYZ")
    add_team_member(repositories, WORKSPACE, TEAM, MEMBER, "member")
    return WORKSPACE


def mint(
    client: TestClient,
    creator: str,
    kind: str,
    scopes: list[str],
    team_ids: Optional[list[str]] = None,
) -> str:
    """Mint a key over REST as `creator` and return its one plaintext copy.

    Args:
        client: The test client.
        creator: The person minting the key.
        kind: `workspace` for a workspace key, `user` for a personal key.
        scopes: The scopes the key carries.
        team_ids: The teams the key is restricted to, or `None` for every team.

    Returns:
        The key's secret.
    """
    client.headers.pop("authorization", None)
    sign_in(client, creator)
    body: dict[str, Any] = {"name": "A key", "scopes": scopes, "kind": kind}
    if team_ids is not None:
        body["team_ids"] = team_ids
    response = client.post(f"{BASE}/api-keys", json=body)
    assert response.status_code == 201, response.text
    return str(response.json()["secret"])


def as_key(client: TestClient, secret: str) -> None:
    """Make later requests arrive as an API key alone, with no session beside it.

    Args:
        client: The test client.
        secret: The key's plaintext.
    """
    sign_out(client)
    client.headers["authorization"] = f"Bearer {secret}"


def test_a_workspace_key_with_labels_write_creates_updates_and_deletes_a_team_label(
    client: TestClient, workspace: str
) -> None:
    """The scope stands in for team admin across the label lifecycle."""
    secret = mint(client, OWNER, "workspace", ["labels:read", "labels:write"])
    as_key(client, secret)

    created = client.post(f"{BASE}/teams/{TEAM}/labels", json={"name": "Bug", "color": "#eb5757"})
    assert created.status_code == 201, created.text
    label_id = created.json()["id"]

    updated = client.patch(f"{BASE}/teams/{TEAM}/labels/{label_id}", json={"name": "Defect"})
    assert updated.status_code == 200, updated.text
    assert updated.json()["name"] == "Defect"

    deleted = client.delete(f"{BASE}/teams/{TEAM}/labels/{label_id}")
    assert deleted.status_code == 204, deleted.text


def test_a_workspace_key_without_labels_write_is_refused_naming_the_scope(client: TestClient, workspace: str) -> None:
    """The team-admin stand-in grants nothing the key's scopes do not."""
    secret = mint(client, OWNER, "workspace", ["issues:read", "teams:read"])
    as_key(client, secret)

    response = client.post(f"{BASE}/teams/{TEAM}/labels", json={"name": "Bug", "color": "#eb5757"})

    assert response.status_code == 403, response.text
    body = response.json()
    assert body["error_code"] == "INSUFFICIENT_SCOPE"
    assert "labels:write" in body["message"]


def test_a_workspace_key_holding_labels_write_only_through_the_legacy_alias_is_refused(
    client: TestClient, workspace: str
) -> None:
    """`issues:write` satisfies `labels:write` for an old key, but does not stand in for team admin."""
    secret = mint(client, OWNER, "workspace", ["issues:read", "issues:write", "teams:read"])
    as_key(client, secret)

    response = client.post(f"{BASE}/teams/{TEAM}/labels", json={"name": "Bug", "color": "#eb5757"})

    assert response.status_code == 403, response.text
    body = response.json()
    assert body["error_code"] == "INSUFFICIENT_SCOPE"
    assert "labels:write" in body["message"]


def test_a_workspace_key_restricted_to_another_team_is_still_refused(client: TestClient, workspace: str) -> None:
    """A team restriction on the key holds whatever scopes it carries."""
    secret = mint(client, OWNER, "workspace", ["labels:write"], team_ids=[OTHER_TEAM])
    as_key(client, secret)

    response = client.post(f"{BASE}/teams/{TEAM}/labels", json={"name": "Bug", "color": "#eb5757"})

    assert response.status_code == 404, response.text


def test_a_non_admin_members_personal_key_is_refused_naming_the_team_admin_role(
    client: TestClient, workspace: str
) -> None:
    """A personal key acts as its person, who is not a team admin, so the scope does not stand in."""
    secret = mint(client, MEMBER, "user", ["labels:write"])
    as_key(client, secret)

    response = client.post(f"{BASE}/teams/{TEAM}/labels", json={"name": "Bug", "color": "#eb5757"})

    assert response.status_code == 403, response.text
    body = response.json()
    assert body["error_code"] == "FORBIDDEN"
    assert "team admin" in body["message"]


def test_a_non_admin_member_session_is_refused_naming_the_team_admin_role(client: TestClient, workspace: str) -> None:
    """A session keeps the team-admin rule and learns which role it needs."""
    client.headers.pop("authorization", None)
    sign_in(client, MEMBER)

    response = client.post(f"{BASE}/teams/{TEAM}/labels", json={"name": "Bug", "color": "#eb5757"})

    assert response.status_code == 403, response.text
    assert "team admin" in response.json()["message"]


def test_a_workspace_key_with_statuses_write_creates_a_team_status(client: TestClient, workspace: str) -> None:
    """Team statuses follow the same rule as labels."""
    secret = mint(client, OWNER, "workspace", ["statuses:write"])
    as_key(client, secret)

    response = client.post(f"{BASE}/teams/{TEAM}/statuses", json={"name": "In QA", "category": "started"})

    assert response.status_code == 201, response.text


def test_a_workspace_key_without_statuses_write_cannot_create_a_team_status(client: TestClient, workspace: str) -> None:
    """Holding another write scope does not stand in for the status route's own."""
    secret = mint(client, OWNER, "workspace", ["labels:write"])
    as_key(client, secret)

    response = client.post(f"{BASE}/teams/{TEAM}/statuses", json={"name": "In QA", "category": "started"})

    assert response.status_code == 403, response.text
    assert response.json()["error_code"] == "INSUFFICIENT_SCOPE"


def test_a_workspace_key_with_teams_write_updates_team_settings(client: TestClient, workspace: str) -> None:
    """Team settings follow the same rule, through the team update route."""
    secret = mint(client, OWNER, "workspace", ["teams:write"])
    as_key(client, secret)

    response = client.patch(f"{BASE}/teams/{TEAM}", json={"name": "Renamed"})

    assert response.status_code == 200, response.text
    assert response.json()["name"] == "Renamed"


def test_a_workspace_key_still_cannot_reach_a_no_key_access_team_admin_route(
    client: TestClient, workspace: str
) -> None:
    """A team-admin route no key may reach stays closed to a workspace key."""
    secret = mint(client, OWNER, "workspace", ["teams:read", "teams:write"])
    as_key(client, secret)

    response = client.get(f"{BASE}/teams/{TEAM}/webhooks")

    assert response.status_code == 403, response.text


def test_a_workspace_key_with_members_write_cannot_set_a_team_role(client: TestClient, workspace: str) -> None:
    """Setting team roles could mint a team admin, so `members:write` never stands in for team admin."""
    secret = mint(client, OWNER, "workspace", ["members:read", "members:write"])
    as_key(client, secret)

    response = client.put(f"{BASE}/teams/{TEAM}/members/{MEMBER}", json={"role": "admin"})

    assert response.status_code == 403, response.text
    assert "team admin" in response.json()["message"]

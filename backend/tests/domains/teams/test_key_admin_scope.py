"""Route-level team-admin checks hold an API key to the `admin` scope.

A workspace owner implies team admin on every team, but a key that owner mints
without `admin` must not exercise that role at the route layer either: a team
settings route needs only `teams:write`, so the route's own team-admin check is
what keeps the key to the team member its scopes describe. The `role` a team
reads as follows the same rule, so a client never offers an action the key is
refused.
"""

from __future__ import annotations

from typing import Any, Iterator

import pytest
from fastapi.testclient import TestClient

from app.common.composition.domains import DOMAINS
from app.common.composition.wiring import build_domain_app
from tests.domains.helpers import OWNER, add_team_member, make_team, make_workspace, sign_in

WORKSPACE = "01JB00000000000000000000WS"

TEAM = "01JB000000000000000000PRJ1"

TEAM_URL = f"/api/workspaces/{WORKSPACE}/teams/{TEAM}"

TEAMS_URL = f"/api/workspaces/{WORKSPACE}/teams"

CYCLE_SETTINGS_URL = f"{TEAM_URL}/cycle-settings"

WITHOUT_ADMIN = "teams:read teams:write"

WITH_ADMIN = "teams:read teams:write admin"


@pytest.fixture
def client(repositories: Any) -> Iterator[TestClient]:
    """A client for the teams application, bound to the mocked tables.

    Args:
        repositories: The mocked repository bundle.

    Yields:
        The test client.
    """
    from app.common.api.dependencies.repositories import bind_repositories

    app = build_domain_app(DOMAINS["teams"])
    bind_repositories(app, repositories)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def team(repositories: Any) -> str:
    """A workspace whose owner holds no team-admin row on its one team.

    Args:
        repositories: The mocked repository bundle.

    Returns:
        The team's id.
    """
    make_workspace(repositories, WORKSPACE, "acme", OWNER)
    make_team(repositories, WORKSPACE, TEAM, "APO")
    return TEAM


def _sign_in_with_key(client: TestClient, scope: str) -> None:
    """Make later requests arrive as the owner's user key carrying `scope`.

    Args:
        client: The test client whose later requests carry the key's claims.
        scope: The space-separated scopes the key carries.
    """
    sign_in(client, OWNER, actor_kind="api_key", tenant_id=WORKSPACE, scope=scope)


def _role_in_list(client: TestClient, team_id: str) -> str | None:
    """The role the team list reports for one team.

    Args:
        client: The signed-in test client.
        team_id: The team to look up.

    Returns:
        The reported role, or None when the team is absent or carries none.
    """
    response = client.get(TEAMS_URL)
    assert response.status_code == 200
    return next((row["role"] for row in response.json()["teams"] if row["id"] == team_id), None)


def test_an_owners_key_without_admin_cannot_change_team_settings(client: TestClient, team: str) -> None:
    """`teams:write` alone does not let the owner's key administer a team it has no admin row in."""
    del team
    _sign_in_with_key(client, WITHOUT_ADMIN)

    assert client.patch(TEAM_URL, json={"description": "changed"}).status_code == 403
    assert client.patch(CYCLE_SETTINGS_URL, json={"enabled": True}).status_code == 403


def test_an_owners_key_with_admin_changes_team_settings(client: TestClient, team: str) -> None:
    """The same key carrying `admin` acts as the owner and administers the team."""
    del team
    _sign_in_with_key(client, WITH_ADMIN)

    response = client.patch(TEAM_URL, json={"description": "changed"})

    assert response.status_code == 200
    assert response.json()["role"] == "admin"
    assert client.patch(CYCLE_SETTINGS_URL, json={"enabled": True}).status_code == 200


def test_an_owners_session_still_changes_team_settings(client: TestClient, team: str) -> None:
    """A signed-in owner is unrestricted by scopes and keeps the implied team admin."""
    del team
    sign_in(client, OWNER)

    response = client.patch(TEAM_URL, json={"description": "changed"})

    assert response.status_code == 200
    assert response.json()["role"] == "admin"
    assert _role_in_list(client, TEAM) == "admin"


def test_an_owners_key_with_a_team_admin_row_changes_team_settings(
    client: TestClient, team: str, repositories: Any
) -> None:
    """An explicit team-admin row is the holder's own team role, which no workspace scope gates."""
    add_team_member(repositories, WORKSPACE, team, OWNER, "admin")
    _sign_in_with_key(client, WITHOUT_ADMIN)

    assert client.patch(TEAM_URL, json={"description": "changed"}).status_code == 200


def test_a_team_reads_as_member_to_an_owners_key_without_admin(client: TestClient, team: str) -> None:
    """The reported role is the one the key acts as, in the single team and the list alike."""
    _sign_in_with_key(client, WITHOUT_ADMIN)

    response = client.get(TEAM_URL)

    assert response.status_code == 200
    assert response.json()["role"] == "member"
    assert _role_in_list(client, team) == "member"

    _sign_in_with_key(client, WITH_ADMIN)

    assert client.get(TEAM_URL).json()["role"] == "admin"
    assert _role_in_list(client, team) == "admin"


def test_an_owners_personal_key_gets_no_write_scope_stand_in_for_team_admin(client: TestClient, team: str) -> None:
    """Only a workspace key's plain write scope stands in for team admin; a user-bound key still needs `admin`."""
    del team
    _sign_in_with_key(client, "labels:read labels:write")

    response = client.post(f"{TEAM_URL}/labels", json={"name": "Bug", "color": "#eb5757"})

    assert response.status_code == 403
    assert "team admin role" in response.json()["message"]

    _sign_in_with_key(client, "labels:read labels:write admin")

    assert client.post(f"{TEAM_URL}/labels", json={"name": "Bug", "color": "#eb5757"}).status_code == 201

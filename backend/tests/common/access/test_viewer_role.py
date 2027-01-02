"""The viewer workspace role: it reads, and the server refuses every write it attempts.

The central property is walked from the OpenAPI document rather than listed by
hand, so a route added tomorrow is covered the day it lands: every mutating
operation under a workspace answers a viewer 403 `READ_ONLY_ROLE` unless
`OPEN_TO_A_VIEWER` names it, and every
mutating operation outside one has to be named in `OUTSIDE_A_WORKSPACE` with the
reason a viewer's role does not reach it.
"""

from __future__ import annotations

import re
from typing import Any, Iterator

import pytest
from fastapi.testclient import TestClient

from app.common import billing
from app.common.composition.domains import DOMAINS
from app.common.composition.wiring import build_domain_app
from app.common.db.dynamo.api_keys import API_KEY_SCOPES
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

VIEWER = "01JB0000000000000000000VWR"

PLACEHOLDER_ID = "01JB00000000000000000000ZZ"

MUTATING_METHODS = ("post", "put", "patch", "delete")

OUTSIDE_A_WORKSPACE: dict[tuple[str, str], str] = {
    ("POST", "/api/admin/github-app/conversions"): "platform admin only",
    ("POST", "/api/admin/github-app/manifest"): "platform admin only",
    ("POST", "/api/billing/stripe/webhook"): "signed by Stripe, no person",
    ("POST", "/api/discord/interactions"): "signed by Discord; acts through member_context, which refuses a viewer",
    ("POST", "/api/email/unsubscribe"): "the caller's own email preference, by signed link",
    ("POST", "/api/github/webhooks"): "signed by GitHub; inbound writes never attribute to a viewer",
    ("POST", "/api/gitlab/webhooks/{workspace_id}/{connection_id}"): "signed by GitLab, no person",
    ("POST", "/api/invites/accept"): "an invite an admin made decides the role",
    ("POST", "/api/invites/link/join"): "an existing member keeps their role unchanged",
    ("POST", "/api/invites/link/preview"): "reads an invite link",
    ("POST", "/api/mcp"): "transport; write tools refuse a viewer with READ_ONLY_ROLE",
    ("DELETE", "/api/mcp"): "ends the caller's own MCP session",
    ("POST", "/api/scim/v2/Groups"): "SCIM bearer, no person",
    ("POST", "/api/scim/v2/Groups/.search"): "SCIM bearer, no person",
    ("PUT", "/api/scim/v2/Groups/{group_id}"): "SCIM bearer, no person",
    ("PATCH", "/api/scim/v2/Groups/{group_id}"): "SCIM bearer, no person",
    ("DELETE", "/api/scim/v2/Groups/{group_id}"): "SCIM bearer, no person",
    ("POST", "/api/scim/v2/Users"): "SCIM bearer, no person",
    ("POST", "/api/scim/v2/Users/.search"): "SCIM bearer, no person",
    ("PUT", "/api/scim/v2/Users/{user_id}"): "SCIM bearer, no person",
    ("PATCH", "/api/scim/v2/Users/{user_id}"): "SCIM bearer, no person",
    ("DELETE", "/api/scim/v2/Users/{user_id}"): "SCIM bearer, no person",
    ("POST", "/api/shared/issue"): "reads a share link, no person",
    ("POST", "/api/shared/target"): "reads a share link, no person",
    ("POST", "/api/shared/view"): "reads a share link, no person",
    ("POST", "/api/slack/commands"): "signed by Slack; acts through member_context, which refuses a viewer",
    ("POST", "/api/slack/events"): "signed by Slack; acts through member_context, which refuses a viewer",
    ("POST", "/api/slack/interactions"): "signed by Slack; acts through member_context, which refuses a viewer",
    ("DELETE", "/api/users/me/agent-profiles/{name}"): "the caller's own account",
    ("PUT", "/api/users/me/avatar"): "the caller's own account",
    ("DELETE", "/api/users/me/avatar"): "the caller's own account",
    ("POST", "/api/users/me/avatar/uploads"): "the caller's own account",
    ("DELETE", "/api/users/me/connected-apps/{client_id}"): "the caller's own account",
    ("POST", "/api/users/me/deletion"): "the caller's own account",
    ("PATCH", "/api/users/me/preferences"): "the caller's own account",
    ("PATCH", "/api/users/me/profile"): "the caller's own account",
    ("POST", "/api/workspaces"): "creates a new workspace the caller owns, not a write in this one",
    ("POST", "/api/workspaces/sso/join"): "an existing member keeps their role unchanged",
    ("POST", "/v1/alerts"): "alert integration key, no person",
}
"""Every mutating route with no workspace in its path, and why a viewer's role is not what decides it."""

WORKSPACE_PREFIX = "/api/workspaces/{workspace_id}"

UNGUARDED_WORKSPACE_ROUTES = frozenset({("POST", "/api/gitlab/webhooks/{workspace_id}/{connection_id}")})
"""Workspace-scoped mutating routes no person calls, signed by the sender instead."""

OPEN_TO_A_VIEWER = frozenset({("POST", "/api/workspaces/{workspace_id}/reports")})
"""Workspace writes a viewer may make, since reporting content to support changes nothing in the workspace."""


@pytest.fixture
def app() -> Any:
    """Every domain in one application, so the walk covers the whole product surface."""
    return build_domain_app(list(DOMAINS.values()))


@pytest.fixture
def client(app: Any, repositories: Any) -> Iterator[TestClient]:
    """A client on the merged application, bound to the in-memory tables."""
    from app.common.api.dependencies.repositories import bind_repositories

    bind_repositories(app, repositories)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def workspace(repositories: Any) -> str:
    """A workspace with an owner, an admin, a member, a viewer and one team."""
    make_workspace(repositories, WORKSPACE, "acme", OWNER)
    add_member(repositories, WORKSPACE, ADMIN, "admin")
    add_member(repositories, WORKSPACE, MEMBER, "member")
    add_member(repositories, WORKSPACE, VIEWER, "viewer")
    make_user(repositories, OWNER, "owner@example.com", "Olive Owner")
    make_user(repositories, ADMIN, "admin@example.com", "Ada Admin")
    make_user(repositories, MEMBER, "member@example.com", "Mo Member")
    make_user(repositories, VIEWER, "viewer@example.com", "Vi Viewer")
    make_team(repositories, WORKSPACE, TEAM, "ABC")
    add_team_member(repositories, WORKSPACE, TEAM, VIEWER, "admin")
    return WORKSPACE


def mutating_operations(app: Any) -> list[tuple[str, str]]:
    """Every mutating operation the OpenAPI document declares, as (method, path)."""
    paths: dict[str, dict[str, Any]] = app.openapi()["paths"]
    return sorted(
        (method.upper(), path)
        for path, operations in paths.items()
        for method in operations
        if method in MUTATING_METHODS
    )


def concrete(path: str) -> str:
    """A path template with the fixture workspace and team filled in and every other parameter a placeholder."""
    filled = path.replace("{workspace_id}", WORKSPACE).replace("{team_id}", TEAM)
    return re.sub(r"\{[^}]+\}", PLACEHOLDER_ID, filled)


def test_every_mutating_workspace_route_refuses_a_viewer(client: TestClient, app: Any, workspace: str) -> None:
    """A viewer who is even a team admin gets 403 READ_ONLY_ROLE from every write under the workspace."""
    sign_in(client, VIEWER)
    workspace_routes = [
        (method, path)
        for method, path in mutating_operations(app)
        if "{workspace_id}" in path and (method, path) not in UNGUARDED_WORKSPACE_ROUTES | OPEN_TO_A_VIEWER
    ]
    assert len(workspace_routes) > 300

    admitted: list[str] = []
    for method, path in workspace_routes:
        response = client.request(method, concrete(path), json={})
        if response.status_code != 403 or response.json().get("error_code") != "READ_ONLY_ROLE":
            admitted.append(f"{method} {path} -> {response.status_code} {response.text[:120]}")

    assert admitted == []


def test_every_mutating_route_outside_a_workspace_is_classified(app: Any) -> None:
    """A new mutating route with no workspace in its path fails here until its viewer reach is decided."""
    outside = {
        (method, path)
        for method, path in mutating_operations(app)
        if not path.startswith(WORKSPACE_PREFIX) or (method, path) in UNGUARDED_WORKSPACE_ROUTES
    }

    assert outside == set(OUTSIDE_A_WORKSPACE)


def test_a_member_is_not_refused_by_the_viewer_guard(client: TestClient, workspace: str) -> None:
    """The guard keys on the viewer role alone: a member still creates an issue."""
    sign_in(client, MEMBER)

    response = client.post(f"/api/workspaces/{workspace}/issues", json={"team_id": TEAM, "title": "A member's issue"})

    assert response.status_code == 201, response.text


def test_a_viewer_reads_issues_projects_and_documents(client: TestClient, workspace: str) -> None:
    """The reads a signed-in page load makes all answer a viewer."""
    sign_in(client, MEMBER)
    created = client.post(f"/api/workspaces/{workspace}/issues", json={"team_id": TEAM, "title": "Readable"})
    assert created.status_code == 201, created.text
    issue_id = created.json()["id"]
    project = client.post(f"/api/workspaces/{workspace}/projects", json={"name": "Launch", "team_id": TEAM})
    assert project.status_code == 201, project.text
    document = client.post(f"/api/workspaces/{workspace}/teams/{TEAM}/documents", json={"title": "Notes"})
    assert document.status_code == 201, document.text

    sign_in(client, VIEWER)
    issues = client.get(f"/api/workspaces/{workspace}/issues", params={"team_id": TEAM})
    detail = client.get(f"/api/workspaces/{workspace}/issues/{issue_id}")
    projects = client.get(f"/api/workspaces/{workspace}/projects")
    read_project = client.get(f"/api/workspaces/{workspace}/projects/{project.json()['project_id']}")
    read_document = client.get(f"/api/workspaces/{workspace}/documents/{document.json()['document_id']}")
    teams = client.get(f"/api/workspaces/{workspace}/teams")

    assert issues.status_code == 200, issues.text
    assert issue_id in [row["id"] for row in issues.json()["issues"]]
    assert detail.status_code == 200, detail.text
    assert projects.status_code == 200, projects.text
    assert read_project.status_code == 200, read_project.text
    assert read_document.status_code == 200, read_document.text
    assert teams.status_code == 200, teams.text


def test_a_viewers_api_key_reads_and_cannot_write(client: TestClient, repositories: Any, workspace: str) -> None:
    """A key a viewer holds reads, and a write with it is refused as a viewer's write."""
    from webbpulse.identity.api_keys import mint as mint_key

    secret = mint_key(
        user_id=VIEWER,
        tenant_id=WORKSPACE,
        scopes=API_KEY_SCOPES,
        name="A viewer key",
        store=repositories.api_keys,
        created_by=VIEWER,
    ).plaintext
    sign_out(client)
    client.headers["authorization"] = f"Bearer {secret}"

    read = client.get(f"/api/workspaces/{workspace}/teams")
    write = client.post(f"/api/workspaces/{workspace}/issues", json={"team_id": TEAM, "title": "No"})

    assert read.status_code == 200, read.text
    assert write.status_code == 403
    assert write.json()["error_code"] == "READ_ONLY_ROLE"


def test_an_admin_invites_a_viewer(client: TestClient, workspace: str) -> None:
    """Viewer is an invitable role."""
    sign_in(client, ADMIN)

    response = client.post(f"/api/workspaces/{workspace}/invites", json={"email": "new@example.com", "role": "viewer"})

    assert response.status_code == 201, response.text
    assert response.json()["role"] == "viewer"


def test_an_admin_changes_a_members_role_to_viewer_and_back(client: TestClient, workspace: str) -> None:
    """An admin moves a person between member and viewer, and the guard follows the role."""
    sign_in(client, ADMIN)
    demoted = client.patch(f"/api/workspaces/{workspace}/members/{MEMBER}", json={"role": "viewer"})
    assert demoted.status_code == 200, demoted.text
    assert demoted.json()["role"] == "viewer"

    sign_in(client, MEMBER)
    refused = client.post(f"/api/workspaces/{workspace}/issues", json={"team_id": TEAM, "title": "No"})
    assert refused.status_code == 403
    assert refused.json()["error_code"] == "READ_ONLY_ROLE"

    sign_in(client, ADMIN)
    promoted = client.patch(f"/api/workspaces/{workspace}/members/{VIEWER}", json={"role": "member"})
    assert promoted.status_code == 200, promoted.text
    sign_in(client, VIEWER)
    allowed = client.post(f"/api/workspaces/{workspace}/issues", json={"team_id": TEAM, "title": "Yes"})
    assert allowed.status_code == 201, allowed.text


def test_a_viewer_takes_no_paid_seat(repositories: Any, workspace: str) -> None:
    """Owner, admin and member are billed; the viewer is not."""
    assert billing.seat_count(repositories, workspace) == 3


def test_a_viewer_counts_against_the_guest_allowance(repositories: Any, workspace: str) -> None:
    """The plan usage count puts a viewer with the guests, not the paid members."""
    members, guests = repositories.memberships.count_members(workspace)

    assert (members, guests) == (4, 1)

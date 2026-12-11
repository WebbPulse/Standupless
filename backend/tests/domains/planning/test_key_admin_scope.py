"""Team-admin decisions made in code hold an API key to the `admin` scope.

A workspace owner implies team admin on every team, but a key that owner mints
without `admin` must not exercise that role: deleting a project or a cycle
detaches issues, so it stays an administrator's call the key was never granted.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from tests.domains.helpers import OWNER, sign_in
from tests.domains.planning.conftest import TEAM, seed_cycle, seed_project


def _sign_in_with_key(client: TestClient, workspace: str, scope: str) -> None:
    """Make later requests arrive as the owner's user key carrying `scope`.

    Args:
        client: The test client whose later requests carry the key's claims.
        workspace: The workspace the key is bound to.
        scope: The space-separated scopes the key carries.
    """
    sign_in(client, OWNER, actor_kind="api_key", tenant_id=workspace, scope=scope)


def _project_path(workspace: str, project_id: str) -> str:
    """The path of one project.

    Args:
        workspace: The project's workspace.
        project_id: The project's id.

    Returns:
        The project's route path.
    """
    return f"/api/workspaces/{workspace}/projects/{project_id}"


def _cycle_path(workspace: str, cycle_id: str) -> str:
    """The path of one cycle.

    Args:
        workspace: The cycle's workspace.
        cycle_id: The cycle's id.

    Returns:
        The cycle's route path.
    """
    return f"/api/workspaces/{workspace}/cycles/{cycle_id}"


def test_an_owners_key_without_admin_cannot_delete_a_project(client: TestClient, workspace: str) -> None:
    """The owner holds no team-admin row, so only the `admin` scope lets their key delete."""
    sign_in(client, OWNER)
    project_id = seed_project(client, workspace)["project_id"]

    _sign_in_with_key(client, workspace, "projects:read projects:write")
    assert client.delete(_project_path(workspace, project_id)).status_code == 403

    _sign_in_with_key(client, workspace, "projects:read projects:write admin")
    assert client.delete(_project_path(workspace, project_id)).status_code == 204


def test_an_owners_session_still_deletes_a_project(client: TestClient, workspace: str) -> None:
    """A signed-in owner is unrestricted by scopes and keeps the implied team admin."""
    sign_in(client, OWNER)
    project_id = seed_project(client, workspace)["project_id"]

    assert client.delete(_project_path(workspace, project_id)).status_code == 204


def test_an_owners_key_without_admin_cannot_delete_a_cycle(client: TestClient, workspace: str) -> None:
    """Deleting a cycle is the same team-admin call, held to the same scope."""
    sign_in(client, OWNER)
    cycle_id = seed_cycle(client, workspace)["cycle_id"]

    _sign_in_with_key(client, workspace, "cycles:read cycles:write")
    assert client.delete(_cycle_path(workspace, cycle_id), params={"team_id": TEAM}).status_code == 403

    _sign_in_with_key(client, workspace, "cycles:read cycles:write admin")
    assert client.delete(_cycle_path(workspace, cycle_id), params={"team_id": TEAM}).status_code == 204


def test_an_owners_session_still_deletes_a_cycle(client: TestClient, workspace: str) -> None:
    """A signed-in owner deletes a cycle in a team they hold no explicit row in."""
    sign_in(client, OWNER)
    cycle_id = seed_cycle(client, workspace)["cycle_id"]

    assert client.delete(_cycle_path(workspace, cycle_id), params={"team_id": TEAM}).status_code == 204

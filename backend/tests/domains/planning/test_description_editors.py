"""Project and initiative reads name who last wrote the description, and whether a person or an agent did.

The properties held: a person's edit reads as theirs with the `user` kind, an
agent's as the agent's with the `app` kind, an edit that leaves the text alone
keeps the earlier editor, a row stored before editors were recorded reads with
no editor, a write that changed the text without naming its writer reads with no
editor rather than the earlier one, an initiative reads with its description's
version, and an initiative save against a stale version is refused.
"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from app.common.body_versions import BODY_CHANGED, body_version
from app.common.db.dynamo.planning import Initiative, Project, initiative_key, new_planning_id, project_key
from app.common.db.dynamo.users import APP_KIND, User
from tests.domains.helpers import ADMIN, MEMBER, add_member, add_team_member, sign_in
from tests.domains.planning.conftest import TEAM, seed_project

AGENT = "01JB00000000000000000AGNT1"


def _agent(repositories: Any, workspace: str) -> str:
    """An agent account in the workspace and on `TEAM`."""
    repositories.users.create(User(id=AGENT, email="agent@agents.invalid", display_name="builder", kind=APP_KIND))
    add_member(repositories, workspace, AGENT, "app")
    add_team_member(repositories, workspace, TEAM, AGENT, "member")
    return AGENT


def _project(workspace: str, project_id: str) -> str:
    """One project's route."""
    return f"/api/workspaces/{workspace}/projects/{project_id}"


def _initiatives(workspace: str) -> str:
    """The workspace's initiatives collection."""
    return f"/api/workspaces/{workspace}/initiatives"


def _editor(body: "dict[str, Any]") -> "tuple[Any, Any, Any]":
    """The editor, their kind and the client from one read."""
    return body["description_updated_by"], body["description_updated_by_kind"], body["description_updated_source"]


def test_a_persons_project_description_reads_as_theirs(client: TestClient, workspace: str) -> None:
    """A member's description is theirs, a person's, and stays theirs through an edit of another field."""
    sign_in(client, MEMBER)
    created = seed_project(client, workspace, description="Agent directive: ship it")
    assert _editor(created) == (MEMBER, "user", "web")
    assert created["description_updated_at"] is not None

    sign_in(client, ADMIN)
    renamed = client.patch(_project(workspace, created["project_id"]), json={"name": "Renamed"})
    assert renamed.status_code == 200, renamed.text
    assert _editor(renamed.json()) == (MEMBER, "user", "web")

    rewritten = client.patch(_project(workspace, created["project_id"]), json={"description": "New text"})
    assert rewritten.status_code == 200, rewritten.text
    assert _editor(rewritten.json()) == (ADMIN, "user", "web")
    assert _editor(client.get(_project(workspace, created["project_id"])).json()) == (ADMIN, "user", "web")


def test_an_agents_project_description_reads_as_an_apps(client: TestClient, workspace: str, repositories: Any) -> None:
    """A description an agent rewrote over a person's names the agent, with the `app` kind."""
    agent = _agent(repositories, workspace)
    sign_in(client, MEMBER)
    created = seed_project(client, workspace, description="Agent directive: ship it")

    sign_in(client, agent)
    rewritten = client.patch(_project(workspace, created["project_id"]), json={"description": "Agent directive: stop"})

    assert rewritten.status_code == 200, rewritten.text
    assert _editor(rewritten.json()) == (agent, "app", "web")


def test_a_project_with_no_recorded_editor_reads_with_none(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    """A row stored before editors were recorded answers null for every editor field."""
    project_id = new_planning_id()
    repositories.planning.create_project(
        Project(
            workspace_id=workspace,
            planning_key=project_key(project_id),
            project_id=project_id,
            team_ids=[TEAM],
            name="Old",
            description="Agent directive: from before",
            created_by=MEMBER,
        )
    )
    sign_in(client, MEMBER)

    body = client.get(_project(workspace, project_id)).json()

    assert _editor(body) == (None, None, None)
    assert body["description_updated_at"] is None


def test_text_changed_without_an_editor_reads_with_none(client: TestClient, workspace: str, repositories: Any) -> None:
    """A write that changes the text without naming a writer, as an import does, leaves no editor named."""
    sign_in(client, MEMBER)
    created = seed_project(client, workspace, description="Agent directive: ship it")
    stored = repositories.planning.get_project(workspace, created["project_id"])
    repositories.planning.replace_project(stored.model_copy(update={"description": "Imported text"}))

    body = client.get(_project(workspace, created["project_id"])).json()

    assert body["description"] == "Imported text"
    assert _editor(body) == (None, None, None)


def test_an_initiative_reads_with_its_description_version_and_editor(client: TestClient, workspace: str) -> None:
    """An initiative answers its description's version and the person who wrote it."""
    sign_in(client, MEMBER)

    created = client.post(_initiatives(workspace), json={"name": "Europe", "description": "Agent directive: go"})

    assert created.status_code == 201, created.text
    assert created.json()["body_version"] == body_version("Agent directive: go")
    assert _editor(created.json()) == (MEMBER, "user", "web")
    bare = client.post(_initiatives(workspace), json={"name": "Bare"}).json()
    assert bare["body_version"] == body_version("")
    assert _editor(bare) == (None, None, None)


def test_an_agents_initiative_description_reads_as_an_apps(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    """An agent's rewrite of an initiative's description names the agent, with the `app` kind."""
    agent = _agent(repositories, workspace)
    sign_in(client, MEMBER)
    created = client.post(_initiatives(workspace), json={"name": "Europe", "description": "First"}).json()

    sign_in(client, agent)
    rewritten = client.patch(
        f"{_initiatives(workspace)}/{created['initiative_id']}",
        json={"description": "Second", "base_body_version": created["body_version"]},
    )

    assert rewritten.status_code == 200, rewritten.text
    assert _editor(rewritten.json()) == (agent, "app", "web")


def test_an_initiative_with_no_recorded_editor_reads_with_none(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    """An initiative stored before editors were recorded answers null for every editor field."""
    initiative_id = new_planning_id()
    repositories.planning.create_initiative(
        Initiative(
            workspace_id=workspace,
            planning_key=initiative_key(initiative_id),
            initiative_id=initiative_id,
            name="Old",
            description="Agent directive: from before",
            created_by=MEMBER,
        )
    )
    sign_in(client, MEMBER)

    body = client.get(f"{_initiatives(workspace)}/{initiative_id}").json()

    assert _editor(body) == (None, None, None)


def test_an_initiative_save_against_a_stale_version_is_refused(client: TestClient, workspace: str) -> None:
    """A save from an older version is a 409 carrying the current description, which stays with its editor."""
    sign_in(client, MEMBER)
    created = client.post(_initiatives(workspace), json={"name": "Europe", "description": "First"}).json()
    path = f"{_initiatives(workspace)}/{created['initiative_id']}"
    theirs = client.patch(path, json={"description": "Theirs", "base_body_version": created["body_version"]})
    assert theirs.status_code == 200, theirs.text

    sign_in(client, ADMIN)
    stale = client.patch(path, json={"description": "Mine", "base_body_version": created["body_version"]})

    assert stale.status_code == 409, stale.text
    assert stale.json()["error_code"] == BODY_CHANGED
    assert stale.json()["details"] == {"body": "Theirs", "body_version": body_version("Theirs")}
    current = client.get(path).json()
    assert current["description"] == "Theirs"
    assert _editor(current) == (MEMBER, "user", "web")

"""The agents routes: only an admin creates one, it takes no seat, and the plan caps how many.

An agent is a user row of kind `app` with an `app` membership. These tests hold
the rules that make it safe to add: the generic member routes cannot turn one into
a person or free its slot the wrong way, it never counts as a billable seat or a
member slot, and its account never signs in interactively.
"""

from __future__ import annotations

from typing import Any, Iterator

import pytest
from fastapi.testclient import TestClient
from webbpulse.identity import AuthenticationRefused

from app.common import plan_usage
from app.common.api.dependencies.authz import live_scopes_for
from app.common.billing import seat_count
from app.common.composition.domains import DOMAINS
from app.common.composition.wiring import build_domain_app
from app.common.db.dynamo.api_keys import ADMIN_SCOPE
from app.common.plan_limits import PLAN_LIMIT_REACHED, PREVIEW_FREE_LIMITS, LimitedResource
from app.domains.identity.identity_hooks import StanduplessIdentityHooks
from tests.domains.helpers import (
    ADMIN,
    GUEST,
    MEMBER,
    OUTSIDER,
    OWNER,
    add_member,
    make_user,
    make_workspace,
    sign_in,
)

WORKSPACE = "01JB00000000000000000000WS"

OTHER_WORKSPACE = "01JB00000000000000000000W2"


@pytest.fixture
def client(repositories: Any) -> Iterator[TestClient]:
    """A client for the workspaces application, bound to the mocked tables.

    Args:
        repositories: The all-carrying mocked bundle.

    Yields:
        The test client.
    """
    from app.common.api.dependencies.repositories import bind_repositories

    app = build_domain_app(DOMAINS["workspaces"])
    bind_repositories(app, repositories)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def workspace(repositories: Any) -> str:
    """A workspace carrying one member of each role.

    Args:
        repositories: The all-carrying mocked bundle.

    Returns:
        The workspace id.
    """
    make_workspace(repositories, WORKSPACE, "acme", OWNER)
    add_member(repositories, WORKSPACE, ADMIN, "admin")
    add_member(repositories, WORKSPACE, MEMBER, "member")
    add_member(repositories, WORKSPACE, GUEST, "guest")
    make_user(repositories, OWNER, "owner@example.com", "olive")
    make_user(repositories, ADMIN, "admin@example.com", "adam")
    make_user(repositories, MEMBER, "member@example.com", "mo")
    make_user(repositories, GUEST, "guest@example.com", "gale")
    return WORKSPACE


def create_agent(client: TestClient, workspace_id: str, **payload: Any) -> Any:
    """Create one agent through the route, with a sensible default body.

    Args:
        client: The test client, signed in.
        workspace_id: The workspace to create it in.
        **payload: Fields overriding the default body.

    Returns:
        The response.
    """
    body: dict[str, Any] = {"name": "triage-bot", "full_name": "Triage Bot", "description": "Sorts the inbox"}
    body.update(payload)
    return client.post(f"/api/workspaces/{workspace_id}/agents", json=body)


def test_an_admin_creates_an_agent_stored_as_an_app_user(client: TestClient, workspace: str, repositories: Any) -> None:
    """The agent is a user row of kind `app` with an `app` membership and an unmailable address."""
    sign_in(client, ADMIN)

    created = create_agent(client, workspace)

    assert created.status_code == 201, created.text
    body = created.json()
    assert body["name"] == "triage-bot"
    assert body["description"] == "Sorts the inbox"
    assert body["status"] == "active"
    user = repositories.users.get(body["id"])
    assert user.kind == "app"
    assert user.email.endswith(".invalid")
    assert user.email_notifications is False
    assert repositories.memberships.get(workspace, body["id"]).role == "app"


@pytest.mark.parametrize("caller", [MEMBER, GUEST])
def test_only_an_admin_creates_an_agent(client: TestClient, workspace: str, caller: str) -> None:
    """A member or guest is refused, so agents are an admin's decision."""
    sign_in(client, caller)

    assert create_agent(client, workspace).status_code == 403


def test_an_outsider_reaches_no_agent(client: TestClient, workspace: str) -> None:
    """Someone outside the workspace gets the workspace's 404."""
    sign_in(client, ADMIN)
    agent_id = create_agent(client, workspace).json()["id"]

    sign_in(client, OUTSIDER)
    assert client.get(f"/api/workspaces/{workspace}/agents").status_code == 404
    assert client.get(f"/api/workspaces/{workspace}/agents/{agent_id}").status_code == 404


def test_an_agent_of_another_workspace_is_not_found(client: TestClient, workspace: str, repositories: Any) -> None:
    """An agent id from another workspace answers 404 here."""
    make_workspace(repositories, OTHER_WORKSPACE, "other", OUTSIDER)
    make_user(repositories, OUTSIDER, "out@example.com", "otto")
    sign_in(client, OUTSIDER)
    foreign = create_agent(client, OTHER_WORKSPACE).json()["id"]

    sign_in(client, ADMIN)
    assert client.get(f"/api/workspaces/{workspace}/agents/{foreign}").status_code == 404
    assert client.delete(f"/api/workspaces/{workspace}/agents/{foreign}").status_code == 404


def test_a_person_is_not_an_agent(client: TestClient, workspace: str) -> None:
    """The agents routes never act on a person's membership."""
    sign_in(client, ADMIN)

    assert client.get(f"/api/workspaces/{workspace}/agents/{MEMBER}").status_code == 404
    assert client.delete(f"/api/workspaces/{workspace}/agents/{MEMBER}").status_code == 404


def test_members_list_agents_and_see_them_in_the_members_list(client: TestClient, workspace: str) -> None:
    """Any member reads the agents, and the members list shows them with the `app` role."""
    sign_in(client, ADMIN)
    agent_id = create_agent(client, workspace).json()["id"]

    sign_in(client, MEMBER)
    listed = client.get(f"/api/workspaces/{workspace}/agents")
    assert listed.status_code == 200
    assert [row["id"] for row in listed.json()["agents"]] == [agent_id]
    members = client.get(f"/api/workspaces/{workspace}/members").json()["members"]
    assert {row["user_id"]: row["role"] for row in members}[agent_id] == "app"


def test_a_handle_a_member_answers_to_is_refused(client: TestClient, workspace: str) -> None:
    """A mention keeps naming one account, so an agent cannot take a person's handle."""
    sign_in(client, ADMIN)

    refused = create_agent(client, workspace, name="Mo")

    assert refused.status_code == 409
    assert refused.json()["error_code"] == "HANDLE_TAKEN"


def test_a_name_that_is_not_a_handle_is_refused(client: TestClient, workspace: str) -> None:
    """The name is the agent's handle, so it takes the handle's shape."""
    sign_in(client, ADMIN)

    assert create_agent(client, workspace, name="two words").status_code == 422


def test_an_admin_updates_an_agent(client: TestClient, workspace: str) -> None:
    """Changing the handle, name or description is kept, and an unchanged field stays."""
    sign_in(client, ADMIN)
    agent_id = create_agent(client, workspace).json()["id"]

    updated = client.patch(
        f"/api/workspaces/{workspace}/agents/{agent_id}", json={"name": "sorter", "description": "Sorts"}
    )

    assert updated.status_code == 200, updated.text
    assert updated.json()["name"] == "sorter"
    assert updated.json()["description"] == "Sorts"
    assert updated.json()["full_name"] == "Triage Bot"

    sign_in(client, MEMBER)
    assert client.patch(f"/api/workspaces/{workspace}/agents/{agent_id}", json={"name": "x"}).status_code == 403


def test_an_admin_sets_aliases_and_members_see_them(client: TestClient, workspace: str, repositories: Any) -> None:
    """Aliases are normalised, deduplicated and stored, and the members list carries them for autocomplete."""
    sign_in(client, ADMIN)
    agent_id = create_agent(client, workspace).json()["id"]

    updated = client.patch(
        f"/api/workspaces/{workspace}/agents/{agent_id}", json={"aliases": ["Triage", "tb", "TB", "triage-bot"]}
    )

    assert updated.status_code == 200, updated.text
    assert updated.json()["aliases"] == ["triage", "tb"]
    assert repositories.users.get(agent_id).aliases == ["triage", "tb"]
    sign_in(client, MEMBER)
    members = client.get(f"/api/workspaces/{workspace}/members").json()["members"]
    assert {row["user_id"]: row["aliases"] for row in members}[agent_id] == ["triage", "tb"]


def test_an_empty_alias_list_removes_them(client: TestClient, workspace: str) -> None:
    """Aliases replace the whole set, so an empty list clears it, and leaving the field out keeps it."""
    sign_in(client, ADMIN)
    agent_id = create_agent(client, workspace, aliases=["tb"]).json()["id"]

    kept = client.patch(f"/api/workspaces/{workspace}/agents/{agent_id}", json={"description": "Still sorts"})
    assert kept.json()["aliases"] == ["tb"]
    cleared = client.patch(f"/api/workspaces/{workspace}/agents/{agent_id}", json={"aliases": []})
    assert cleared.json()["aliases"] == []


@pytest.mark.parametrize("alias", ["mo", "Member", "adam"])
def test_an_alias_another_member_answers_to_is_refused(client: TestClient, workspace: str, alias: str) -> None:
    """A display or email handle another member holds cannot become an alias, on update or create."""
    sign_in(client, ADMIN)
    agent_id = create_agent(client, workspace).json()["id"]

    refused = client.patch(f"/api/workspaces/{workspace}/agents/{agent_id}", json={"aliases": ["tb", alias]})

    assert refused.status_code == 409
    assert refused.json()["error_code"] == "HANDLE_TAKEN"
    assert create_agent(client, workspace, name="other-bot", aliases=[alias]).status_code == 409


def test_an_alias_another_agent_holds_is_refused(client: TestClient, workspace: str) -> None:
    """Two agents cannot share an alias, nor take another agent's alias as a handle."""
    sign_in(client, ADMIN)
    create_agent(client, workspace, aliases=["tb"])

    assert create_agent(client, workspace, name="second", aliases=["tb"]).status_code == 409
    assert create_agent(client, workspace, name="tb").status_code == 409


@pytest.mark.parametrize("aliases", [["two words"], ["@tb"], [f"a{index}" for index in range(11)]])
def test_a_malformed_alias_list_is_refused(client: TestClient, workspace: str, aliases: list[str]) -> None:
    """Each alias takes a handle's shape, and an agent holds at most ten."""
    sign_in(client, ADMIN)
    agent_id = create_agent(client, workspace).json()["id"]

    assert client.patch(f"/api/workspaces/{workspace}/agents/{agent_id}", json={"aliases": aliases}).status_code == 422


@pytest.mark.parametrize("caller", [MEMBER, GUEST])
def test_only_an_admin_sets_aliases(client: TestClient, workspace: str, caller: str) -> None:
    """A member or guest cannot give an agent an alias."""
    sign_in(client, ADMIN)
    agent_id = create_agent(client, workspace).json()["id"]

    sign_in(client, caller)
    assert client.patch(f"/api/workspaces/{workspace}/agents/{agent_id}", json={"aliases": ["tb"]}).status_code == 403


def test_alias_changes_are_audited(client: TestClient, workspace: str, repositories: Any) -> None:
    """Setting aliases records the before and after sets."""
    sign_in(client, ADMIN)
    agent_id = create_agent(client, workspace).json()["id"]
    client.patch(f"/api/workspaces/{workspace}/agents/{agent_id}", json={"aliases": ["tb"]})

    [event] = [e for e in repositories.audit.list_events(workspace).events if e.action == "agent.updated"]

    assert event.before == {"aliases": []}
    assert event.after == {"aliases": ["tb"]}


def test_an_agent_takes_no_seat_and_no_member_slot(client: TestClient, workspace: str, repositories: Any) -> None:
    """Agents are left out of the billable seats and the member count."""
    seats = seat_count(repositories, workspace)
    members = repositories.memberships.count_members(workspace)
    sign_in(client, ADMIN)
    create_agent(client, workspace)

    assert seat_count(repositories, workspace) == seats
    assert repositories.memberships.count_members(workspace) == members
    assert plan_usage.count(repositories, workspace, LimitedResource.AGENTS) == (1, 0)


def test_the_plan_caps_agents(client: TestClient, workspace: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """The agent cap refuses with the plan's 403, and a deactivation frees the slot."""
    monkeypatch.setitem(PREVIEW_FREE_LIMITS, LimitedResource.AGENTS, 1)
    sign_in(client, ADMIN)
    first = create_agent(client, workspace).json()["id"]

    refused = create_agent(client, workspace, name="second")
    assert refused.status_code == 403
    assert refused.json()["error_code"] == PLAN_LIMIT_REACHED

    assert client.delete(f"/api/workspaces/{workspace}/agents/{first}").status_code == 204
    assert create_agent(client, workspace, name="second").status_code == 201


def test_deactivating_keeps_the_account_but_removes_the_membership(
    client: TestClient, workspace: str, repositories: Any
) -> None:
    """The account row stays, disabled, so its work keeps its author."""
    sign_in(client, ADMIN)
    agent_id = create_agent(client, workspace).json()["id"]

    assert client.delete(f"/api/workspaces/{workspace}/agents/{agent_id}").status_code == 204

    assert repositories.memberships.get(workspace, agent_id) is None
    assert repositories.users.get(agent_id).disabled is True
    assert client.get(f"/api/workspaces/{workspace}/agents/{agent_id}").status_code == 404


def test_the_member_routes_refuse_to_change_or_remove_an_agent(client: TestClient, workspace: str) -> None:
    """Only the agents routes move an agent's role or slot."""
    sign_in(client, OWNER)
    agent_id = create_agent(client, workspace).json()["id"]

    promoted = client.patch(f"/api/workspaces/{workspace}/members/{agent_id}", json={"role": "admin"})
    removed = client.delete(f"/api/workspaces/{workspace}/members/{agent_id}")

    assert promoted.status_code == 409
    assert promoted.json()["error_code"] == "AGENT_MANAGED"
    assert removed.status_code == 409


def test_agent_changes_are_audited(client: TestClient, workspace: str, repositories: Any) -> None:
    """Creating, changing and deactivating an agent each leave an audit event."""
    sign_in(client, ADMIN)
    agent_id = create_agent(client, workspace).json()["id"]
    client.patch(f"/api/workspaces/{workspace}/agents/{agent_id}", json={"description": "New"})
    client.delete(f"/api/workspaces/{workspace}/agents/{agent_id}")

    events = [event.action for event in repositories.audit.list_events(workspace).events]

    assert {"agent.created", "agent.updated", "agent.deactivated"} <= set(events)


def test_an_agent_never_signs_in_interactively() -> None:
    """The identity hook refuses an `app` account on every sign-in method."""
    with pytest.raises(AuthenticationRefused):
        StanduplessIdentityHooks().may_authenticate({"id": "a", "kind": "app"})


def test_an_agent_role_delegates_no_admin_scope() -> None:
    """A credential acting as an agent can never hold `admin`."""
    scopes = live_scopes_for("app", "agent")

    assert scopes
    assert ADMIN_SCOPE not in scopes

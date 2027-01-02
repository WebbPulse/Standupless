"""Who reaches a team named in the path, on every team-scoped route.

The team dependency declares `team_id` as a path parameter so the OpenAPI document
carries it. These tests hold the answers to a team the caller may not reach: an
unknown, malformed or other workspace's id is the same not-found on every route,
never a validation error and never a different refusal that would tell a caller
what exists.
"""

from __future__ import annotations

import re
from typing import Any, Iterator
from urllib.parse import quote

import pytest
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient

from app.common.api.dependencies.authz import TEAM_SCOPED, Capability
from app.common.composition.domains import DOMAINS
from app.common.composition.wiring import build_domain_app
from app.common.team_refs import TEAM_NOT_FOUND_CODE, team_not_found_message
from tests.domains.helpers import (
    ADMIN,
    GUEST,
    MEMBER,
    OUTSIDER,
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

OTHER_WORKSPACE = "01JB00000000000000000000W2"

TEAM = "01JB000000000000000000PRJ1"

PRIVATE_TEAM = "01JB000000000000000000PRJ2"

FOREIGN_TEAM = "01JB000000000000000000PRJ3"

UNKNOWN_TEAM = "01JB000000000000000000PRJ7"

UNREACHABLE = {
    "unknown": UNKNOWN_TEAM,
    "other workspace": FOREIGN_TEAM,
    "malformed": "not a team!",
    "non-ascii": "équipe",
    "control character": "a\x01b",
    "too long": "x" * 300,
}
"""Team ids no caller of `WORKSPACE` can reach, by what is wrong with each."""

NOT_FOUND = {"success": False, "status": 404, "message": "Resource not found", "error_code": "NOT_FOUND"}

Operation = tuple[str, str, Capability]


@pytest.fixture
def client(repositories: Any) -> Iterator[TestClient]:
    """A client carrying every domain, over two workspaces and a private team."""
    from app.common.api.dependencies.repositories import bind_repositories

    for user_id, name in ((OWNER, "owner"), (ADMIN, "admin"), (MEMBER, "member"), (GUEST, "guest"), (OUTSIDER, "out")):
        make_user(repositories, user_id, f"{name}@example.com", name.title())
    make_workspace(repositories, WORKSPACE, "acme", OWNER)
    repositories.workspaces.set_billing(WORKSPACE, plan="business")
    make_workspace(repositories, OTHER_WORKSPACE, "other", OUTSIDER)
    add_member(repositories, WORKSPACE, ADMIN, "admin")
    add_member(repositories, WORKSPACE, MEMBER, "member")
    add_member(repositories, WORKSPACE, GUEST, "guest")
    make_team(repositories, WORKSPACE, TEAM, "ABC")
    make_team(repositories, WORKSPACE, PRIVATE_TEAM, "PRV")
    make_team(repositories, OTHER_WORKSPACE, FOREIGN_TEAM, "FOR")
    add_team_member(repositories, WORKSPACE, TEAM, GUEST, "member")

    app = build_domain_app(list(DOMAINS.values()))
    bind_repositories(app, repositories)
    with TestClient(app) as test_client:
        sign_in(test_client, OWNER)
        hidden = test_client.patch(f"/api/workspaces/{WORKSPACE}/teams/{PRIVATE_TEAM}", json={"private": True})
        assert hidden.status_code == 200, hidden.text
        yield test_client


def operations(client: TestClient) -> list[Operation]:
    """Every team-scoped operation the app serves, with the capability guarding it."""
    found: list[Operation] = []
    for context in iter_route_contexts(client.app.routes):  # type: ignore[attr-defined]
        dependant = getattr(context.original_route, "dependant", None)
        for dependency in getattr(dependant, "dependencies", ()):
            capability = getattr(dependency.call, "__wrapped_capability__", None)
            if capability in TEAM_SCOPED:
                found.extend((method, context.path or "", capability) for method in sorted(context.methods or ()))
    return sorted(found)


def call(client: TestClient, method: str, template: str, team: str) -> tuple[int, Any]:
    """One bodyless request on a team, answering the status and the body without its request id."""
    path = template.replace("{workspace_id}", WORKSPACE).replace("{team_id}", quote(team, safe=""))
    response = client.request(method, re.sub(r"{\w+(:\w+)?}", "01JB000000000000000000NONE", path))
    try:
        body = response.json()
    except ValueError:
        return response.status_code, response.text
    if isinstance(body, dict):
        body.pop("request_id", None)
    return response.status_code, body


def team_not_found_body(team: str) -> dict[str, Any]:
    """The not-found body naming a team."""
    return {
        "success": False,
        "status": 404,
        "message": team_not_found_message(team),
        "error_code": TEAM_NOT_FOUND_CODE,
    }


def test_every_team_scoped_route_names_its_team_in_the_path(client: TestClient) -> None:
    """A team-scoped capability is only declared where the path carries the team it is decided on."""
    found = operations(client)
    assert len(found) > 100
    assert [path for _, path, _ in found if "{team_id}" not in path] == []


@pytest.mark.parametrize("team", UNREACHABLE.values(), ids=UNREACHABLE.keys())
def test_an_unreachable_team_is_the_same_not_found_everywhere(client: TestClient, team: str) -> None:
    """The owner gets the team's not-found, whatever is wrong with the id."""
    sign_in(client, OWNER)
    answers = {
        (method, path): call(client, method, path, team)
        for method, path, capability in operations(client)
        if capability is not Capability.TEAM_DELETE
    }
    assert {key: answer for key, answer in answers.items() if answer != (404, team_not_found_body(team))} == {}


@pytest.mark.parametrize("team", (" ", "\t"), ids=("space", "tab"))
def test_a_blank_team_is_not_found(client: TestClient, team: str) -> None:
    """A blank id is the plain not-found, not a validation error."""
    sign_in(client, OWNER)
    answers = {(method, path): call(client, method, path, team) for method, path, _ in operations(client)}
    assert {key: answer for key, answer in answers.items() if answer != (404, NOT_FOUND)} == {}


@pytest.mark.parametrize("team", (TEAM, UNKNOWN_TEAM, FOREIGN_TEAM, "not a team!", " "))
def test_a_caller_outside_the_workspace_learns_nothing_about_its_teams(client: TestClient, team: str) -> None:
    """A stranger gets one answer for a real team and for none, and a signed-out caller a 401."""
    sign_in(client, OUTSIDER)
    strangers = {(method, path): call(client, method, path, team) for method, path, _ in operations(client)}
    assert {key: answer for key, answer in strangers.items() if answer != (404, NOT_FOUND)} == {}

    sign_out(client)
    statuses = {call(client, method, path, team)[0] for method, path, _ in operations(client)}
    assert statuses == {401}


@pytest.mark.parametrize("caller", (MEMBER, GUEST), ids=("member", "guest"))
def test_a_private_team_reads_as_absent_to_a_caller_outside_it(client: TestClient, caller: str) -> None:
    """A private team answers exactly what an unknown one does, so its existence stays hidden."""
    sign_in(client, caller)
    for method, path, _ in operations(client):
        status, body = call(client, method, path, PRIVATE_TEAM)
        unknown_status, unknown_body = call(client, method, path, UNKNOWN_TEAM)
        assert status == unknown_status, f"{method} {path}"
        assert str(body).replace(PRIVATE_TEAM, UNKNOWN_TEAM) == str(unknown_body), f"{method} {path}"


def test_a_member_still_reads_their_team_and_cannot_administer_it(client: TestClient) -> None:
    """The team a member may see answers 200 on a read and 403 on its administration."""
    sign_in(client, MEMBER)
    team = "/api/workspaces/{workspace_id}/teams/{team_id}"
    assert call(client, "GET", team, TEAM)[0] == 200
    assert call(client, "PATCH", team, TEAM)[0] == 403
    assert call(client, "DELETE", team, TEAM)[0] == 403

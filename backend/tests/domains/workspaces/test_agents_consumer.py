"""The workspaces agents consumer: the one function that writes `users` for MCP's `update_agent`.

It is invoked directly by the integrations function, so these tests hold that it
trusts nothing but a bearer it verifies itself, writes only an agent's row, and
never logs the credential.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Iterator

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from webbpulse.events import events_path
from webbpulse.identity.api_keys import mint as mint_key

from app.common import agent_updates
from app.common.api.schemas.agents import AgentUpdate
from app.common.composition.consumers import CONSUMERS
from app.common.db.dynamo.users import User
from app.domains.workspaces.agents_invoke import build_router
from tests.domains.helpers import ADMIN, MEMBER, OWNER, add_member, make_user, make_workspace

WORKSPACE = "01JB00000000000000000000WS"

AGENT = "01JB0000000000000000AGENTM"

ADMIN_SCOPES = ("members:read", "members:write", "admin")


@pytest.fixture
def workspace(repositories: Any) -> str:
    """A workspace with an owner, an admin, a member and one agent named `omnissiah`."""
    make_workspace(repositories, WORKSPACE, "acme", OWNER)
    add_member(repositories, WORKSPACE, ADMIN, "admin")
    add_member(repositories, WORKSPACE, MEMBER, "member")
    make_user(repositories, OWNER, "owner@example.com", "Olive Owner")
    make_user(repositories, ADMIN, "admin@example.com", "Adam Admin")
    make_user(repositories, MEMBER, "member@example.com", "Mel Member")
    repositories.users.create(
        User(id=AGENT, email="agent@agents.standupless.invalid", kind="app", display_name="omnissiah")
    )
    add_member(repositories, WORKSPACE, AGENT, "app")
    return WORKSPACE


@pytest.fixture
def consumer(repositories: Any) -> Iterator[TestClient]:
    """The consumer's route, served from its own narrowed grant over the test tables."""
    app = FastAPI()
    app.include_router(build_router(CONSUMERS["workspaces-agents-consumer"].narrow(repositories)))
    with TestClient(app) as client:
        yield client


def key_for(repositories: Any, user_id: str, scopes: tuple[str, ...] = ADMIN_SCOPES) -> str:
    """One API key bound to the workspace, returning its plaintext."""
    return mint_key(
        user_id=user_id,
        tenant_id=WORKSPACE,
        scopes=scopes,
        name="A tools key",
        store=repositories.api_keys,
        created_by=OWNER,
    ).plaintext


def invoke(consumer: TestClient, event: Any, headers: dict[str, str] | None = None) -> Any:
    """Post one invocation the way the Lambda adapter's pass-through does."""
    return consumer.post(events_path(), json=event, headers={"x-amzn-request-context": "null", **(headers or {})})


def test_an_admin_bearer_sets_an_agents_aliases(consumer: TestClient, repositories: Any, workspace: str) -> None:
    """A verified admin key with the tool's scopes changes the agent."""
    bearer = key_for(repositories, ADMIN)

    reply = invoke(consumer, {"bearer": bearer, "agent_id": AGENT, "update": {"aliases": ["omni"]}}).json()

    assert reply["status"] == 200
    assert reply["agent"]["aliases"] == ["omni"]
    assert repositories.users.get(AGENT).aliases == ["omni"]


def test_a_gateway_shaped_request_is_not_found(consumer: TestClient, repositories: Any, workspace: str) -> None:
    """A request carrying a gateway context, forged or real, never reaches the handler."""
    forged = json.dumps({"authorizer": {"lambda": {"sub": ADMIN, "tenant_id": WORKSPACE, "scope": "admin"}}})

    response = invoke(
        consumer,
        {"bearer": "", "agent_id": AGENT, "update": {"aliases": ["omni"]}},
        headers={"x-amzn-request-context": forged},
    )

    assert response.status_code == 404
    assert repositories.users.get(AGENT).aliases == []


@pytest.mark.parametrize(
    "event",
    [
        {"agent_id": AGENT, "update": {"aliases": ["omni"]}},
        {
            "agent_id": AGENT,
            "update": {"aliases": ["omni"]},
            "requestContext": {"authorizer": {"lambda": {"sub": ADMIN, "tenant_id": WORKSPACE, "scope": "admin"}}},
        },
        {"bearer": "", "agent_id": AGENT, "update": {"aliases": ["omni"]}},
        {"bearer": "wpk_not-a-real-key", "agent_id": AGENT, "update": {"aliases": ["omni"]}},
        {"bearer": "eyJhbGciOiJub25lIn0.eyJzdWIiOiJ4In0.", "agent_id": AGENT, "update": {"aliases": ["omni"]}},
    ],
)
def test_anything_but_a_verified_bearer_is_refused(
    consumer: TestClient, repositories: Any, workspace: str, event: dict[str, Any]
) -> None:
    """A missing, empty or unverifiable bearer, or an identity smuggled in the event, changes nothing."""
    reply = invoke(consumer, event).json()

    assert reply["status"] in (400, 401)
    assert reply["agent"] is None
    assert repositories.users.get(AGENT).aliases == []


def test_a_key_without_the_admin_scope_is_refused(consumer: TestClient, repositories: Any, workspace: str) -> None:
    """The consumer checks the tool's scopes again rather than trusting the caller did."""
    bearer = key_for(repositories, ADMIN, ("members:read", "members:write"))

    reply = invoke(consumer, {"bearer": bearer, "agent_id": AGENT, "update": {"aliases": ["omni"]}}).json()

    assert reply["status"] == 403
    assert repositories.users.get(AGENT).aliases == []


def test_a_members_key_is_refused(consumer: TestClient, repositories: Any, workspace: str) -> None:
    """A member cannot change an agent even with every scope on the key."""
    bearer = key_for(repositories, MEMBER)

    reply = invoke(consumer, {"bearer": bearer, "agent_id": AGENT, "update": {"aliases": ["omni"]}}).json()

    assert reply["status"] == 403
    assert repositories.users.get(AGENT).aliases == []


def test_a_persons_id_is_refused_and_their_row_is_unchanged(
    consumer: TestClient, repositories: Any, workspace: str
) -> None:
    """Only an agent's row can be written, whatever id the caller names."""
    bearer = key_for(repositories, ADMIN)

    reply = invoke(
        consumer, {"bearer": bearer, "agent_id": MEMBER, "update": {"name": "mallory", "aliases": ["mel"]}}
    ).json()

    assert reply["status"] == 404
    stored = repositories.users.get(MEMBER)
    assert stored.display_name == "Mel Member"
    assert stored.aliases == []


def test_the_users_write_itself_refuses_a_persons_row(repositories: Any, workspace: str) -> None:
    """The row's kind is a condition on the write, so no caller can land it on a person."""
    with pytest.raises(KeyError):
        repositories.users.update_agent_fields(MEMBER, display_name="mallory")
    with pytest.raises(KeyError):
        repositories.users.update_agent_fields("01JB0000000000000000NOBODY", display_name="mallory")
    with pytest.raises(ValueError):
        repositories.users.update_agent_fields(AGENT, email="mallory@example.com")

    assert repositories.users.get(MEMBER).display_name == "Mel Member"
    assert repositories.users.get(AGENT).email == "agent@agents.standupless.invalid"


def test_the_bearer_is_never_logged(
    consumer: TestClient, repositories: Any, workspace: str, caplog: pytest.LogCaptureFixture
) -> None:
    """Neither a success nor a refusal writes the credential or the payload to the log."""
    bearer = key_for(repositories, ADMIN)
    caplog.set_level(logging.DEBUG, logger="app")
    caplog.set_level(logging.DEBUG, logger="webbpulse")
    caplog.set_level(logging.INFO)

    invoke(consumer, {"bearer": bearer, "agent_id": AGENT, "update": {"aliases": ["omni"]}})
    invoke(consumer, {"bearer": bearer, "agent_id": MEMBER, "update": {"aliases": ["mel"]}})
    invoke(consumer, {"bearer": bearer + "x", "agent_id": AGENT, "update": {"aliases": ["omni"]}})
    invoke(consumer, {"bearer": bearer, "agent_id": AGENT, "unexpected": True})

    logged = "\n".join(f"{record.getMessage()} {json.dumps(record.__dict__, default=str)}" for record in caplog.records)
    assert bearer not in logged
    assert '"omni"' not in logged


def test_the_client_raises_the_consumers_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    """A refusal comes back to the MCP tool as the same status and detail the route answers."""
    detail = {"error_code": "NOT_FOUND", "message": "Resource not found"}
    monkeypatch.setattr(agent_updates, "invoke_consumer", lambda _payload: {"status": 404, "detail": detail})

    with pytest.raises(HTTPException) as refused:
        agent_updates.update_agent_through_members("wpk_key", AGENT, AgentUpdate(aliases=["omni"]))

    assert refused.value.status_code == 404
    assert refused.value.detail == detail


def test_the_client_refuses_without_a_bearer_and_never_invokes(monkeypatch: pytest.MonkeyPatch) -> None:
    """With no credential to forward there is nothing for the consumer to verify."""
    calls: list[Any] = []
    monkeypatch.setattr(agent_updates, "invoke_consumer", calls.append)

    with pytest.raises(HTTPException) as refused:
        agent_updates.update_agent_through_members("", AGENT, AgentUpdate(aliases=["omni"]))

    assert refused.value.status_code == 401
    assert calls == []


def test_an_unreadable_reply_is_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    """A consumer answer that is not a reply is a 503, never a success."""
    monkeypatch.setattr(agent_updates, "invoke_consumer", lambda _payload: {"unexpected": True})

    with pytest.raises(HTTPException) as refused:
        agent_updates.update_agent_through_members("wpk_key", AGENT, AgentUpdate(aliases=["omni"]))

    assert refused.value.status_code == 503


def test_the_consumer_is_named_after_this_functions_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    """The integrations function finds the consumer under its own resource prefix."""
    from app.common.core.config import settings

    monkeypatch.setattr(settings, "DYNAMODB_TABLE_PREFIX", "standupless-staging")

    assert agent_updates.consumer_function_name() == "standupless-staging-workspaces-agents-consumer"

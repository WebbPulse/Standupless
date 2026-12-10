"""The agent session MCP tools: open, list, read, plan and record activity through `app.common.agent_sessions`.

An agent calls with its own agent key and a person with a user key, so these hold
the MCP end of the route contract: the session's agent alone records agent
activity and edits the plan, prompts are a person's alone, the state follows the
activities, an ephemeral activity drops out once replaced, and a key without the
agent session scopes is refused before the tool runs.
"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from app.common.db.dynamo.agent_sessions import AgentSession
from app.common.db.dynamo.api_keys import AGENT_KEY_KIND
from app.common.db.dynamo.issues import Issue
from app.common.db.dynamo.users import APP_KIND, User
from app.domains.integrations.mcp.tools import TOOLS_BY_NAME
from app.domains.integrations.mcp.transport import INSUFFICIENT_SCOPE
from tests.domains.helpers import GUEST, MEMBER, OWNER, add_member
from tests.domains.integrations.conftest import WORKSPACE
from tests.domains.integrations.test_mcp import tool
from tests.domains.integrations.test_mcp_tools import answer, mint_for, refusal

AGENT = "01JB00000000000000000AGNT1"

SCOPES = ("agent_sessions:read", "agent_sessions:write")


def agent_key(repositories: Any, agent_id: str = AGENT, scopes: tuple[str, ...] = SCOPES) -> str:
    """Seed one agent of the workspace and mint an agent key acting as it.

    Args:
        repositories: The mocked bundle.
        agent_id: The agent's user id.
        scopes: The scopes the key carries.

    Returns:
        The key's plaintext.
    """
    from webbpulse.identity.api_keys import mint as mint_key

    if repositories.users.get(agent_id) is None:
        repositories.users.create(
            User(id=agent_id, email=f"{agent_id.lower()}@agents.invalid", display_name="bot", kind=APP_KIND)
        )
        add_member(repositories, WORKSPACE, agent_id, "app")
    return mint_key(
        user_id=agent_id,
        tenant_id=WORKSPACE,
        scopes=scopes,
        name="Agent key",
        store=repositories.api_keys,
        created_by=OWNER,
        kind=AGENT_KEY_KIND,
    ).plaintext


def test_the_tools_declare_the_routes_scopes() -> None:
    """Reads need `agent_sessions:read` and writes `agent_sessions:write`, as the routes do."""
    for name in ("list_agent_sessions", "get_agent_session"):
        assert TOOLS_BY_NAME[name].scopes == ("agent_sessions:read",)
        assert TOOLS_BY_NAME[name].read_only is True
    for name in ("create_agent_session", "append_agent_activity", "update_agent_session"):
        assert TOOLS_BY_NAME[name].scopes == ("agent_sessions:write",)
        assert TOOLS_BY_NAME[name].descriptor()["annotations"]["destructiveHint"] is False


def test_an_agent_works_a_session_end_to_end(client: TestClient, repositories: Any, issue: Issue) -> None:
    """The agent opens one session per issue, records activity, plans, and the state follows."""
    secret = agent_key(repositories)

    opened = answer(tool(client, secret, "create_agent_session", {"issue_id": "ABC-1"}))
    again = answer(tool(client, secret, "create_agent_session", {"issue_id": issue.issue_id}))
    thought = answer(
        tool(
            client,
            secret,
            "append_agent_activity",
            {"session_id": opened["id"], "type": "thought", "body": "Reading", "ephemeral": True},
        )
    )
    action = answer(
        tool(
            client,
            secret,
            "append_agent_activity",
            {"session_id": opened["id"], "type": "action", "action": "Searching", "parameter": "auth", "result": "3"},
        )
    )
    planned = answer(
        tool(
            client,
            secret,
            "update_agent_session",
            {
                "session_id": opened["id"],
                "plan": [{"content": "Fix it", "status": "in_progress"}],
                "external_urls": [{"label": "Run log", "url": "https://example.com/run"}],
            },
        )
    )
    read = answer(tool(client, secret, "get_agent_session", {"session_id": opened["id"]}))
    done = answer(
        tool(client, secret, "append_agent_activity", {"session_id": opened["id"], "type": "response", "body": "Done"})
    )
    complete = answer(tool(client, secret, "list_agent_sessions", {"state": "complete"}))
    on_issue = answer(tool(client, secret, "list_agent_sessions", {"issue_id": "ABC-1"}))

    assert opened["created"] is True
    assert opened["agent_id"] == AGENT
    assert opened["state"] == "pending"
    assert again["created"] is False
    assert again["id"] == opened["id"]
    assert thought["state"] == "active"
    assert thought["previous_state"] == "pending"
    assert action["activity"]["content"]["action"] == "Searching"
    assert planned["plan"] == [{"content": "Fix it", "status": "in_progress"}]
    assert planned["external_urls"] == [{"label": "Run log", "url": "https://example.com/run"}]
    assert [row["content"]["type"] for row in read["activities"]] == ["action"]
    assert read["session"]["state"] == "active"
    assert done["state"] == "complete"
    assert [row["id"] for row in complete["sessions"]] == [opened["id"]]
    assert [row["id"] for row in on_issue["sessions"]] == [opened["id"]]


def test_prompts_are_a_persons_and_agent_activity_the_agents(
    client: TestClient, repositories: Any, issue: Issue
) -> None:
    """A person opens a session for an agent and prompts; neither side may record the other's types."""
    agent = agent_key(repositories)
    person = mint_for(repositories, MEMBER, SCOPES)

    opened = answer(tool(client, person, "create_agent_session", {"issue_id": issue.issue_id, "agent_id": AGENT}))
    answer(tool(client, agent, "append_agent_activity", {"session_id": opened["id"], "type": "response", "body": "Hi"}))
    prompted = answer(
        tool(client, person, "append_agent_activity", {"session_id": opened["id"], "type": "prompt", "body": "Again"})
    )
    person_thinks = refusal(
        tool(client, person, "append_agent_activity", {"session_id": opened["id"], "type": "thought", "body": "No"})
    )
    agent_prompts = refusal(
        tool(client, agent, "append_agent_activity", {"session_id": opened["id"], "type": "prompt", "body": "No"})
    )
    person_plans = refusal(tool(client, person, "update_agent_session", {"session_id": opened["id"], "plan": []}))

    assert opened["agent_id"] == AGENT
    assert opened["creator_id"] == MEMBER
    assert prompted["previous_state"] == "complete"
    assert prompted["state"] == "pending"
    assert prompted["activity"]["actor_kind"] == "user"
    assert "may not write" in person_thinks
    assert "may not write" in agent_prompts
    assert "may not write" in person_plans


def test_a_person_must_name_the_agent(client: TestClient, repositories: Any, issue: Issue) -> None:
    """Without agent_id a person's create is refused with the route's message."""
    person = mint_for(repositories, MEMBER, SCOPES)

    assert "agent_id is required" in refusal(tool(client, person, "create_agent_session", {"issue_id": issue.issue_id}))


def test_activity_fields_and_signals_are_checked(client: TestClient, repositories: Any, issue: Issue) -> None:
    """An action without a parameter, a signal the type cannot carry, and an ephemeral response are refused."""
    secret = agent_key(repositories)
    session = answer(tool(client, secret, "create_agent_session", {"issue_id": issue.issue_id}))["id"]

    no_parameter = refusal(
        tool(client, secret, "append_agent_activity", {"session_id": session, "type": "action", "action": "Run"})
    )
    bad_signal = refusal(
        tool(
            client,
            secret,
            "append_agent_activity",
            {"session_id": session, "type": "thought", "body": "x", "signal": "stop"},
        )
    )
    bad_ephemeral = refusal(
        tool(
            client,
            secret,
            "append_agent_activity",
            {"session_id": session, "type": "response", "body": "x", "ephemeral": True},
        )
    )

    assert "parameter" in no_parameter
    assert "stop signal" in bad_signal
    assert "cannot be ephemeral" in bad_ephemeral


def test_an_agent_key_without_the_scope_is_refused(client: TestClient, repositories: Any, issue: Issue) -> None:
    """A read-only agent key may list but not record, and the refusal names the missing scope."""
    secret = agent_key(repositories, scopes=("agent_sessions:read",))

    listed = answer(tool(client, secret, "list_agent_sessions", {}))
    body = tool(client, secret, "create_agent_session", {"issue_id": issue.issue_id}).json()

    assert listed == {"sessions": [], "next_cursor": None}
    assert body["error"]["code"] == INSUFFICIENT_SCOPE
    assert body["error"]["data"]["missing"] == ["agent_sessions:write"]


def test_a_session_on_a_hidden_issue_is_not_found(client: TestClient, repositories: Any, hidden_issue: Issue) -> None:
    """A session hangs off its issue, so one on an issue the caller cannot read is reported as not found."""
    session = repositories.agent_sessions.create_session(
        AgentSession(workspace_id=WORKSPACE, issue_id=hidden_issue.issue_id, agent_id=AGENT, creator_id=OWNER)
    )
    guest = mint_for(repositories, GUEST, SCOPES)

    assert "Not found" in refusal(tool(client, guest, "get_agent_session", {"session_id": session.session_id}))
    assert answer(tool(client, guest, "list_agent_sessions", {}))["sessions"] == []

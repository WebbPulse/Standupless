"""The agent session routes: open, list, read, plan, and record activity, each held to its caller.

An agent calls with its own agent key; a person calls signed in. The session's
agent alone records agent activity and edits the plan, a person who can read the
issue alone prompts, any other agent is refused, a key without the scope is
refused, and a session on an issue the caller cannot read is a 404.
"""

from __future__ import annotations

from typing import Any, Optional

import pytest
from fastapi.testclient import TestClient

from app.common.db.dynamo.api_keys import AGENT_KEY_KIND
from app.common.db.dynamo.issues import Issue
from app.common.db.dynamo.users import APP_KIND, User
from tests.domains.discussion.conftest import seed_issue
from tests.domains.helpers import GUEST, MEMBER, OWNER, add_member, sign_in, sign_out

AGENT = "01JB00000000000000000AGNT1"

OTHER_AGENT = "01JB00000000000000000AGNT2"

AGENT_SCOPES = ("agent_sessions:read", "agent_sessions:write")


def make_agent(repositories: Any, workspace: str, agent_id: str) -> str:
    """Seed one agent of the workspace.

    Args:
        repositories: The mocked bundle.
        workspace: The workspace.
        agent_id: The agent's user id.

    Returns:
        The agent's user id.
    """
    repositories.users.create(
        User(id=agent_id, email=f"{agent_id.lower()}@agents.invalid", display_name="bot", kind=APP_KIND)
    )
    add_member(repositories, workspace, agent_id, "app")
    return agent_id


@pytest.fixture
def agents(repositories: Any, workspace: str) -> tuple[str, str]:
    """Two agents of the workspace.

    Args:
        repositories: The mocked bundle.
        workspace: The seeded workspace.

    Returns:
        The two agents' user ids.
    """
    return make_agent(repositories, workspace, AGENT), make_agent(repositories, workspace, OTHER_AGENT)


def as_agent(
    client: TestClient, repositories: Any, workspace: str, agent_id: str = AGENT, scopes: tuple[str, ...] = AGENT_SCOPES
) -> None:
    """Make later requests arrive as an agent key of this agent.

    Args:
        client: The test client.
        repositories: The mocked bundle.
        workspace: The workspace.
        agent_id: The agent the key acts as.
        scopes: The scopes it carries.
    """
    from webbpulse.identity.api_keys import mint as mint_key

    secret = mint_key(
        user_id=agent_id,
        tenant_id=workspace,
        scopes=scopes,
        name="Agent key",
        store=repositories.api_keys,
        created_by=OWNER,
        kind=AGENT_KEY_KIND,
    ).plaintext
    sign_out(client)
    client.headers["authorization"] = f"Bearer {secret}"


def as_person(client: TestClient, user_id: str) -> None:
    """Make later requests arrive as a signed in person.

    Args:
        client: The test client.
        user_id: The person.
    """
    client.headers.pop("authorization", None)
    sign_in(client, user_id)


def base(workspace: str) -> str:
    """The workspace route prefix.

    Args:
        workspace: The workspace.

    Returns:
        The prefix.
    """
    return f"/api/workspaces/{workspace}"


def open_as_agent(client: TestClient, repositories: Any, workspace: str, issue_id: str) -> dict[str, Any]:
    """Open a session as the first agent and return it.

    Args:
        client: The test client.
        repositories: The mocked bundle.
        workspace: The workspace.
        issue_id: The issue.

    Returns:
        The session.
    """
    as_agent(client, repositories, workspace)
    response = client.post(f"{base(workspace)}/issues/{issue_id}/agent-sessions", json={})
    assert response.status_code == 201, response.text
    created: dict[str, Any] = response.json()
    return created


def post_activity(
    client: TestClient,
    workspace: str,
    session_id: str,
    content: dict[str, Any],
    *,
    signal: Optional[str] = None,
    ephemeral: Optional[bool] = None,
) -> Any:
    """Record one activity as whoever the client is.

    Args:
        client: The test client.
        workspace: The workspace.
        session_id: The session.
        content: The activity content.
        signal: The signal, when sent.
        ephemeral: The flag, when sent.

    Returns:
        The response.
    """
    body: dict[str, Any] = {"content": content}
    if signal is not None:
        body["signal"] = signal
    if ephemeral is not None:
        body["ephemeral"] = ephemeral
    return client.post(f"{base(workspace)}/agent-sessions/{session_id}/activities", json=body)


THOUGHT = {"type": "thought", "body": "Reading the issue"}


def test_an_agent_opens_a_session_and_gets_it_back(
    client: TestClient, repositories: Any, workspace: str, agents: Any, issue: Issue
) -> None:
    """An agent key opens a session for itself; asking again answers the open one with a 200."""
    created = open_as_agent(client, repositories, workspace, issue.issue_id)

    again = client.post(f"{base(workspace)}/issues/{issue.issue_id}/agent-sessions", json={"agent_id": AGENT})

    assert created["agent_id"] == AGENT
    assert created["creator_id"] == AGENT
    assert created["state"] == "pending"
    assert created["plan"] == []
    assert created["external_urls"] == []
    assert created["source_comment_id"] is None
    assert again.status_code == 200, again.text
    assert again.json()["id"] == created["id"]


def test_a_person_opens_a_session_for_an_agent(
    client: TestClient, repositories: Any, workspace: str, agents: Any, issue: Issue
) -> None:
    """A member names the agent and is recorded as the creator."""
    as_person(client, MEMBER)

    response = client.post(f"{base(workspace)}/issues/{issue.issue_id}/agent-sessions", json={"agent_id": AGENT})

    assert response.status_code == 201, response.text
    assert response.json()["agent_id"] == AGENT
    assert response.json()["creator_id"] == MEMBER


@pytest.mark.parametrize("agent_id", [None, MEMBER, "01JB0000000000000000NOAGNT"])
def test_a_person_must_name_an_agent(
    client: TestClient, repositories: Any, workspace: str, agents: Any, issue: Issue, agent_id: Optional[str]
) -> None:
    """No agent, a person's id, or an unknown id is a 422."""
    as_person(client, MEMBER)

    response = client.post(f"{base(workspace)}/issues/{issue.issue_id}/agent-sessions", json={"agent_id": agent_id})

    assert response.status_code == 422, response.text


def test_a_suspended_agent_gets_no_session(
    client: TestClient, repositories: Any, workspace: str, agents: Any, issue: Issue
) -> None:
    """A person cannot open a session for a suspended agent."""
    repositories.memberships.set_suspended(workspace, AGENT, suspended_by=OWNER)
    as_person(client, MEMBER)

    response = client.post(f"{base(workspace)}/issues/{issue.issue_id}/agent-sessions", json={"agent_id": AGENT})

    assert response.status_code == 422, response.text


def test_an_agent_cannot_open_a_session_for_another(
    client: TestClient, repositories: Any, workspace: str, agents: Any, issue: Issue
) -> None:
    """An agent naming a different agent is refused."""
    as_agent(client, repositories, workspace)

    response = client.post(f"{base(workspace)}/issues/{issue.issue_id}/agent-sessions", json={"agent_id": OTHER_AGENT})

    assert response.status_code == 403, response.text


def test_a_source_comment_must_be_on_the_issue(
    client: TestClient, repositories: Any, workspace: str, agents: Any, issue: Issue
) -> None:
    """A comment on the issue is recorded as the source; an unknown one is a 422."""
    as_person(client, MEMBER)
    comment = client.post(f"{base(workspace)}/issues/{issue.issue_id}/comments", json={"body": "Someone take this"})
    assert comment.status_code == 201, comment.text
    url = f"{base(workspace)}/issues/{issue.issue_id}/agent-sessions"

    good = client.post(url, json={"agent_id": AGENT, "source_comment_id": comment.json()["comment_id"]})
    bad = client.post(url, json={"agent_id": OTHER_AGENT, "source_comment_id": "01JB000000000000000NOCMNT"})

    assert good.status_code == 201, good.text
    assert good.json()["source_comment_id"] == comment.json()["comment_id"]
    assert bad.status_code == 422, bad.text


def test_an_invisible_issue_is_a_404(
    client: TestClient, repositories: Any, workspace: str, agents: Any, issue: Issue, hidden_issue: Issue
) -> None:
    """A guest outside the team sees no sessions on its issue and none of them by id."""
    session = open_as_agent(client, repositories, workspace, hidden_issue.issue_id)
    as_person(client, GUEST)

    listed = client.get(f"{base(workspace)}/issues/{hidden_issue.issue_id}/agent-sessions")
    created = client.post(f"{base(workspace)}/issues/{hidden_issue.issue_id}/agent-sessions", json={"agent_id": AGENT})
    read = client.get(f"{base(workspace)}/agent-sessions/{session['id']}")
    activities = client.get(f"{base(workspace)}/agent-sessions/{session['id']}/activities")
    prompted = post_activity(client, workspace, session["id"], {"type": "prompt", "body": "Hi"})
    workspace_list = client.get(f"{base(workspace)}/agent-sessions")

    assert listed.status_code == 404
    assert created.status_code == 404
    assert read.status_code == 404
    assert activities.status_code == 404
    assert prompted.status_code == 404
    assert workspace_list.status_code == 200
    assert workspace_list.json()["items"] == []


def test_a_private_ask_hides_its_sessions(
    client: TestClient, repositories: Any, workspace: str, agents: Any, issue: Issue
) -> None:
    """A session on a private ask is a 404 to a member outside it."""
    from tests.domains.helpers import make_private

    session = open_as_agent(client, repositories, workspace, issue.issue_id)
    make_private(repositories, workspace, issue.issue_id)
    as_person(client, MEMBER)

    response = client.get(f"{base(workspace)}/agent-sessions/{session['id']}")

    assert response.status_code == 404


def test_an_issue_lists_its_sessions_oldest_first(
    client: TestClient, repositories: Any, workspace: str, agents: Any, issue: Issue
) -> None:
    """Every session on the issue, in the order opened."""
    first = open_as_agent(client, repositories, workspace, issue.issue_id)
    as_agent(client, repositories, workspace, OTHER_AGENT)
    second = client.post(f"{base(workspace)}/issues/{issue.issue_id}/agent-sessions", json={}).json()
    as_person(client, MEMBER)

    response = client.get(f"{base(workspace)}/issues/{issue.issue_id}/agent-sessions")

    assert response.status_code == 200, response.text
    assert [row["id"] for row in response.json()["items"]] == [first["id"], second["id"]]


def test_the_workspace_list_filters_and_pages_newest_updated_first(
    client: TestClient, repositories: Any, workspace: str, agents: Any, issue: Issue
) -> None:
    """Sessions page most recently updated first, and filter by agent, state and issue."""
    other_issue = seed_issue(repositories, workspace, issue.team_id, "01JB0000000000000000000IS3", 3)
    first = open_as_agent(client, repositories, workspace, issue.issue_id)
    second = client.post(f"{base(workspace)}/issues/{other_issue.issue_id}/agent-sessions", json={}).json()
    as_agent(client, repositories, workspace, OTHER_AGENT)
    third = client.post(f"{base(workspace)}/issues/{issue.issue_id}/agent-sessions", json={}).json()
    as_agent(client, repositories, workspace)
    assert post_activity(client, workspace, first["id"], THOUGHT).status_code == 201
    as_person(client, MEMBER)
    url = f"{base(workspace)}/agent-sessions"

    page_one = client.get(url, params={"limit": 2}).json()
    page_two = client.get(url, params={"limit": 2, "cursor": page_one["next_cursor"]}).json()
    by_agent = client.get(url, params={"agent_id": OTHER_AGENT}).json()
    by_state = client.get(url, params={"state": "active"}).json()
    by_issue = client.get(url, params={"issue_id": other_issue.issue_id}).json()

    assert [row["id"] for row in page_one["items"]] == [first["id"], third["id"]]
    assert [row["id"] for row in page_two["items"]] == [second["id"]]
    assert page_two["next_cursor"] is None
    assert [row["id"] for row in by_agent["items"]] == [third["id"]]
    assert [row["id"] for row in by_state["items"]] == [first["id"]]
    assert [row["id"] for row in by_issue["items"]] == [second["id"]]


def test_an_agent_lists_only_its_own_sessions(
    client: TestClient, repositories: Any, workspace: str, agents: Any, issue: Issue
) -> None:
    """An agent key sees its own sessions, and asking for another agent's answers none."""
    mine = open_as_agent(client, repositories, workspace, issue.issue_id)
    as_agent(client, repositories, workspace, OTHER_AGENT)
    client.post(f"{base(workspace)}/issues/{issue.issue_id}/agent-sessions", json={})
    as_agent(client, repositories, workspace)

    own = client.get(f"{base(workspace)}/agent-sessions").json()
    other = client.get(f"{base(workspace)}/agent-sessions", params={"agent_id": OTHER_AGENT}).json()

    assert [row["id"] for row in own["items"]] == [mine["id"]]
    assert other["items"] == []


def test_the_agent_sets_its_plan_and_links(
    client: TestClient, repositories: Any, workspace: str, agents: Any, issue: Issue
) -> None:
    """The session's agent replaces the plan and links; a field left out is kept."""
    session = open_as_agent(client, repositories, workspace, issue.issue_id)
    url = f"{base(workspace)}/agent-sessions/{session['id']}"
    plan = [{"content": "Reproduce", "status": "completed"}, {"content": "Fix", "status": "in_progress"}]
    links = [{"label": "Run", "url": "https://example.com/run/1"}]

    first = client.patch(url, json={"plan": plan})
    second = client.patch(url, json={"external_urls": links})
    read = client.get(url)

    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert read.json()["plan"] == plan
    assert read.json()["external_urls"] == links


@pytest.mark.parametrize("caller", ["person", "other_agent"])
def test_only_the_sessions_agent_edits_it(
    client: TestClient, repositories: Any, workspace: str, agents: Any, issue: Issue, caller: str
) -> None:
    """A person or another agent is refused the plan."""
    session = open_as_agent(client, repositories, workspace, issue.issue_id)
    if caller == "person":
        as_person(client, OWNER)
    else:
        as_agent(client, repositories, workspace, OTHER_AGENT)

    response = client.patch(f"{base(workspace)}/agent-sessions/{session['id']}", json={"plan": []})

    assert response.status_code == 403, response.text


def test_the_agent_records_activity_and_people_prompt(
    client: TestClient, repositories: Any, workspace: str, agents: Any, issue: Issue
) -> None:
    """The agent's thought makes it active; a member's prompt sends it back to pending."""
    session = open_as_agent(client, repositories, workspace, issue.issue_id)

    thought = post_activity(client, workspace, session["id"], THOUGHT)
    after_thought = client.get(f"{base(workspace)}/agent-sessions/{session['id']}").json()
    as_person(client, MEMBER)
    prompt = post_activity(client, workspace, session["id"], {"type": "prompt", "body": "Try again"})
    after_prompt = client.get(f"{base(workspace)}/agent-sessions/{session['id']}").json()

    assert thought.status_code == 201, thought.text
    assert thought.json()["actor_kind"] == "app"
    assert thought.json()["author_id"] == AGENT
    assert thought.json()["session_id"] == session["id"]
    assert thought.json()["issue_id"] == issue.issue_id
    assert after_thought["state"] == "active"
    assert after_thought["started_at"] is not None
    assert prompt.status_code == 201, prompt.text
    assert prompt.json()["actor_kind"] == "user"
    assert prompt.json()["author_id"] == MEMBER
    assert after_prompt["state"] == "pending"


@pytest.mark.parametrize("content_type", ["thought", "elicitation", "response", "error"])
def test_a_person_cannot_write_agent_activity(
    client: TestClient, repositories: Any, workspace: str, agents: Any, issue: Issue, content_type: str
) -> None:
    """A person may only prompt."""
    session = open_as_agent(client, repositories, workspace, issue.issue_id)
    as_person(client, OWNER)

    response = post_activity(client, workspace, session["id"], {"type": content_type, "body": "x"})

    assert response.status_code == 403, response.text


def test_an_agent_cannot_prompt(
    client: TestClient, repositories: Any, workspace: str, agents: Any, issue: Issue
) -> None:
    """Even the session's own agent cannot write a prompt."""
    session = open_as_agent(client, repositories, workspace, issue.issue_id)

    response = post_activity(client, workspace, session["id"], {"type": "prompt", "body": "x"})

    assert response.status_code == 403, response.text


def test_another_agent_cannot_write_into_a_session(
    client: TestClient, repositories: Any, workspace: str, agents: Any, issue: Issue
) -> None:
    """An agent other than the session's is refused, though it can read the session."""
    session = open_as_agent(client, repositories, workspace, issue.issue_id)
    as_agent(client, repositories, workspace, OTHER_AGENT)

    read = client.get(f"{base(workspace)}/agent-sessions/{session['id']}")
    response = post_activity(client, workspace, session["id"], THOUGHT)

    assert read.status_code == 200
    assert response.status_code == 403, response.text


@pytest.mark.parametrize(
    ("scopes", "method", "path_tail"),
    [
        (("agent_sessions:read",), "post", "activities"),
        (("agent_sessions:read",), "patch", ""),
        (("agent_sessions:write",), "get", ""),
        (("agent_sessions:write",), "get", "activities"),
        (("issues:read", "issues:write", "comments:write"), "get", ""),
    ],
)
def test_a_key_without_the_scope_is_refused(
    client: TestClient,
    repositories: Any,
    workspace: str,
    agents: Any,
    issue: Issue,
    scopes: tuple[str, ...],
    method: str,
    path_tail: str,
) -> None:
    """Each route needs its agent_sessions scope."""
    session = open_as_agent(client, repositories, workspace, issue.issue_id)
    as_agent(client, repositories, workspace, scopes=scopes)
    url = f"{base(workspace)}/agent-sessions/{session['id']}" + (f"/{path_tail}" if path_tail else "")

    if method == "post":
        response = client.post(url, json={"content": THOUGHT})
    elif method == "patch":
        response = client.patch(url, json={"plan": []})
    else:
        response = client.get(url)

    assert response.status_code == 403, response.text


def test_a_key_without_the_write_scope_cannot_open(
    client: TestClient, repositories: Any, workspace: str, agents: Any, issue: Issue
) -> None:
    """Opening a session needs agent_sessions:write."""
    as_agent(client, repositories, workspace, scopes=("agent_sessions:read",))

    response = client.post(f"{base(workspace)}/issues/{issue.issue_id}/agent-sessions", json={})

    assert response.status_code == 403, response.text


@pytest.mark.parametrize(
    "body",
    [
        {"content": {"type": "thought"}},
        {"content": {"type": "thought", "body": "  "}},
        {"content": {"type": "elicitation"}},
        {"content": {"type": "response"}},
        {"content": {"type": "error"}},
        {"content": {"type": "action", "parameter": "x"}},
        {"content": {"type": "action", "action": "Searching"}},
        {"content": {"type": "action", "action": "Searching", "parameter": "x", "body": "no"}},
        {"content": {"type": "thought", "body": "x", "action": "no"}},
        {"content": {"type": "nonsense", "body": "x"}},
        {"content": THOUGHT, "signal": "stop"},
        {"content": THOUGHT, "signal": "auth"},
        {"content": {"type": "response", "body": "x"}, "signal": "continue"},
        {"content": {"type": "elicitation", "body": "x"}, "signal": "stop"},
        {"content": {"type": "elicitation", "body": "x"}, "ephemeral": True},
        {"content": {"type": "response", "body": "x"}, "ephemeral": True},
        {"content": THOUGHT, "signal": "bogus"},
    ],
)
def test_agent_activity_validation(
    client: TestClient, repositories: Any, workspace: str, agents: Any, issue: Issue, body: dict[str, Any]
) -> None:
    """Each type needs its fields, and a signal or the ephemeral flag must fit the type."""
    session = open_as_agent(client, repositories, workspace, issue.issue_id)

    response = client.post(f"{base(workspace)}/agent-sessions/{session['id']}/activities", json=body)

    assert response.status_code == 422, response.text


@pytest.mark.parametrize(
    "body",
    [
        {"content": {"type": "prompt"}},
        {"content": {"type": "prompt", "body": "x"}, "signal": "auth"},
        {"content": {"type": "prompt", "body": "x"}, "signal": "select"},
        {"content": {"type": "prompt", "body": "x"}, "ephemeral": True},
    ],
)
def test_prompt_validation(
    client: TestClient, repositories: Any, workspace: str, agents: Any, issue: Issue, body: dict[str, Any]
) -> None:
    """A prompt needs a body and carries only stop or continue, never ephemeral."""
    session = open_as_agent(client, repositories, workspace, issue.issue_id)
    as_person(client, MEMBER)

    response = client.post(f"{base(workspace)}/agent-sessions/{session['id']}/activities", json=body)

    assert response.status_code == 422, response.text


def test_valid_signals_and_ephemeral_are_accepted(
    client: TestClient, repositories: Any, workspace: str, agents: Any, issue: Issue
) -> None:
    """An elicitation carries auth, an action may be ephemeral, and a prompt carries stop."""
    session = open_as_agent(client, repositories, workspace, issue.issue_id)
    action = {"type": "action", "action": "Searching", "parameter": "x", "result": "3 hits"}

    elicitation = post_activity(
        client, workspace, session["id"], {"type": "elicitation", "body": "Sign in"}, signal="auth"
    )
    ephemeral = post_activity(client, workspace, session["id"], action, ephemeral=True)
    as_person(client, MEMBER)
    stop = post_activity(client, workspace, session["id"], {"type": "prompt", "body": "Stop"}, signal="stop")
    read = client.get(f"{base(workspace)}/agent-sessions/{session['id']}").json()

    assert elicitation.status_code == 201, elicitation.text
    assert elicitation.json()["signal"] == "auth"
    assert ephemeral.status_code == 201, ephemeral.text
    assert ephemeral.json()["ephemeral"] is True
    assert ephemeral.json()["content"]["result"] == "3 hits"
    assert stop.status_code == 201, stop.text
    assert read["state"] == "complete"
    assert read["ended_at"] is not None


def test_activities_page_oldest_first_without_superseded_ephemerals(
    client: TestClient, repositories: Any, workspace: str, agents: Any, issue: Issue
) -> None:
    """Activities page in order, and an ephemeral one followed by another is left out."""
    session = open_as_agent(client, repositories, workspace, issue.issue_id)
    post_activity(client, workspace, session["id"], {"type": "thought", "body": "one"})
    post_activity(client, workspace, session["id"], {"type": "thought", "body": "two"}, ephemeral=True)
    post_activity(client, workspace, session["id"], {"type": "thought", "body": "three"})
    post_activity(client, workspace, session["id"], {"type": "response", "body": "four"})
    url = f"{base(workspace)}/agent-sessions/{session['id']}/activities"

    whole = client.get(url).json()
    first = client.get(url, params={"limit": 2}).json()
    rest = client.get(url, params={"limit": 2, "cursor": first["next_cursor"]}).json()

    assert [row["content"]["body"] for row in whole["items"]] == ["one", "three", "four"]
    assert [row["content"]["body"] for row in first["items"] + rest["items"]] == ["one", "three", "four"]
    assert first["next_cursor"] is not None


def test_activities_page_newest_first_on_request(
    client: TestClient, repositories: Any, workspace: str, agents: Any, issue: Issue
) -> None:
    """Newest-first pages read back from the latest activity, and their cursor does not carry into oldest-first."""
    session = open_as_agent(client, repositories, workspace, issue.issue_id)
    for body in ("one", "two", "three"):
        post_activity(client, workspace, session["id"], {"type": "thought", "body": body})
    url = f"{base(workspace)}/agent-sessions/{session['id']}/activities"

    first = client.get(url, params={"limit": 2, "order": "newest"}).json()
    rest = client.get(url, params={"limit": 2, "order": "newest", "cursor": first["next_cursor"]}).json()
    crossed = client.get(url, params={"limit": 2, "cursor": first["next_cursor"]}).json()

    assert [row["content"]["body"] for row in first["items"]] == ["three", "two"]
    assert [row["content"]["body"] for row in rest["items"]] == ["one"]
    assert [row["content"]["body"] for row in crossed["items"]] == ["one", "two"]


def test_an_unknown_session_is_a_404(client: TestClient, workspace: str) -> None:
    """A session id that names nothing is a 404."""
    as_person(client, MEMBER)

    response = client.get(f"{base(workspace)}/agent-sessions/01JB0000000000000000NOSESS")

    assert response.status_code == 404

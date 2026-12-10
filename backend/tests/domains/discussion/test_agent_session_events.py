"""Which session changes send the agent an `AgentSessionEvent`, and what the event says.

A session someone else opens for an agent is `created`, a person's prompt is
`prompted`, and nothing the agent records about its own work sends anything.
Queueing is captured here; the delivery itself is covered in the integrations
domain's agent webhook tests.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.common import agent_session_events
from app.common.agent_session_events import AGENT_SESSION_EVENT_JOB
from app.common.core.config import settings
from app.common.db.dynamo.issues import Issue
from tests.domains.discussion.test_agent_session_triggers import agents, comment, sessions
from tests.domains.discussion.test_agent_sessions import AGENT, as_agent, as_person, base, post_activity
from tests.domains.helpers import MEMBER

QUEUE_URL = "https://sqs.us-west-2.amazonaws.com/000000000000/webhook-dispatch"

__all__ = ["agents"]


@pytest.fixture
def queued(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Point the dispatch queue setting somewhere and capture every job sent to it.

    Args:
        monkeypatch: The patcher.

    Returns:
        The captured job payloads.
    """
    captured: list[dict[str, Any]] = []

    def record(queue_url: str, envelope: Any, **kwargs: Any) -> str:
        """Keep one queued payload."""
        assert queue_url == QUEUE_URL
        captured.append(dict(envelope.payload))
        return "message-id"

    monkeypatch.setattr(settings, "WEBHOOK_DISPATCH_QUEUE_URL", QUEUE_URL)
    monkeypatch.setattr(agent_session_events, "enqueue", record)
    return captured


def open_for_agent(client: TestClient, workspace: str, issue_id: str) -> dict[str, Any]:
    """Open a session for the first agent as whoever the client is.

    Args:
        client: The test client.
        workspace: The workspace.
        issue_id: The issue.

    Returns:
        The session.
    """
    response = client.post(f"{base(workspace)}/issues/{issue_id}/agent-sessions", json={"agent_id": AGENT})
    assert response.status_code == 201, response.text
    created: dict[str, Any] = response.json()
    return created


def test_a_person_opening_a_session_sends_created(
    client: TestClient, workspace: str, agents: Any, issue: Issue, queued: list[dict[str, Any]]
) -> None:
    """The event names the session, the issue, the person, and gives the agent a prompt context."""
    as_person(client, MEMBER)

    session = open_for_agent(client, workspace, issue.issue_id)

    [job] = queued
    sent = job["event"]
    assert job["kind"] == AGENT_SESSION_EVENT_JOB
    assert job["workspace_id"] == workspace
    assert job["agent_id"] == AGENT
    assert job["seed"] == f"{session['id']}#created"
    assert sent["type"] == "AgentSessionEvent"
    assert sent["action"] == "created"
    assert sent["workspaceId"] == workspace
    assert sent["appUserId"] == AGENT
    assert sent["agentSession"]["id"] == session["id"]
    assert sent["agentSession"]["issueId"] == issue.issue_id
    assert sent["agentSession"]["agentId"] == AGENT
    assert sent["agentSession"]["creatorId"] == MEMBER
    assert sent["agentSession"]["state"] == "pending"
    assert sent["agentSession"]["comment"] is None
    assert sent["agentSession"]["issue"]["identifier"] == "ABC-1"
    assert sent["agentSession"]["issue"]["title"] == "An issue"
    assert sent["agentSession"]["issue"]["url"].endswith("/issues/ABC-1")
    assert sent["actor"]["id"] == MEMBER
    assert sent["actor"]["kind"] == "user"
    assert sent["promptContext"].startswith("ABC-1: An issue")
    assert "agentActivity" not in sent


def test_an_agent_opening_its_own_session_sends_nothing(
    client: TestClient, repositories: Any, workspace: str, agents: Any, issue: Issue, queued: list[dict[str, Any]]
) -> None:
    """An agent never hears about a session it opened itself."""
    as_agent(client, repositories, workspace)

    response = client.post(f"{base(workspace)}/issues/{issue.issue_id}/agent-sessions", json={})

    assert response.status_code == 201
    assert queued == []


def test_asking_again_for_an_open_session_sends_nothing(
    client: TestClient, workspace: str, agents: Any, issue: Issue, queued: list[dict[str, Any]]
) -> None:
    """Only the call that created the session sends `created`."""
    as_person(client, MEMBER)
    open_for_agent(client, workspace, issue.issue_id)

    again = client.post(f"{base(workspace)}/issues/{issue.issue_id}/agent-sessions", json={"agent_id": AGENT})

    assert again.status_code == 200
    assert len(queued) == 1


def test_a_mention_sends_created_with_the_mentioning_comment(
    client: TestClient, workspace: str, agents: Any, issue: Issue, queued: list[dict[str, Any]]
) -> None:
    """A mention in a reply sends the reply as the comment, while the session anchors to the thread root."""
    as_person(client, MEMBER)
    root = comment(client, workspace, issue.issue_id, "Something looks off here")

    reply = comment(client, workspace, issue.issue_id, "@builder can you dig in?", parent=root)

    [job] = queued
    sent = job["event"]
    assert sent["action"] == "created"
    assert sent["agentSession"]["sourceCommentId"] == root
    assert sent["agentSession"]["comment"]["id"] == reply
    assert sent["agentSession"]["comment"]["body"] == "@builder can you dig in?"
    assert sent["agentSession"]["comment"]["authorId"] == MEMBER
    assert sent["promptContext"].endswith("@builder can you dig in?")


def test_a_person_prompting_sends_prompted(
    client: TestClient, repositories: Any, workspace: str, agents: Any, issue: Issue, queued: list[dict[str, Any]]
) -> None:
    """A prompt through the activity route sends `prompted` with the prompt's content."""
    as_person(client, MEMBER)
    session = open_for_agent(client, workspace, issue.issue_id)

    response = post_activity(client, workspace, session["id"], {"type": "prompt", "body": "Try the other approach"})

    assert response.status_code == 201, response.text
    [_, job] = queued
    sent = job["event"]
    activity = sent["agentActivity"]
    assert job["seed"] == f"{session['id']}#{activity['id']}"
    assert sent["action"] == "prompted"
    assert activity["content"] == {"type": "prompt", "body": "Try the other approach"}
    assert activity["signal"] is None
    assert sent["actor"]["id"] == MEMBER
    assert "promptContext" not in sent


def test_a_reply_in_the_thread_sends_prompted(
    client: TestClient, workspace: str, agents: Any, issue: Issue, queued: list[dict[str, Any]]
) -> None:
    """Replying in a session's thread is a prompt, and `/stop` carries the stop signal."""
    as_person(client, MEMBER)
    root = comment(client, workspace, issue.issue_id, "@builder please take a look")

    comment(client, workspace, issue.issue_id, "Also check the tests", parent=root)
    comment(client, workspace, issue.issue_id, "/stop", parent=root)

    actions = [job["event"]["action"] for job in queued]
    assert actions == ["created", "prompted", "prompted"]
    assert queued[1]["event"]["agentActivity"]["content"]["body"] == "Also check the tests"
    assert queued[1]["event"]["agentSession"]["comment"]["id"] == root
    assert queued[2]["event"]["agentActivity"]["signal"] == "stop"


def test_the_agents_own_activity_sends_nothing(
    client: TestClient, repositories: Any, workspace: str, agents: Any, issue: Issue, queued: list[dict[str, Any]]
) -> None:
    """Thoughts and responses the agent records, and the comments they mirror, send no event."""
    as_person(client, MEMBER)
    session = open_for_agent(client, workspace, issue.issue_id)
    as_agent(client, repositories, workspace)

    thought = post_activity(client, workspace, session["id"], {"type": "thought", "body": "Reading"})
    answer = post_activity(client, workspace, session["id"], {"type": "response", "body": "Done"})

    assert thought.status_code == 201
    assert answer.status_code == 201
    assert len(queued) == 1
    assert len(sessions_of(repositories, workspace, issue)) == 1


def test_no_queue_means_nothing_is_sent(
    client: TestClient, workspace: str, agents: Any, issue: Issue, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without a dispatch queue configured the session still opens and nothing is queued."""
    calls: list[Any] = []
    monkeypatch.setattr(settings, "WEBHOOK_DISPATCH_QUEUE_URL", "")
    monkeypatch.setattr(agent_session_events, "enqueue", lambda *args, **kwargs: calls.append(args))
    as_person(client, MEMBER)

    open_for_agent(client, workspace, issue.issue_id)

    assert calls == []


def test_a_failing_queue_does_not_fail_the_write(
    client: TestClient, workspace: str, agents: Any, issue: Issue, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A queue that raises is logged, and the session is opened anyway."""

    def broken(*args: Any, **kwargs: Any) -> str:
        """Fail like an unreachable queue."""
        raise RuntimeError("queue down")

    monkeypatch.setattr(settings, "WEBHOOK_DISPATCH_QUEUE_URL", QUEUE_URL)
    monkeypatch.setattr(agent_session_events, "enqueue", broken)
    as_person(client, MEMBER)

    session = open_for_agent(client, workspace, issue.issue_id)

    assert session["agent_id"] == AGENT


def sessions_of(repositories: Any, workspace: str, issue: Issue) -> list[Any]:
    """Every session on the issue.

    Args:
        repositories: The mocked bundle.
        workspace: The workspace.
        issue: The issue.

    Returns:
        The sessions.
    """
    return sessions(repositories, workspace, issue.issue_id)

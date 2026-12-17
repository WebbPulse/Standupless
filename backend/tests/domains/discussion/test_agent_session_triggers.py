"""What a person's comments and issue writes do to agent sessions, and what an agent's replies do to the thread.

Mentioning an agent opens a session on the comment's thread, or prompts the one
the agent already has open; replying in that thread prompts it, `/stop` stops it,
and delegating the issue or mentioning the agent in the description opens one
with no thread. An agent's responses and elicitations come back into the thread
as its own comments, and nothing an agent writes ever prompts a session.
"""

from __future__ import annotations

import threading
from typing import Any, Optional

import pytest
from fastapi.testclient import TestClient

from app.common.agent_session_triggers import STOP_COMMAND, is_stop_command, on_issue_written
from app.common.agent_sessions import open_session
from app.common.api.dependencies.authz import AuthzContext
from app.common.db.dynamo.agent_sessions import AgentActivity, AgentSession, as_activity
from app.common.db.dynamo.issues import Issue
from app.common.db.dynamo.users import APP_KIND, User
from app.common.issue_writes import update_issue
from tests.domains.discussion.test_agent_sessions import AGENT, AGENT_SCOPES, OTHER_AGENT, as_agent, as_person, base
from tests.domains.helpers import MEMBER, OWNER, add_member


def make_agent(repositories: Any, workspace: str, agent_id: str, name: str) -> str:
    """Seed one agent of the workspace with a handle of its own.

    Args:
        repositories: The mocked bundle.
        workspace: The workspace.
        agent_id: The agent's user id.
        name: Its display name, which is its handle.

    Returns:
        The agent's user id.
    """
    repositories.users.create(
        User(id=agent_id, email=f"{agent_id.lower()}@agents.invalid", display_name=name, kind=APP_KIND)
    )
    add_member(repositories, workspace, agent_id, "app")
    return agent_id


@pytest.fixture
def agents(repositories: Any, workspace: str) -> tuple[str, str]:
    """Two agents, `@builder` and `@reviewer`.

    Args:
        repositories: The mocked bundle.
        workspace: The seeded workspace.

    Returns:
        The two agents' user ids.
    """
    return (
        make_agent(repositories, workspace, AGENT, "builder"),
        make_agent(repositories, workspace, OTHER_AGENT, "reviewer"),
    )


def comment(client: TestClient, workspace: str, issue_id: str, body: str, parent: Optional[str] = None) -> str:
    """Post a comment as whoever the client is and return its id.

    Args:
        client: The test client.
        workspace: The workspace.
        issue_id: The issue.
        body: The body.
        parent: The comment it replies to, if any.

    Returns:
        The new comment's id.
    """
    payload: dict[str, Any] = {"body": body}
    if parent is not None:
        payload["parent_comment_id"] = parent
    response = client.post(f"{base(workspace)}/issues/{issue_id}/comments", json=payload)
    assert response.status_code == 201, response.text
    comment_id: str = response.json()["comment_id"]
    return comment_id


def sessions(repositories: Any, workspace: str, issue_id: str) -> list[AgentSession]:
    """Every session on the issue, oldest first.

    Args:
        repositories: The mocked bundle.
        workspace: The workspace.
        issue_id: The issue.

    Returns:
        The sessions.
    """
    rows: list[AgentSession] = repositories.agent_sessions.list_sessions(workspace, issue_id=issue_id)
    return rows


def activities(repositories: Any, workspace: str, session_id: str) -> list[AgentActivity]:
    """Every activity stored in a session, oldest first.

    Args:
        repositories: The mocked bundle.
        workspace: The workspace.
        session_id: The session.

    Returns:
        The activities.
    """
    page = repositories.agent_sessions.list_activities(workspace, session_id, limit=100)
    return [as_activity(item) for item in page.items]


def person(workspace: str, user_id: str = MEMBER) -> AuthzContext:
    """A signed in member's context.

    Args:
        workspace: The workspace.
        user_id: The person.

    Returns:
        The context.
    """
    return AuthzContext(workspace_id=workspace, user_id=user_id, role="member")


def test_the_stop_command_is_exact() -> None:
    """Only `/stop` alone, in any case and padding, is the stop command."""
    assert STOP_COMMAND == "/stop"
    assert is_stop_command("  /STOP \n")
    assert not is_stop_command("/stop please")
    assert not is_stop_command("stop")


def test_a_mention_opens_a_session_on_the_thread(
    client: TestClient, repositories: Any, workspace: str, agents: Any, issue: Issue
) -> None:
    """A person mentioning an agent opens one session for it, anchored to the comment, with no prompt."""
    as_person(client, MEMBER)

    root = comment(client, workspace, issue.issue_id, "@builder please take a look")

    [session] = sessions(repositories, workspace, issue.issue_id)
    assert session.agent_id == AGENT
    assert session.creator_id == MEMBER
    assert session.source_comment_id == root
    assert session.state == "pending"
    assert activities(repositories, workspace, session.session_id) == []


def test_a_mention_in_a_reply_anchors_the_session_to_the_thread_root(
    client: TestClient, repositories: Any, workspace: str, agents: Any, issue: Issue
) -> None:
    """The session belongs to the thread, so its source is the root rather than the reply."""
    as_person(client, MEMBER)
    root = comment(client, workspace, issue.issue_id, "Something is off here")

    comment(client, workspace, issue.issue_id, "@builder can you check", parent=root)

    [session] = sessions(repositories, workspace, issue.issue_id)
    assert session.source_comment_id == root


def test_a_second_mention_prompts_the_open_session(
    client: TestClient, repositories: Any, workspace: str, agents: Any, issue: Issue
) -> None:
    """An agent with a session open on the issue gets a prompt rather than a second session."""
    as_person(client, MEMBER)
    comment(client, workspace, issue.issue_id, "@builder start here")

    second = comment(client, workspace, issue.issue_id, "@builder and also this")

    [session] = sessions(repositories, workspace, issue.issue_id)
    [prompt] = activities(repositories, workspace, session.session_id)
    assert prompt.content.type == "prompt"
    assert prompt.content.body == "@builder and also this"
    assert prompt.source_comment_id == second
    assert prompt.author_id == MEMBER


def test_an_edit_that_adds_a_mention_opens_a_session(
    client: TestClient, repositories: Any, workspace: str, agents: Any, issue: Issue
) -> None:
    """An edit reaches only the agents it newly mentions."""
    as_person(client, MEMBER)
    root = comment(client, workspace, issue.issue_id, "@builder look")

    response = client.patch(
        f"{base(workspace)}/comments/{root}",
        json={"issue_id": issue.issue_id, "body": "@builder look, @reviewer too"},
    )

    assert response.status_code == 200, response.text
    rows = sessions(repositories, workspace, issue.issue_id)
    assert sorted(row.agent_id for row in rows) == sorted([AGENT, OTHER_AGENT])
    builder = next(row for row in rows if row.agent_id == AGENT)
    assert activities(repositories, workspace, builder.session_id) == []


def test_a_reply_in_the_thread_prompts_and_reopens_the_session(
    client: TestClient, repositories: Any, workspace: str, agents: Any, issue: Issue
) -> None:
    """A person's reply prompts the thread's session, sending a finished one back to pending."""
    as_person(client, MEMBER)
    root = comment(client, workspace, issue.issue_id, "@builder fix it")
    [session] = sessions(repositories, workspace, issue.issue_id)
    as_agent(client, repositories, workspace)
    done = client.post(
        f"{base(workspace)}/agent-sessions/{session.session_id}/activities",
        json={"content": {"type": "response", "body": "Fixed"}},
    )
    assert done.status_code == 201, done.text
    as_person(client, MEMBER)

    reply = comment(client, workspace, issue.issue_id, "Not quite, the test still fails", parent=root)

    stored = repositories.agent_sessions.get_session(workspace, session.session_id)
    assert stored.state == "pending"
    prompt = activities(repositories, workspace, session.session_id)[-1]
    assert prompt.content.type == "prompt"
    assert prompt.source_comment_id == reply


def test_a_stop_reply_completes_the_session(
    client: TestClient, repositories: Any, workspace: str, agents: Any, issue: Issue
) -> None:
    """A reply that is exactly `/stop` records a stop prompt, which completes the session."""
    as_person(client, MEMBER)
    root = comment(client, workspace, issue.issue_id, "@builder go")
    [session] = sessions(repositories, workspace, issue.issue_id)

    comment(client, workspace, issue.issue_id, " /Stop ", parent=root)

    stored = repositories.agent_sessions.get_session(workspace, session.session_id)
    assert stored.state == "complete"
    [stop] = activities(repositories, workspace, session.session_id)
    assert stop.signal == "stop"


def test_an_agents_own_reply_is_not_a_prompt(
    client: TestClient, repositories: Any, workspace: str, agents: Any, issue: Issue
) -> None:
    """An agent commenting in its thread, even mentioning another agent, prompts and opens nothing."""
    as_person(client, MEMBER)
    root = comment(client, workspace, issue.issue_id, "@builder go")
    [session] = sessions(repositories, workspace, issue.issue_id)
    as_agent(client, repositories, workspace, scopes=(*AGENT_SCOPES, "comments:write"))

    comment(client, workspace, issue.issue_id, "On it, @reviewer will check after", parent=root)

    assert [row.session_id for row in sessions(repositories, workspace, issue.issue_id)] == [session.session_id]
    assert activities(repositories, workspace, session.session_id) == []


def test_a_response_is_mirrored_into_the_thread_by_the_agent(
    client: TestClient, repositories: Any, workspace: str, agents: Any, issue: Issue
) -> None:
    """A response becomes the agent's reply in the thread, recorded as the activity's source, without looping."""
    as_person(client, MEMBER)
    root = comment(client, workspace, issue.issue_id, "@builder go")
    [session] = sessions(repositories, workspace, issue.issue_id)
    as_agent(client, repositories, workspace)

    response = client.post(
        f"{base(workspace)}/agent-sessions/{session.session_id}/activities",
        json={"content": {"type": "elicitation", "body": "Which branch, @builder?"}},
    )

    assert response.status_code == 201, response.text
    [activity] = activities(repositories, workspace, session.session_id)
    mirrored = repositories.comments.get(workspace, issue.issue_id, activity.source_comment_id)
    assert mirrored is not None
    assert mirrored.author_id == AGENT
    assert mirrored.parent_comment_id == root
    assert mirrored.body == "Which branch, @builder?"
    stored = repositories.agent_sessions.get_session(workspace, session.session_id)
    assert stored.state == "awaiting_input"
    assert len(sessions(repositories, workspace, issue.issue_id)) == 1


def test_a_thought_is_not_mirrored(
    client: TestClient, repositories: Any, workspace: str, agents: Any, issue: Issue
) -> None:
    """Only responses and elicitations reach the discussion."""
    as_person(client, MEMBER)
    comment(client, workspace, issue.issue_id, "@builder go")
    [session] = sessions(repositories, workspace, issue.issue_id)
    as_agent(client, repositories, workspace)

    client.post(
        f"{base(workspace)}/agent-sessions/{session.session_id}/activities",
        json={"content": {"type": "thought", "body": "Reading"}},
    )

    assert len(list(repositories.comments.iter_for_issue(workspace, issue.issue_id))) == 1


def test_delegating_to_an_agent_opens_a_session_and_its_first_response_starts_the_thread(
    client: TestClient, repositories: Any, workspace: str, agents: Any, issue: Issue
) -> None:
    """Delegation opens a threadless session; the first response starts a thread replies then prompt."""
    update_issue(repositories, person(workspace), issue, {"delegate_id": AGENT})

    [session] = sessions(repositories, workspace, issue.issue_id)
    assert session.agent_id == AGENT
    assert session.creator_id == MEMBER
    assert session.source_comment_id is None

    as_agent(client, repositories, workspace)
    response = client.post(
        f"{base(workspace)}/agent-sessions/{session.session_id}/activities",
        json={"content": {"type": "response", "body": "Done"}},
    )
    assert response.status_code == 201, response.text
    stored = repositories.agent_sessions.get_session(workspace, session.session_id)
    top = repositories.comments.get(workspace, issue.issue_id, stored.source_comment_id)
    assert top is not None
    assert top.parent_comment_id is None
    assert top.author_id == AGENT

    as_person(client, MEMBER)
    comment(client, workspace, issue.issue_id, "Thanks, one more thing", parent=top.comment_id)
    assert repositories.agent_sessions.get_session(workspace, session.session_id).state == "pending"


def test_assigning_a_person_opens_nothing(repositories: Any, workspace: str, agents: Any, issue: Issue) -> None:
    """Only delegation to an agent reaches it; an assignee does not."""
    update_issue(repositories, person(workspace), issue, {"assignee_id": MEMBER})

    assert sessions(repositories, workspace, issue.issue_id) == []


def test_a_description_mention_opens_a_session(repositories: Any, workspace: str, agents: Any, issue: Issue) -> None:
    """Mentioning an agent in the description opens a threadless session, once."""
    updated = update_issue(repositories, person(workspace), issue, {"body": "@reviewer please review"})
    update_issue(repositories, person(workspace), updated, {"body": "@reviewer please review this"})

    [session] = sessions(repositories, workspace, issue.issue_id)
    assert session.agent_id == OTHER_AGENT
    assert session.source_comment_id is None


def test_an_alias_mention_in_a_comment_opens_a_session_like_the_handle(
    client: TestClient, repositories: Any, workspace: str, agents: Any, issue: Issue
) -> None:
    """A mention of an agent's alias wakes it exactly as its main handle does, and is stored as its id."""
    repositories.users.update(AGENT, aliases=["bob"])
    as_person(client, MEMBER)

    root = comment(client, workspace, issue.issue_id, "@Bob please take a look")

    [session] = sessions(repositories, workspace, issue.issue_id)
    assert session.agent_id == AGENT
    assert session.source_comment_id == root
    stored = repositories.comments.get(workspace, issue.issue_id, root)
    assert stored is not None
    assert stored.mentions == [AGENT]


def test_an_alias_mention_in_the_description_opens_a_session(
    repositories: Any, workspace: str, agents: Any, issue: Issue
) -> None:
    """Mentioning an agent's alias in the description opens a session for it."""
    repositories.users.update(OTHER_AGENT, aliases=["rev"])

    updated = update_issue(repositories, person(workspace), issue, {"body": "@rev please review"})

    assert updated.mentioned_user_ids == [OTHER_AGENT]
    [session] = sessions(repositories, workspace, issue.issue_id)
    assert session.agent_id == OTHER_AGENT


def test_an_agents_own_issue_write_opens_nothing(repositories: Any, workspace: str, agents: Any, issue: Issue) -> None:
    """An agent's writes are never triggers."""
    delegated = issue.model_copy(update={"delegate_id": OTHER_AGENT})

    on_issue_written(repositories, AuthzContext(workspace_id=workspace, user_id=AGENT, role="app"), issue, delegated)

    assert sessions(repositories, workspace, issue.issue_id) == []


def _atomic_moto_writes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make moto apply each item write whole, condition and write together, as DynamoDB does.

    moto checks a write's condition and then stores the item without a lock, so two
    threads can both pass the same `attribute_not_exists` check. DynamoDB never
    lets that happen, and the session guard relies on it not happening.

    Args:
        monkeypatch: The patcher that owns the wraps and undoes them.
    """
    from moto.dynamodb.models import DynamoDBBackend

    writes = threading.Lock()
    for name in ("put_item", "update_item", "delete_item"):
        original = getattr(DynamoDBBackend, name)

        def serialized(self: Any, *args: Any, _original: Any = original, **kwargs: Any) -> Any:
            """Run one moto item write while no other write runs."""
            with writes:
                return _original(self, *args, **kwargs)

        monkeypatch.setattr(DynamoDBBackend, name, serialized)


def test_concurrent_opens_share_one_session(
    repositories: Any, workspace: str, agents: Any, issue: Issue, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Racing opens for one agent and issue, such as a mention and a delegation, open one session."""
    _atomic_moto_writes(monkeypatch)
    barrier = threading.Barrier(4)
    results: list[str] = []
    created: list[bool] = []
    lock = threading.Lock()

    def race(user_id: str) -> None:
        """Open a session for the agent once every racer is ready.

        Args:
            user_id: The person opening it.
        """
        barrier.wait()
        opened = open_session(repositories, person(workspace, user_id), issue.issue_id, agent_id=AGENT)
        with lock:
            results.append(opened.session.session_id)
            created.append(opened.created)

    threads = [threading.Thread(target=race, args=(user_id,)) for user_id in (MEMBER, OWNER, MEMBER, OWNER)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(set(results)) == 1
    assert created.count(True) == 1
    assert [row.session_id for row in sessions(repositories, workspace, issue.issue_id)] == [results[0]]


def test_a_finished_session_lets_the_next_open_start_fresh(
    repositories: Any, workspace: str, agents: Any, issue: Issue
) -> None:
    """The guard only holds while the session it names is open."""
    first = open_session(repositories, person(workspace), issue.issue_id, agent_id=AGENT).session
    repositories.agent_sessions.update_session(workspace, first.session_id, {"state": "complete"})

    second = open_session(repositories, person(workspace), issue.issue_id, agent_id=AGENT)

    assert second.created
    assert second.session.session_id != first.session_id


def test_the_open_that_loses_the_guard_returns_the_winner(
    repositories: Any, workspace: str, agents: Any, issue: Issue, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An open that read no guard but lost the claim drops its own row and answers the winner's session."""
    winner = open_session(repositories, person(workspace), issue.issue_id, agent_id=AGENT).session
    store = repositories.agent_sessions
    real = store.guarded_session_id
    reads: list[int] = []

    def stale_first(workspace_id: str, agent_id: str, issue_id: str) -> Optional[str]:
        """Answer no guard on the first read, as a racer reading before the winner's claim would.

        Args:
            workspace_id: The workspace.
            agent_id: The agent.
            issue_id: The issue.

        Returns:
            The guarded session id, or `None` on the first read.
        """
        reads.append(1)
        return None if len(reads) == 1 else real(workspace_id, agent_id, issue_id)

    monkeypatch.setattr(store, "guarded_session_id", stale_first)

    loser = open_session(repositories, person(workspace, OWNER), issue.issue_id, agent_id=AGENT)

    assert not loser.created
    assert loser.session.session_id == winner.session_id
    assert [row.session_id for row in sessions(repositories, workspace, issue.issue_id)] == [winner.session_id]

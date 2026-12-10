"""The agent session service and store: state derivation, ordering and ephemeral superseding.

Driven through `app.common.agent_sessions` with a hand-built caller rather than
through a route, because these are the rules every later surface calls the same
way, and a state transition is clearer read as one call than as a request.
"""

from __future__ import annotations

from typing import Any, Optional

import pytest
from fastapi import HTTPException

from app.common.agent_sessions import (
    activity_page,
    append_activity,
    list_issue_sessions,
    next_state,
    open_session,
)
from app.common.api.dependencies.authz import AuthzContext
from app.common.db.dynamo.agent_sessions import (
    ActivityContent,
    AgentActivitySignal,
    AgentActivityType,
    AgentSession,
    AgentSessionState,
)
from app.common.db.dynamo.issues import Issue
from app.common.db.dynamo.users import APP_KIND, User
from tests.domains.discussion.conftest import seed_issue
from tests.domains.helpers import MEMBER, add_member

AGENT = "01JB00000000000000000AGNT1"


@pytest.fixture
def agent(repositories: Any, workspace: str) -> str:
    """One agent of the workspace.

    Args:
        repositories: The mocked bundle.
        workspace: The seeded workspace.

    Returns:
        The agent's user id.
    """
    repositories.users.create(User(id=AGENT, email="bot@agents.invalid", display_name="bot", kind=APP_KIND))
    add_member(repositories, workspace, AGENT, "app")
    return AGENT


def as_agent(workspace: str) -> AuthzContext:
    """The agent as a caller.

    Args:
        workspace: The workspace.

    Returns:
        The caller.
    """
    return AuthzContext(workspace_id=workspace, user_id=AGENT, role="app")


def as_member(workspace: str) -> AuthzContext:
    """The member as a caller.

    Args:
        workspace: The workspace.

    Returns:
        The caller.
    """
    return AuthzContext(workspace_id=workspace, user_id=MEMBER, role="member")


def content(content_type: AgentActivityType) -> ActivityContent:
    """A valid content of one type.

    Args:
        content_type: The type.

    Returns:
        The content.
    """
    if content_type == "action":
        return ActivityContent(type="action", action="Searching", parameter="flaky tests")
    return ActivityContent(type=content_type, body=f"A {content_type}")


def record(
    repositories: Any,
    workspace: str,
    session: AgentSession,
    content_type: AgentActivityType,
    *,
    signal: Optional[AgentActivitySignal] = None,
    ephemeral: bool = False,
) -> AgentSession:
    """Record one activity as whoever may write that type and return the session after it.

    Args:
        repositories: The mocked bundle.
        workspace: The workspace.
        session: The session.
        content_type: The activity's type.
        signal: The signal it carries.
        ephemeral: Whether it is ephemeral.

    Returns:
        The session after the activity.
    """
    caller = as_member(workspace) if content_type == "prompt" else as_agent(workspace)
    appended = append_activity(
        repositories, caller, session.session_id, content=content(content_type), signal=signal, ephemeral=ephemeral
    )
    return appended.after


def opened(repositories: Any, workspace: str, issue: Issue) -> AgentSession:
    """A new session for the agent on the issue.

    Args:
        repositories: The mocked bundle.
        workspace: The workspace.
        issue: The issue.

    Returns:
        The session.
    """
    return open_session(repositories, as_agent(workspace), issue.issue_id).session


def test_a_new_session_is_pending(repositories: Any, workspace: str, agent: str, issue: Issue) -> None:
    """Opening a session records the caller as creator and leaves it pending and unstarted."""
    result = open_session(repositories, as_member(workspace), issue.issue_id, agent_id=agent)

    assert result.created
    assert result.session.state == "pending"
    assert result.session.creator_id == MEMBER
    assert result.session.started_at is None
    assert result.session.ended_at is None


@pytest.mark.parametrize(
    ("content_type", "signal", "expected"),
    [
        ("thought", None, "active"),
        ("action", None, "active"),
        ("elicitation", None, "awaiting_input"),
        ("elicitation", "auth", "awaiting_input"),
        ("elicitation", "select", "awaiting_input"),
        ("response", None, "complete"),
        ("error", None, "error"),
        ("prompt", None, "pending"),
        ("prompt", "continue", "pending"),
        ("prompt", "stop", "complete"),
    ],
)
def test_each_activity_moves_the_state(
    repositories: Any,
    workspace: str,
    agent: str,
    issue: Issue,
    content_type: AgentActivityType,
    signal: Optional[AgentActivitySignal],
    expected: AgentSessionState,
) -> None:
    """Every activity type, with every signal it may carry, leaves the session in its state."""
    session = record(repositories, workspace, opened(repositories, workspace, issue), "thought")

    after = record(repositories, workspace, session, content_type, signal=signal)

    assert after.state == expected
    assert next_state(content_type, signal) == expected


def test_the_first_agent_activity_starts_the_session(
    repositories: Any, workspace: str, agent: str, issue: Issue
) -> None:
    """A prompt does not start a session; the agent's first activity does, and later ones keep that time."""
    session = opened(repositories, workspace, issue)

    prompted = record(repositories, workspace, session, "prompt")
    started = record(repositories, workspace, prompted, "thought")
    later = record(repositories, workspace, started, "action")

    assert prompted.started_at is None
    assert started.started_at is not None
    assert later.started_at == started.started_at


@pytest.mark.parametrize("closing", ["response", "error"])
def test_a_prompt_reopens_a_finished_session(
    repositories: Any, workspace: str, agent: str, issue: Issue, closing: AgentActivityType
) -> None:
    """A complete or errored session has an end; a prompt sends it back to pending and clears the end."""
    finished = record(repositories, workspace, opened(repositories, workspace, issue), closing)

    reopened = record(repositories, workspace, finished, "prompt")

    assert finished.ended_at is not None
    assert reopened.state == "pending"
    assert reopened.ended_at is None


def test_a_stop_prompt_completes_the_session(repositories: Any, workspace: str, agent: str, issue: Issue) -> None:
    """A prompt carrying stop completes the session and sets its end."""
    session = record(repositories, workspace, opened(repositories, workspace, issue), "thought")

    stopped = record(repositories, workspace, session, "prompt", signal="stop")

    assert stopped.state == "complete"
    assert stopped.ended_at is not None


def test_an_ephemeral_activity_moves_the_state(repositories: Any, workspace: str, agent: str, issue: Issue) -> None:
    """An ephemeral thought still makes the session active."""
    after = record(repositories, workspace, opened(repositories, workspace, issue), "thought", ephemeral=True)

    assert after.state == "active"


def test_append_reports_the_session_before_and_after(
    repositories: Any, workspace: str, agent: str, issue: Issue
) -> None:
    """The append answers the session either side of the activity and the stored activity."""
    session = opened(repositories, workspace, issue)

    appended = append_activity(repositories, as_agent(workspace), session.session_id, content=content("elicitation"))

    assert appended.before.state == "pending"
    assert appended.after.state == "awaiting_input"
    assert appended.after.last_activity_id == appended.activity.activity_id
    assert appended.activity.actor_kind == "app"
    assert appended.activity.issue_id == issue.issue_id


def test_activities_read_oldest_first(repositories: Any, workspace: str, agent: str, issue: Issue) -> None:
    """A session's activities read in the order they were recorded."""
    session = opened(repositories, workspace, issue)
    for content_type in ("thought", "action", "elicitation", "prompt", "response"):
        session = record(repositories, workspace, session, content_type)

    rows, next_cursor = activity_page(repositories, as_member(workspace), session.session_id)

    assert [row.content.type for row in rows] == ["thought", "action", "elicitation", "prompt", "response"]
    assert next_cursor is None


def test_the_next_activity_supersedes_an_ephemeral_one(
    repositories: Any, workspace: str, agent: str, issue: Issue
) -> None:
    """An ephemeral activity lists while it is the latest, then drops out but stays stored."""
    session = opened(repositories, workspace, issue)
    session = record(repositories, workspace, session, "thought")
    session = record(repositories, workspace, session, "action", ephemeral=True)

    while_latest, _ = activity_page(repositories, as_member(workspace), session.session_id)
    session = record(repositories, workspace, session, "response")
    after, _ = activity_page(repositories, as_member(workspace), session.session_id)
    stored = repositories.agent_sessions.list_activities(workspace, session.session_id).items

    assert [row.content.type for row in while_latest] == ["thought", "action"]
    assert [row.content.type for row in after] == ["thought", "response"]
    assert len(stored) == 3


def test_an_agent_has_one_open_session_per_issue(repositories: Any, workspace: str, agent: str, issue: Issue) -> None:
    """Opening again returns the open session; once it finishes, the next open is a new session."""
    first = open_session(repositories, as_agent(workspace), issue.issue_id)
    again = open_session(repositories, as_member(workspace), issue.issue_id, agent_id=agent)
    record(repositories, workspace, first.session, "response")
    fresh = open_session(repositories, as_agent(workspace), issue.issue_id)

    assert not again.created
    assert again.session.session_id == first.session.session_id
    assert fresh.created
    assert fresh.session.session_id != first.session.session_id


def test_an_issue_lists_its_sessions_oldest_first(repositories: Any, workspace: str, agent: str, issue: Issue) -> None:
    """Sessions on an issue read in creation order, and another issue's stay out."""
    other = seed_issue(repositories, workspace, issue.team_id, "01JB0000000000000000000IS3", 3)
    first = opened(repositories, workspace, issue)
    record(repositories, workspace, first, "response")
    second = opened(repositories, workspace, issue)
    opened(repositories, workspace, other)

    rows = list_issue_sessions(repositories, as_member(workspace), issue.issue_id)

    assert [row.session_id for row in rows] == [first.session_id, second.session_id]


def test_a_purged_issue_takes_its_sessions_and_activities(
    repositories: Any, workspace: str, agent: str, issue: Issue
) -> None:
    """Deleting an issue's sessions removes the activities too."""
    session = record(repositories, workspace, opened(repositories, workspace, issue), "thought")

    removed = repositories.agent_sessions.delete_for_issue(workspace, issue.issue_id)

    assert removed == 1
    assert repositories.agent_sessions.get_session(workspace, session.session_id) is None
    assert repositories.agent_sessions.list_activities(workspace, session.session_id).items == []


def test_sessions_stay_out_of_the_issue_attachments(
    repositories: Any, workspace: str, agent: str, issue: Issue
) -> None:
    """Sharing the attachments table leaves an issue's attachment list untouched."""
    record(repositories, workspace, opened(repositories, workspace, issue), "thought")

    assert repositories.attachments.iter_for_issue(workspace, issue.issue_id) == []


def test_an_agent_names_only_itself(repositories: Any, workspace: str, agent: str, issue: Issue) -> None:
    """An agent opening a session for another id is refused."""
    with pytest.raises(HTTPException) as refused:
        open_session(repositories, as_agent(workspace), issue.issue_id, agent_id=MEMBER)

    assert refused.value.status_code == 403

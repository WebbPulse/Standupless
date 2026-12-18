"""Agent sessions: opening one on an issue, recording its activities, and reading them back.

This is the one place the rules live, so the REST routes, and later the mention
and delegation triggers, the webhooks and the MCP tools, all behave the same way
without one domain importing another.

A session's state is never set directly. It is derived from what is recorded in
it: a thought or an action makes it `active`, an elicitation `awaiting_input`, a
response `complete`, an error `error`, and a person's prompt sends it back to
`pending`, reopening a finished session, unless the prompt carries `stop`, which
completes it. Only the session's agent records agent activity, and only a person
who can read the issue prompts.

An agent has at most one open session per issue, held by a guard row claimed with
a conditional put, so a mention and a delegation landing together open one
session between them. A response or an elicitation is mirrored into the issue's
discussion as a comment by the agent, a reply in the session's thread or, for a
session no comment started, a new thread that becomes the session's own.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, Optional

from fastapi import HTTPException, status
from webbpulse.dynamodb import encode_start_key

from app.common import agent_session_events
from app.common.api.dependencies.authz import AuthzContext
from app.common.api.dependencies.repositories import Repositories
from app.common.api.pagination import decode_offset_cursor, encode_offset_cursor, resume_key
from app.common.comment_posting import post_comment
from app.common.db.dynamo.agent_sessions import (
    AGENT_AUTHORED_TYPES,
    CLOSED_STATES,
    ActivityActorKind,
    ActivityContent,
    AgentActivity,
    AgentActivitySignal,
    AgentActivityType,
    AgentSession,
    AgentSessionState,
    ExternalUrl,
    PlanStep,
    activity_rule_violation,
    as_activity,
)
from app.common.db.dynamo.api_keys import is_service_subject
from app.common.db.dynamo.base import utc_now
from app.common.db.dynamo.comments import Comment
from app.common.db.dynamo.issues import Issue
from app.common.db.dynamo.memberships import APP_ROLE
from app.common.discussion_rules import forbidden
from app.common.issue_privacy import issue_reader, person_can_see_issue
from app.common.issue_rules import load_visible_issue, not_found, unprocessable

OPEN_STATES: tuple[AgentSessionState, ...] = ("pending", "active", "awaiting_input")

STATE_BY_TYPE: dict[AgentActivityType, AgentSessionState] = {
    "thought": "active",
    "action": "active",
    "elicitation": "awaiting_input",
    "response": "complete",
    "error": "error",
    "prompt": "pending",
}
"""The state each activity type leaves a session in, before a prompt's signal is considered."""

MIRRORED_TYPES: frozenset[AgentActivityType] = frozenset({"response", "elicitation"})
"""The activity types an agent's session also posts into the issue's discussion, as Linear does."""

GUARD_ATTEMPTS = 5
"""How many times opening a session re-reads the guard after losing a race before giving up."""

ActivityOrder = Literal["oldest", "newest"]
"""The orders a session's activities can be read in, oldest first being the default."""


@dataclass(frozen=True)
class OpenedSession:
    """What `open_session` answers: the session, and whether this call created it."""

    session: AgentSession
    created: bool


@dataclass(frozen=True)
class AppendedActivity:
    """What `append_activity` answers: the session either side of the activity, and the activity."""

    before: AgentSession
    after: AgentSession
    activity: AgentActivity


def caller_is_agent(context: AuthzContext) -> bool:
    """Whether the caller is an agent acting as itself, through an agent key.

    Args:
        context: The caller.

    Returns:
        Whether the caller holds the workspace's agent role.
    """
    return context.role == APP_ROLE


def caller_is_person(context: AuthzContext) -> bool:
    """Whether the caller is a person, rather than an agent or a workspace key's synthetic subject.

    Args:
        context: The caller.

    Returns:
        Whether the caller is a person.
    """
    return not caller_is_agent(context) and not is_service_subject(context.user_id)


def next_state(content_type: AgentActivityType, signal: Optional[AgentActivitySignal]) -> AgentSessionState:
    """The state one activity leaves its session in.

    Args:
        content_type: The activity's type.
        signal: The signal it carries, if any.

    Returns:
        The session's new state.
    """
    if content_type == "prompt" and signal == "stop":
        return "complete"
    return STATE_BY_TYPE[content_type]


def _load_issue_for(repositories: Repositories, context: AuthzContext, issue_id: str) -> Issue:
    """The live issue a session hangs off, when the caller may read it, or a 404.

    Args:
        repositories: The request's repositories.
        context: The caller.
        issue_id: The issue.

    Returns:
        The issue.

    Raises:
        HTTPException: 404 when the issue is gone or the caller cannot read it.
    """
    return load_visible_issue(repositories, context, issue_id)


def load_session(repositories: Repositories, context: AuthzContext, session_id: str) -> AgentSession:
    """One session the caller may read, or a 404.

    A session is readable exactly when its issue is, so one on an issue the caller
    cannot see is indistinguishable from one that never existed.

    Args:
        repositories: The request's repositories.
        context: The caller.
        session_id: The session.

    Returns:
        The session.

    Raises:
        HTTPException: 404 when the session is absent or its issue is invisible to the caller.
    """
    session = repositories.agent_sessions.get_session(context.workspace_id, session_id)
    if session is None:
        raise not_found()
    _load_issue_for(repositories, context, session.issue_id)
    return session


def _target_agent(repositories: Repositories, context: AuthzContext, issue: Issue, agent_id: Optional[str]) -> str:
    """The agent a new session is for, checked against who is asking.

    Args:
        repositories: The request's repositories.
        context: The caller.
        issue: The issue the session is for.
        agent_id: The agent the caller named, if any.

    Returns:
        The agent's user id.

    Raises:
        HTTPException: 403 when an agent names another agent or a workspace key asks;
            422 when a person names no active agent that can read the issue.
    """
    if caller_is_agent(context):
        if agent_id is not None and agent_id != context.user_id:
            raise forbidden()
        return context.user_id
    if not caller_is_person(context):
        raise forbidden()
    if not agent_id:
        raise unprocessable("agent_id is required")
    membership = repositories.memberships.get(context.workspace_id, agent_id)
    user = repositories.users.get(agent_id) if membership is not None else None
    if membership is None or membership.role != APP_ROLE or user is None or not user.is_app:
        raise unprocessable("agent_id names no agent of this workspace")
    if membership.is_suspended:
        raise unprocessable("This agent is suspended")
    if not person_can_see_issue(repositories, issue, agent_id):
        raise unprocessable("This agent cannot see this issue")
    return agent_id


def open_session(
    repositories: Repositories,
    context: AuthzContext,
    issue_id: str,
    *,
    agent_id: Optional[str] = None,
    source_comment_id: Optional[str] = None,
) -> OpenedSession:
    """Open a session for an agent on an issue, or return the one it already has open.

    An agent opens its own sessions and may leave `agent_id` out. A person who can
    read the issue opens one for an active agent that can read it too. An agent has
    at most one open session per issue, so asking again returns that one.

    Args:
        repositories: The request's repositories.
        context: The caller.
        issue_id: The issue the session is for.
        agent_id: The agent, required when a person asks.
        source_comment_id: The comment that started the session, which must be on the issue;
            the session records the root of its thread.

    Returns:
        The session and whether this call created it.

    Raises:
        HTTPException: 404 when the issue is invisible; 403 or 422 as `_target_agent` says;
            422 when the source comment is not on the issue.
    """
    issue = _load_issue_for(repositories, context, issue_id)
    target = _target_agent(repositories, context, issue, agent_id)
    root_id: Optional[str] = None
    source: Optional[Comment] = None
    if source_comment_id is not None:
        source = repositories.comments.get(context.workspace_id, issue_id, source_comment_id)
        if source is None:
            raise unprocessable("source_comment_id names no comment on this issue")
        root_id = source.parent_comment_id or source.comment_id
    candidate = AgentSession(
        workspace_id=context.workspace_id,
        issue_id=issue_id,
        agent_id=target,
        creator_id=context.user_id,
        source_comment_id=root_id,
    )
    opened = _claim_session(repositories, candidate)
    if opened.created:
        agent_session_events.emit_created(repositories, context, opened.session, issue, source)
    return opened


def _claim_session(repositories: Repositories, candidate: AgentSession) -> OpenedSession:
    """Store a new session unless its agent already has one open on the issue, whoever races it.

    The session row is written before the guard is claimed, so a racer that reads
    the guard always finds the session it names. The claim is a compare and swap on
    what the guard named when read; the loser removes its own row and returns the
    winner's session.

    Args:
        repositories: The request's repositories.
        candidate: The session to open when none is open.

    Returns:
        The open session and whether this call created it.

    Raises:
        HTTPException: 409 when the guard keeps moving under every attempt.
    """
    store = repositories.agent_sessions
    workspace_id, agent_id, issue_id = candidate.workspace_id, candidate.agent_id, candidate.issue_id
    written = False
    for _ in range(GUARD_ATTEMPTS):
        held_id = store.guarded_session_id(workspace_id, agent_id, issue_id)
        held = store.get_session(workspace_id, held_id) if held_id is not None else None
        if held is not None and held.is_open:
            if written:
                store.delete_session(workspace_id, candidate.session_id)
            return OpenedSession(session=held, created=False)
        if not written:
            store.create_session(candidate)
            written = True
        if store.claim_guard(workspace_id, agent_id, issue_id, candidate.session_id, replacing=held_id):
            return OpenedSession(session=candidate, created=True)
    store.delete_session(workspace_id, candidate.session_id)
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={"error_code": "CONFLICT", "message": "Another session is opening for this agent"},
    )


def list_issue_sessions(repositories: Repositories, context: AuthzContext, issue_id: str) -> list[AgentSession]:
    """Every session on one issue the caller can read, oldest first.

    Args:
        repositories: The request's repositories.
        context: The caller.
        issue_id: The issue.

    Returns:
        The sessions in creation order.

    Raises:
        HTTPException: 404 when the issue is invisible to the caller.
    """
    _load_issue_for(repositories, context, issue_id)
    return repositories.agent_sessions.list_sessions(context.workspace_id, issue_id=issue_id)


def session_page(
    repositories: Repositories,
    context: AuthzContext,
    *,
    agent_id: Optional[str] = None,
    state: Optional[AgentSessionState] = None,
    issue_id: Optional[str] = None,
    cursor: Optional[str] = None,
    limit: int = 50,
) -> tuple[list[AgentSession], Optional[str]]:
    """One page of the workspace's sessions the caller can read, most recently updated first.

    An agent sees only its own sessions, whatever `agent_id` it passes.

    Args:
        repositories: The request's repositories.
        context: The caller.
        agent_id: Only this agent's sessions, when given.
        state: Only sessions in this state, when given.
        issue_id: Only this issue's sessions, when given.
        cursor: Where the previous page stopped.
        limit: The most sessions to return.

    Returns:
        The page and the cursor for the next one, `None` at the end.
    """
    if caller_is_agent(context):
        if agent_id is not None and agent_id != context.user_id:
            return [], None
        agent_id = context.user_id
    rows = repositories.agent_sessions.list_sessions(
        context.workspace_id,
        issue_id=issue_id,
        agent_id=agent_id,
        states=(state,) if state is not None else None,
    )
    issues = repositories.issues.get_many(context.workspace_id, sorted({row.issue_id for row in rows}))
    readable = issue_reader(repositories, context)
    visible_issue_ids = {issue_id for issue_id, issue in issues.items() if readable(issue)}
    visible = [row for row in rows if row.issue_id in visible_issue_ids]
    visible.sort(key=lambda row: (row.updated_at, row.session_id), reverse=True)
    scope = f"agent-sessions:{context.workspace_id}:{context.user_id}:{agent_id}:{state}:{issue_id}"
    offset = decode_offset_cursor(cursor, scope)
    page = visible[offset : offset + limit]
    end = offset + len(page)
    return page, encode_offset_cursor(end, scope) if end < len(visible) else None


def update_session(
    repositories: Repositories,
    context: AuthzContext,
    session_id: str,
    *,
    plan: Optional[list[PlanStep]] = None,
    external_urls: Optional[list[ExternalUrl]] = None,
) -> AgentSession:
    """Replace a session's plan or external links; only the session's agent may.

    Args:
        repositories: The request's repositories.
        context: The caller.
        session_id: The session.
        plan: The new plan, replacing the old one whole, when given.
        external_urls: The new links, replacing the old ones whole, when given.

    Returns:
        The updated session.

    Raises:
        HTTPException: 404 when the session is invisible; 403 when the caller is not its agent.
    """
    session = load_session(repositories, context, session_id)
    if not caller_is_agent(context) or context.user_id != session.agent_id:
        raise forbidden()
    values: dict[str, Any] = {}
    if plan is not None:
        values["plan"] = plan
    if external_urls is not None:
        values["external_urls"] = external_urls
    if not values:
        return session
    values["updated_at"] = utc_now()
    updated = repositories.agent_sessions.update_session(context.workspace_id, session_id, values)
    if updated is None:
        raise not_found()
    return updated


def _check_author(context: AuthzContext, session: AgentSession, content_type: AgentActivityType) -> ActivityActorKind:
    """Who may record this type of activity in this session, refusing anyone else.

    Args:
        context: The caller.
        session: The session.
        content_type: The activity's type.

    Returns:
        The actor kind the activity is recorded under.

    Raises:
        HTTPException: 403 when the caller may not record this type here.
    """
    if content_type in AGENT_AUTHORED_TYPES:
        if not caller_is_agent(context) or context.user_id != session.agent_id:
            raise forbidden()
        return "app"
    if not caller_is_person(context):
        raise forbidden()
    return "user"


def _session_changes(session: AgentSession, activity: AgentActivity, now: datetime) -> tuple[dict[str, Any], list[str]]:
    """The fields one activity sets on its session and the ones it clears.

    Args:
        session: The session before the activity.
        activity: The activity.
        now: When it was recorded.

    Returns:
        The values to set and the names to remove.
    """
    state = next_state(activity.content.type, activity.signal)
    values: dict[str, Any] = {"state": state, "updated_at": now}
    removed: list[str] = []
    if activity.actor_kind == "app" and session.started_at is None:
        values["started_at"] = now
    if state in CLOSED_STATES:
        values["ended_at"] = now
    elif session.ended_at is not None:
        removed.append("ended_at")
    return values, removed


def _thread_root(repositories: Repositories, session: AgentSession) -> Optional[str]:
    """The root comment of a session's thread, when the session has one that still exists.

    Args:
        repositories: The request's repositories.
        session: The session.

    Returns:
        The root comment id, or `None` when no comment started the session or it was deleted.
    """
    if session.source_comment_id is None:
        return None
    source = repositories.comments.get(session.workspace_id, session.issue_id, session.source_comment_id)
    if source is None:
        return None
    return source.parent_comment_id or source.comment_id


def _mirror(repositories: Repositories, context: AuthzContext, session: AgentSession, body: str) -> Comment:
    """Post what the agent said into the issue's discussion as the agent.

    It replies in the session's thread, or starts a new thread when the session
    has none. It goes through `post_comment`, which reacts to nothing, so the
    agent's own words never become a prompt.

    Args:
        repositories: The request's repositories.
        context: The agent.
        session: The session.
        body: What the agent said.

    Returns:
        The posted comment.
    """
    return post_comment(
        repositories, context, session.issue_id, body, parent_comment_id=_thread_root(repositories, session)
    )


def append_activity(
    repositories: Repositories,
    context: AuthzContext,
    session_id: str,
    *,
    content: ActivityContent,
    signal: Optional[AgentActivitySignal] = None,
    ephemeral: bool = False,
    source_comment_id: Optional[str] = None,
) -> AppendedActivity:
    """Record one activity in a session and move the session to the state it leaves it in.

    The session's agent records thoughts, actions, elicitations, responses and
    errors; a person who can read the issue records prompts. Every activity moves
    the state, ephemeral ones included. A response or an elicitation is also
    posted as the agent's comment, and the activity records that comment as its
    source; a session without a thread takes the new comment's thread as its own.

    Args:
        repositories: The request's repositories.
        context: The caller.
        session_id: The session.
        content: What the activity says.
        signal: The signal it carries, if any.
        ephemeral: Whether the next activity replaces it.
        source_comment_id: The comment the activity came from, if any.

    Returns:
        The session before and after, and the stored activity.

    Raises:
        HTTPException: 404 when the session is invisible; 403 when the caller may not
            record this type; 422 when the signal or the flag does not fit the type.
    """
    before = load_session(repositories, context, session_id)
    violation = activity_rule_violation(content.type, signal, ephemeral)
    if violation is not None:
        raise unprocessable(violation)
    actor_kind = _check_author(context, before, content.type)
    mirrored: Optional[Comment] = None
    if content.type in MIRRORED_TYPES and content.body is not None:
        mirrored = _mirror(repositories, context, before, content.body)
        source_comment_id = mirrored.comment_id
    now = utc_now()
    activity = repositories.agent_sessions.create_activity(
        AgentActivity(
            session_id=session_id,
            workspace_id=context.workspace_id,
            issue_id=before.issue_id,
            author_id=context.user_id,
            actor_kind=actor_kind,
            content=content,
            signal=signal,
            ephemeral=ephemeral,
            source_comment_id=source_comment_id,
            created_at=now,
        )
    )
    values, removed = _session_changes(before, activity, now)
    if mirrored is not None and mirrored.parent_comment_id is None:
        values["source_comment_id"] = mirrored.comment_id
    after = repositories.agent_sessions.record_activity(
        context.workspace_id, session_id, activity.activity_id, set_values=values, remove_names=removed
    )
    if after is None:
        after = repositories.agent_sessions.get_session(context.workspace_id, session_id) or before
    agent_session_events.emit_prompted(repositories, context, after, activity)
    return AppendedActivity(before=before, after=after, activity=activity)


def activity_page(
    repositories: Repositories,
    context: AuthzContext,
    session_id: str,
    *,
    cursor: Optional[str] = None,
    limit: int = 50,
    order: ActivityOrder = "oldest",
) -> tuple[list[AgentActivity], Optional[str]]:
    """One page of a session's activities, in the order asked, without the ephemeral ones since replaced.

    An ephemeral activity shows only while it is the session's latest; once anything
    follows it, it stays stored but drops out of the list. A newest-first cursor
    carries its own scope, so a cursor taken in one order starts the other from its top.

    Args:
        repositories: The request's repositories.
        context: The caller.
        session_id: The session.
        cursor: Where the previous page of the same order stopped.
        limit: The most stored activities to read.
        order: `oldest` first, the default, or `newest` first.

    Returns:
        The page and the cursor for the next one, `None` at the end.

    Raises:
        HTTPException: 404 when the session is invisible to the caller.
    """
    session = load_session(repositories, context, session_id)
    scope = f"agent-activities:{context.workspace_id}:{session_id}"
    if order == "newest":
        scope = f"{scope}:newest"
    page = repositories.agent_sessions.list_activities(
        context.workspace_id,
        session_id,
        limit=limit,
        start_key=resume_key(cursor, scope),
        newest_first=order == "newest",
    )
    rows = [as_activity(item) for item in page.items]
    visible = [row for row in rows if not row.ephemeral or row.activity_id == session.last_activity_id]
    return visible, encode_start_key(page.last_evaluated_key, scope=scope)

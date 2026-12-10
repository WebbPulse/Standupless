"""What a person's comment or issue write does to agent sessions, Linear's agent triggers.

A person mentioning an agent in a comment opens a session for that agent on the
issue, anchored to the comment's thread, or prompts the session the agent already
has open there. A person replying in a session's thread prompts it, and a reply
that is exactly `/stop` stops it. Mentioning an agent in the description, or
delegating the issue to one, opens a session with no thread.

Only a person's writes trigger anything. An agent's own comments, including the
ones its sessions post, and a workspace key's writes never do, so nothing an agent
says can loop back to it as a prompt.

The comment writes in `comment_writes` and the issue writes in `issue_writes` call
in here, so the REST routes, the MCP tools and email replies all trigger the same
way. Two functions are where sessions change: `open_triggered_session` opens one
and `prompt_session` records a person's prompt.
"""

from __future__ import annotations

import logging
from typing import Iterable, Optional

from fastapi import HTTPException

from app.common.agent_sessions import (
    AppendedActivity,
    OpenedSession,
    append_activity,
    caller_is_person,
    open_session,
)
from app.common.api.dependencies.authz import AuthzContext
from app.common.api.dependencies.repositories import Repositories
from app.common.db.dynamo.agent_sessions import ActivityContent, AgentActivitySignal, AgentSession
from app.common.db.dynamo.comments import Comment
from app.common.db.dynamo.issues import Issue
from app.common.db.dynamo.memberships import APP_ROLE

logger = logging.getLogger(__name__)

STOP_COMMAND = "/stop"
"""A reply whose whole body is this, ignoring case and surrounding space, stops the thread's session."""


def is_stop_command(body: str) -> bool:
    """Whether a reply asks the session's agent to stop.

    Args:
        body: The reply's body.

    Returns:
        Whether the body is the stop command alone.
    """
    return body.strip().lower() == STOP_COMMAND


def active_agents(repositories: Repositories, workspace_id: str, user_ids: Iterable[str]) -> list[str]:
    """The ones among some users who are active agents of the workspace, in the order given.

    Args:
        repositories: The request's repositories.
        workspace_id: The workspace.
        user_ids: The users, such as the people a body mentions.

    Returns:
        The agents' user ids, without repeats.
    """
    wanted = list(dict.fromkeys(user_ids))
    if not wanted:
        return []
    users = repositories.users.get_many(wanted)
    agents: list[str] = []
    for user_id in wanted:
        user = users.get(user_id)
        if user is None or not user.is_app:
            continue
        membership = repositories.memberships.get(workspace_id, user_id)
        if membership is None or membership.role != APP_ROLE or membership.is_suspended:
            continue
        agents.append(user_id)
    return agents


def open_triggered_session(
    repositories: Repositories,
    context: AuthzContext,
    issue_id: str,
    agent_id: str,
    *,
    source_comment_id: Optional[str] = None,
) -> Optional[OpenedSession]:
    """Open a session for an agent because a person reached it, or find the one it has open.

    A trigger never fails the write that fired it, so an agent that cannot take the
    session, such as one that cannot see the issue, is skipped.

    Args:
        repositories: The request's repositories.
        context: The person whose write fired the trigger, recorded as the session's creator.
        issue_id: The issue.
        agent_id: The agent.
        source_comment_id: The comment whose thread the session belongs to, if any.

    Returns:
        The session and whether this call created it, or `None` when the agent was skipped.
    """
    try:
        return open_session(repositories, context, issue_id, agent_id=agent_id, source_comment_id=source_comment_id)
    except HTTPException as exc:
        logger.info("agent session trigger skipped", extra={"agent_id": agent_id, "status": exc.status_code})
        return None


def prompt_session(
    repositories: Repositories,
    context: AuthzContext,
    session: AgentSession,
    comment: Comment,
    *,
    signal: Optional[AgentActivitySignal] = None,
) -> Optional[AppendedActivity]:
    """Record a person's comment as a prompt in a session, sending it back to its agent.

    Args:
        repositories: The request's repositories.
        context: The person who commented.
        session: The session.
        comment: The comment, which becomes the prompt's body and source.
        signal: `stop` to end the session rather than prompt it.

    Returns:
        The appended prompt, or `None` when the session could not take it.
    """
    try:
        return append_activity(
            repositories,
            context,
            session.session_id,
            content=ActivityContent(type="prompt", body=comment.body),
            signal=signal,
            source_comment_id=comment.comment_id,
        )
    except HTTPException as exc:
        logger.info("agent session prompt skipped", extra={"session_id": session.session_id, "status": exc.status_code})
        return None


def thread_sessions(repositories: Repositories, workspace_id: str, issue_id: str, root_id: str) -> list[AgentSession]:
    """The latest session of each agent whose thread is rooted at one comment, open or finished.

    Args:
        repositories: The request's repositories.
        workspace_id: The workspace.
        issue_id: The issue.
        root_id: The thread's root comment.

    Returns:
        One session per agent, the most recently opened.
    """
    latest: dict[str, AgentSession] = {}
    for session in repositories.agent_sessions.list_sessions(workspace_id, issue_id=issue_id):
        if session.source_comment_id == root_id:
            latest[session.agent_id] = session
    return list(latest.values())


def _reach_mentioned(
    repositories: Repositories, context: AuthzContext, comment: Comment, agent_ids: Iterable[str]
) -> None:
    """Open a session for each mentioned agent in the comment's thread, or prompt the one it has open.

    Args:
        repositories: The request's repositories.
        context: The person who commented.
        comment: The comment.
        agent_ids: The agents it mentions.
    """
    root_id = comment.parent_comment_id or comment.comment_id
    for agent_id in agent_ids:
        opened = open_triggered_session(repositories, context, comment.issue_id, agent_id, source_comment_id=root_id)
        if opened is not None and not opened.created:
            prompt_session(repositories, context, opened.session, comment)


def on_comment_created(repositories: Repositories, context: AuthzContext, comment: Comment) -> None:
    """Let the agents a person's new comment reaches react to it.

    A reply prompts every session rooted at its thread, or stops the open ones
    when it is `/stop`. Every other agent the comment mentions gets a session, or
    a prompt in the one it already has open on the issue.

    Args:
        repositories: The request's repositories.
        context: Who commented; nothing happens unless it is a person.
        comment: The stored comment.
    """
    if not caller_is_person(context):
        return
    reached: set[str] = set()
    if comment.parent_comment_id:
        stop = is_stop_command(comment.body)
        for session in thread_sessions(repositories, context.workspace_id, comment.issue_id, comment.parent_comment_id):
            reached.add(session.agent_id)
            if stop and not session.is_open:
                continue
            prompt_session(repositories, context, session, comment, signal="stop" if stop else None)
    mentioned = active_agents(repositories, context.workspace_id, comment.mentions)
    _reach_mentioned(repositories, context, comment, [agent_id for agent_id in mentioned if agent_id not in reached])


def on_comment_edited(repositories: Repositories, context: AuthzContext, before: Comment, after: Comment) -> None:
    """Let the agents a person's edit newly mentions react to the comment.

    Args:
        repositories: The request's repositories.
        context: Who edited; nothing happens unless it is a person.
        before: The comment as it was.
        after: The comment as stored now.
    """
    if not caller_is_person(context):
        return
    added = [user_id for user_id in after.mentions if user_id not in before.mentions]
    _reach_mentioned(repositories, context, after, active_agents(repositories, context.workspace_id, added))


def on_issue_written(repositories: Repositories, context: AuthzContext, before: Optional[Issue], after: Issue) -> None:
    """Open a session for each agent a person's issue write newly delegates to or mentions in the description.

    Assigning the issue does nothing; only the delegate and description mentions reach agents.

    Args:
        repositories: The request's repositories.
        context: Who wrote; nothing happens unless it is a person.
        before: The issue as it was, `None` for a new issue.
        after: The issue as stored now.
    """
    if not caller_is_person(context):
        return
    candidates: list[str] = []
    if after.delegate_id and (before is None or before.delegate_id != after.delegate_id):
        candidates.append(after.delegate_id)
    earlier = set(before.mentioned_user_ids) if before is not None else set()
    candidates.extend(user_id for user_id in after.mentioned_user_ids if user_id not in earlier)
    for agent_id in active_agents(repositories, context.workspace_id, candidates):
        open_triggered_session(repositories, context, after.issue_id, agent_id)

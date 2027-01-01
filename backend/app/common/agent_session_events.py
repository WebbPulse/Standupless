"""The `AgentSessionEvent` an agent is sent when a session is opened for it or a person prompts it.

This is Linear's agent webhook. A session opened for an agent by anyone but the
agent itself is a `created` event, and a person's prompt recorded in a session is
a `prompted` event; nothing an agent records about its own work sends anything,
so an agent never hears its own voice back.

The event is described here, inside the request that caused it, because the
request already holds the issue, the comment and the caller, and then queued as
one job on the webhook dispatch queue. The integrations dispatch consumer finds
the agent's webhook, and when one is configured and enabled it is delivered
through the same signed, logged and retried path as every outbound webhook.
Queueing never fails the write that caused it.

The body is camelCase, like every outbound webhook and like Linear's:

- `type` is `AgentSessionEvent` and `action` is `created` or `prompted`.
- `createdAt` is when the event happened and `workspaceId` and `appUserId` name
  the workspace and the agent.
- `agentSession` carries `id`, `issueId`, `agentId`, `creatorId`, `state`,
  `sourceCommentId`, `url`, `createdAt` and `updatedAt`, with `issue` (`id`,
  `identifier`, `title`, `url`) and `comment` (`id`, `body`, `authorId`,
  `authorName`): on `created` the comment that opened the session, such as the
  one mentioning the agent, and on `prompted` the first comment of the session's
  thread; null for a session no comment started.
- `agentActivity`, on `prompted` only, carries `id`, `content` (`type` and
  `body`), `signal` (`stop` or null), `sourceCommentId` and `createdAt`.
- `promptContext`, on `created` only, is the issue and the starting comment as
  plain text, enough for an agent to begin without reading anything back.
- `actor` is who caused the event: `id`, `name` and `kind` (`user` or `app`).

The delivery adds `webhookId`, `webhookDeliveryId` and `webhookTimestamp`.
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Literal, Optional, TypedDict

from webbpulse.events import EventEnvelope, enqueue

from app.common.api.dependencies.authz import AuthzContext
from app.common.api.dependencies.repositories import Repositories
from app.common.core.config import settings
from app.common.db.dynamo.agent_sessions import AgentActivity, AgentActivitySignal, AgentActivityType, AgentSession
from app.common.db.dynamo.comments import Comment
from app.common.db.dynamo.issues import Issue
from app.common.issue_keys import display_key
from app.common.readable_ids import workspace_web_base

_log = logging.getLogger(__name__)

AGENT_SESSION_EVENT_JOB = "agent_session.event"
"""The dispatch job kind carrying one described event to the agent's webhook."""

EVENT_TYPE = "AgentSessionEvent"
"""The `type` of every body, and the `X-Webhook-Event` header it is delivered under."""

TEXT_LIMIT = 8_000
"""The most characters of any one text field, so the whole event fits one queue message."""

AgentSessionAction = Literal["created", "prompted"]

ActorKind = Literal["user", "app"]


class IssueRef(TypedDict):
    """The issue a session is on."""

    id: str
    identifier: str
    title: str
    url: str


class CommentRef(TypedDict):
    """The comment that started a session's thread."""

    id: str
    body: str
    authorId: str
    authorName: str


class SessionData(TypedDict):
    """The session an event is about."""

    id: str
    issueId: str
    agentId: str
    creatorId: str
    state: str
    sourceCommentId: Optional[str]
    url: str
    createdAt: str
    updatedAt: str
    issue: IssueRef
    comment: Optional[CommentRef]


class ActivityContentData(TypedDict):
    """What a prompt says."""

    type: AgentActivityType
    body: Optional[str]


class ActivityData(TypedDict):
    """The prompt a `prompted` event delivers."""

    id: str
    content: ActivityContentData
    signal: Optional[AgentActivitySignal]
    sourceCommentId: Optional[str]
    createdAt: str


class ActorData(TypedDict):
    """Who caused an event."""

    id: str
    name: str
    kind: ActorKind


class _EventBase(TypedDict):
    """The fields every event carries."""

    type: str
    action: AgentSessionAction
    createdAt: str
    workspaceId: str
    appUserId: str
    agentSession: SessionData
    actor: ActorData


class AgentSessionEvent(_EventBase, total=False):
    """One event as queued, before the delivery adds its webhook fields."""

    agentActivity: ActivityData
    promptContext: str


type Enqueue = Callable[..., Any]


def _bounded(text: str) -> str:
    """A text cut to `TEXT_LIMIT` characters.

    Args:
        text: The text.

    Returns:
        The text, at most `TEXT_LIMIT` characters long.
    """
    return text[:TEXT_LIMIT]


def _actor(repositories: Repositories, user_id: str) -> ActorData:
    """Who a user is, as an event names them.

    Args:
        repositories: The request's repositories.
        user_id: The user.

    Returns:
        Their id, name and kind; a user with no row is named by their id.
    """
    user = repositories.users.get(user_id)
    if user is None:
        return ActorData(id=user_id, name=user_id, kind="user")
    return ActorData(
        id=user_id,
        name=user.full_name or user.display_name or user_id,
        kind="app" if user.is_app else "user",
    )


def _issue_ref(repositories: Repositories, issue: Issue) -> IssueRef:
    """The issue as an event carries it, linked to its page in the web app.

    Args:
        repositories: The request's repositories.
        issue: The issue.

    Returns:
        Its id, identifier under the team's current prefix, title and URL.
    """
    workspace = repositories.workspaces.get(issue.workspace_id)
    identifier = display_key(repositories.teams, issue.workspace_id, issue.team_id, issue.key)
    url = f"{workspace_web_base(workspace.slug)}/issues/{identifier}" if workspace is not None else ""
    return IssueRef(id=issue.issue_id, identifier=identifier, title=_bounded(issue.title), url=url)


def _comment_ref(repositories: Repositories, comment: Comment) -> CommentRef:
    """A comment as an event carries it.

    Args:
        repositories: The request's repositories.
        comment: The comment.

    Returns:
        Its id, body, and author's id and name.
    """
    return CommentRef(
        id=comment.comment_id,
        body=_bounded(comment.body),
        authorId=comment.author_id,
        authorName=_actor(repositories, comment.author_id)["name"],
    )


def _session_data(
    repositories: Repositories, session: AgentSession, issue: Issue, comment: Optional[Comment] = None
) -> SessionData:
    """A session as an event carries it, with its issue and the comment that reached the agent.

    Args:
        repositories: The request's repositories.
        session: The session.
        issue: Its issue.
        comment: The comment that opened the session; the first comment of its thread when left out.

    Returns:
        The session's fields.
    """
    issue_ref = _issue_ref(repositories, issue)
    source = comment
    if source is None and session.source_comment_id is not None:
        source = repositories.comments.get(session.workspace_id, session.issue_id, session.source_comment_id)
    return SessionData(
        id=session.session_id,
        issueId=session.issue_id,
        agentId=session.agent_id,
        creatorId=session.creator_id,
        state=session.state,
        sourceCommentId=session.source_comment_id,
        url=issue_ref["url"],
        createdAt=session.created_at.isoformat(),
        updatedAt=session.updated_at.isoformat(),
        issue=issue_ref,
        comment=_comment_ref(repositories, source) if source is not None else None,
    )


def prompt_context(issue: Issue, data: SessionData) -> str:
    """The issue and the comment that started the session as plain text, for the agent to start from.

    Args:
        issue: The issue.
        data: The session as the event carries it.

    Returns:
        The identifier and title, the description when there is one, and the starting comment when there is one.
    """
    parts = [f"{data['issue']['identifier']}: {data['issue']['title']}"]
    if issue.body:
        parts.append(_bounded(issue.body))
    comment = data["comment"]
    if comment is not None:
        parts.append(f"{comment['authorName']}: {comment['body']}")
    return "\n\n".join(parts)


def created_event(
    repositories: Repositories,
    context: AuthzContext,
    session: AgentSession,
    issue: Issue,
    comment: Optional[Comment] = None,
) -> AgentSessionEvent:
    """The `created` event for a session someone opened for an agent.

    Args:
        repositories: The request's repositories.
        context: Who opened it.
        session: The new session.
        issue: Its issue.
        comment: The comment that opened it, such as the one mentioning the agent, if any.

    Returns:
        The event.
    """
    data = _session_data(repositories, session, issue, comment)
    return AgentSessionEvent(
        type=EVENT_TYPE,
        action="created",
        createdAt=session.created_at.isoformat(),
        workspaceId=session.workspace_id,
        appUserId=session.agent_id,
        agentSession=data,
        actor=_actor(repositories, context.user_id),
        promptContext=prompt_context(issue, data),
    )


def prompted_event(
    repositories: Repositories, context: AuthzContext, session: AgentSession, activity: AgentActivity, issue: Issue
) -> AgentSessionEvent:
    """The `prompted` event for a person's prompt in a session.

    Args:
        repositories: The request's repositories.
        context: Who prompted.
        session: The session after the prompt.
        activity: The prompt.
        issue: The session's issue.

    Returns:
        The event.
    """
    body = activity.content.body
    return AgentSessionEvent(
        type=EVENT_TYPE,
        action="prompted",
        createdAt=activity.created_at.isoformat(),
        workspaceId=session.workspace_id,
        appUserId=session.agent_id,
        agentSession=_session_data(repositories, session, issue),
        actor=_actor(repositories, context.user_id),
        agentActivity=ActivityData(
            id=activity.activity_id,
            content=ActivityContentData(type=activity.content.type, body=_bounded(body) if body is not None else None),
            signal=activity.signal,
            sourceCommentId=activity.source_comment_id,
            createdAt=activity.created_at.isoformat(),
        ),
    )


def queue_event(event: AgentSessionEvent, *, seed: str, send: Optional[Enqueue] = None) -> bool:
    """Queue one event for delivery to its agent's webhook.

    Args:
        event: The event.
        seed: What names this event uniquely, so a redelivered job logs one delivery.
        send: The enqueue function, the library's by default.

    Returns:
        Whether a job was queued; never raises, so the write that caused it stands.
    """
    if not settings.WEBHOOK_DISPATCH_QUEUE_URL:
        return False
    workspace_id = event["workspaceId"]
    payload: dict[str, Any] = {
        "kind": AGENT_SESSION_EVENT_JOB,
        "workspace_id": workspace_id,
        "agent_id": event["appUserId"],
        "seed": seed,
        "event": dict(event),
    }
    try:
        (send or enqueue)(
            settings.WEBHOOK_DISPATCH_QUEUE_URL,
            EventEnvelope(name=AGENT_SESSION_EVENT_JOB, payload=payload, scope=workspace_id),
        )
    except Exception:
        _log.exception(
            "Could not queue an agent session event.",
            extra={"event": "agent_sessions.webhook.queue_failed", "workspace_id": workspace_id, "seed": seed},
        )
        return False
    return True


def emit_created(
    repositories: Repositories,
    context: AuthzContext,
    session: AgentSession,
    issue: Issue,
    comment: Optional[Comment] = None,
) -> bool:
    """Tell an agent a session was opened for it, unless the agent opened it itself.

    Args:
        repositories: The request's repositories.
        context: Who opened the session.
        session: The new session.
        issue: Its issue.
        comment: The comment that opened it, if any.

    Returns:
        Whether an event was queued; describing or queueing it never raises.
    """
    if context.user_id == session.agent_id:
        return False
    try:
        event = created_event(repositories, context, session, issue, comment)
    except Exception:
        _log.exception(
            "Could not describe an agent session event.",
            extra={"event": "agent_sessions.webhook.describe_failed", "agent_session_id": session.session_id},
        )
        return False
    return queue_event(event, seed=f"{session.session_id}#created")


def emit_prompted(
    repositories: Repositories, context: AuthzContext, session: AgentSession, activity: AgentActivity
) -> bool:
    """Send a person's prompt to the session's agent; an agent's own activity sends nothing.

    Args:
        repositories: The request's repositories.
        context: Who recorded the activity.
        session: The session after it.
        activity: The activity.

    Returns:
        Whether an event was queued; describing or queueing it never raises.
    """
    if activity.content.type != "prompt" or activity.actor_kind != "user":
        return False
    try:
        issue = repositories.issues.get(session.workspace_id, session.issue_id)
        if issue is None:
            return False
        event = prompted_event(repositories, context, session, activity, issue)
    except Exception:
        _log.exception(
            "Could not describe an agent session event.",
            extra={"event": "agent_sessions.webhook.describe_failed", "agent_session_id": session.session_id},
        )
        return False
    return queue_event(event, seed=f"{session.session_id}#{activity.activity_id}")

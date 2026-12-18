"""Agent session routes: open and list them on an issue, read, plan and record activity by id.

The rules live in `app.common.agent_sessions`, so these routes only parse, call
and render. Opening a session for an agent that already has one open on the issue
answers that session with a 200 rather than a 201.
"""

from __future__ import annotations

from typing import Annotated, Optional

from fastapi import APIRouter, Depends, Path, Query, Response, status
from webbpulse.http import CursorPage

from app.common.agent_sessions import (
    ActivityOrder,
    activity_page,
    append_activity,
    list_issue_sessions,
    load_session,
    open_session,
    session_page,
    update_session,
)
from app.common.api.dependencies.authz import AuthzContext, Capability, require
from app.common.api.dependencies.repositories import Repositories, get_repositories
from app.common.api.schemas.agent_sessions import (
    DEFAULT_LIMIT,
    MAX_LIMIT,
    AgentActivityCreate,
    AgentActivityListRead,
    AgentActivityRead,
    AgentSessionCreate,
    AgentSessionIssueListRead,
    AgentSessionListRead,
    AgentSessionRead,
    AgentSessionUpdate,
)
from app.common.db.dynamo.agent_sessions import AgentSessionState

router = APIRouter()


@router.get("/{workspace_id}/issues/{issue_id}/agent-sessions", response_model=AgentSessionIssueListRead)
def list_agent_sessions_for_issue(
    issue_id: Annotated[str, Path(min_length=1)],
    context: Annotated[AuthzContext, Depends(require(Capability.WORKSPACE_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> AgentSessionIssueListRead:
    """Every agent session on an issue, oldest first.

    Args:
        issue_id: The issue.
        context: The caller.
        repositories: The request's repositories.

    Returns:
        The sessions.
    """
    rows = list_issue_sessions(repositories, context, issue_id)
    return AgentSessionIssueListRead(items=[AgentSessionRead.from_row(row) for row in rows])


@router.post(
    "/{workspace_id}/issues/{issue_id}/agent-sessions",
    response_model=AgentSessionRead,
    status_code=status.HTTP_201_CREATED,
    responses={status.HTTP_200_OK: {"model": AgentSessionRead, "description": "The agent's open session"}},
)
def create_agent_session(
    payload: AgentSessionCreate,
    response: Response,
    issue_id: Annotated[str, Path(min_length=1)],
    context: Annotated[AuthzContext, Depends(require(Capability.WORKSPACE_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> AgentSessionRead:
    """Open an agent session on an issue, or answer the one the agent already has open.

    Args:
        payload: The agent and the comment that started the session.
        response: The response, whose status drops to 200 for an existing session.
        issue_id: The issue.
        context: The caller.
        repositories: The request's repositories.

    Returns:
        The session.
    """
    opened = open_session(
        repositories,
        context,
        issue_id,
        agent_id=payload.agent_id,
        source_comment_id=payload.source_comment_id,
    )
    if not opened.created:
        response.status_code = status.HTTP_200_OK
    return AgentSessionRead.from_row(opened.session)


@router.get("/{workspace_id}/agent-sessions", response_model=AgentSessionListRead)
def list_agent_sessions(
    context: Annotated[AuthzContext, Depends(require(Capability.WORKSPACE_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
    agent_id: Annotated[Optional[str], Query(min_length=1)] = None,
    state: Annotated[Optional[AgentSessionState], Query()] = None,
    issue_id: Annotated[Optional[str], Query(min_length=1)] = None,
    cursor: Annotated[Optional[str], Query()] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
) -> CursorPage[AgentSessionRead]:
    """One page of the workspace's agent sessions, most recently updated first.

    Args:
        context: The caller.
        repositories: The request's repositories.
        agent_id: Only this agent's sessions.
        state: Only sessions in this state.
        issue_id: Only this issue's sessions.
        cursor: Where the previous page stopped.
        limit: The most sessions to return.

    Returns:
        The page.
    """
    rows, next_cursor = session_page(
        repositories,
        context,
        agent_id=agent_id,
        state=state,
        issue_id=issue_id,
        cursor=cursor,
        limit=limit,
    )
    return AgentSessionListRead(items=[AgentSessionRead.from_row(row) for row in rows], next_cursor=next_cursor)


@router.get("/{workspace_id}/agent-sessions/{session_id}", response_model=AgentSessionRead)
def get_agent_session(
    session_id: Annotated[str, Path(min_length=1)],
    context: Annotated[AuthzContext, Depends(require(Capability.WORKSPACE_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> AgentSessionRead:
    """One agent session.

    Args:
        session_id: The session.
        context: The caller.
        repositories: The request's repositories.

    Returns:
        The session.
    """
    return AgentSessionRead.from_row(load_session(repositories, context, session_id))


@router.patch("/{workspace_id}/agent-sessions/{session_id}", response_model=AgentSessionRead)
def update_agent_session(
    payload: AgentSessionUpdate,
    session_id: Annotated[str, Path(min_length=1)],
    context: Annotated[AuthzContext, Depends(require(Capability.WORKSPACE_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> AgentSessionRead:
    """Replace a session's plan or external links; only the session's agent may.

    Args:
        payload: The plan and links to set.
        session_id: The session.
        context: The caller.
        repositories: The request's repositories.

    Returns:
        The updated session.
    """
    session = update_session(
        repositories,
        context,
        session_id,
        plan=payload.plan,
        external_urls=payload.external_urls,
    )
    return AgentSessionRead.from_row(session)


@router.get("/{workspace_id}/agent-sessions/{session_id}/activities", response_model=AgentActivityListRead)
def list_agent_activities(
    session_id: Annotated[str, Path(min_length=1)],
    context: Annotated[AuthzContext, Depends(require(Capability.WORKSPACE_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
    cursor: Annotated[Optional[str], Query()] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
    order: Annotated[ActivityOrder, Query()] = "oldest",
) -> CursorPage[AgentActivityRead]:
    """One page of a session's activities, oldest first unless the newest are asked for.

    Args:
        session_id: The session.
        context: The caller.
        repositories: The request's repositories.
        cursor: Where the previous page of the same order stopped.
        limit: The most activities to read.
        order: `oldest` first, the default, or `newest` first.

    Returns:
        The page.
    """
    rows, next_cursor = activity_page(repositories, context, session_id, cursor=cursor, limit=limit, order=order)
    return AgentActivityListRead(items=[AgentActivityRead.from_row(row) for row in rows], next_cursor=next_cursor)


@router.post(
    "/{workspace_id}/agent-sessions/{session_id}/activities",
    response_model=AgentActivityRead,
    status_code=status.HTTP_201_CREATED,
)
def create_agent_activity(
    payload: AgentActivityCreate,
    session_id: Annotated[str, Path(min_length=1)],
    context: Annotated[AuthzContext, Depends(require(Capability.WORKSPACE_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> AgentActivityRead:
    """Record an activity in a session, moving the session to the state it leaves it in.

    Args:
        payload: The activity.
        session_id: The session.
        context: The caller.
        repositories: The request's repositories.

    Returns:
        The stored activity.
    """
    appended = append_activity(
        repositories,
        context,
        session_id,
        content=payload.content,
        signal=payload.signal,
        ephemeral=payload.ephemeral,
    )
    return AgentActivityRead.from_row(appended.activity)

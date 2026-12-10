"""Request and response schemas for agent sessions and their activities.

The shapes follow Linear's `AgentSession` and `AgentActivity`, snake_cased, so a
tracker adapter maps one onto the other field for field. They live in `common`
because the REST routes, and later the MCP tools and the webhooks, render the same
session the same way.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field, model_validator
from webbpulse.http import cursor_page

from app.common.db.dynamo.agent_sessions import (
    EXTERNAL_URLS_MAX,
    PLAN_MAX_STEPS,
    ActivityActorKind,
    ActivityContent,
    AgentActivity,
    AgentActivitySignal,
    AgentSession,
    AgentSessionState,
    ExternalUrl,
    PlanStep,
    activity_rule_violation,
)

DEFAULT_LIMIT = 50

MAX_LIMIT = 100


class AgentSessionRead(BaseModel):
    """One agent session as every surface renders it."""

    id: str
    workspace_id: str
    issue_id: str
    agent_id: str
    creator_id: str
    source_comment_id: Optional[str] = None
    state: AgentSessionState
    plan: list[PlanStep]
    external_urls: list[ExternalUrl]
    created_at: datetime
    updated_at: datetime
    started_at: Optional[datetime] = None
    ended_at: Optional[datetime] = None

    @classmethod
    def from_row(cls, row: AgentSession) -> AgentSessionRead:
        """Render a stored session.

        Args:
            row: The stored session.

        Returns:
            The response shape.
        """
        return cls(
            id=row.session_id,
            workspace_id=row.workspace_id,
            issue_id=row.issue_id,
            agent_id=row.agent_id,
            creator_id=row.creator_id,
            source_comment_id=row.source_comment_id,
            state=row.state,
            plan=list(row.plan),
            external_urls=list(row.external_urls),
            created_at=row.created_at,
            updated_at=row.updated_at,
            started_at=row.started_at,
            ended_at=row.ended_at,
        )


class AgentSessionIssueListRead(BaseModel):
    """Every session on one issue, oldest first."""

    items: list[AgentSessionRead]


AgentSessionListRead = cursor_page(AgentSessionRead, "items", model_name="AgentSessionListRead")


class AgentSessionCreate(BaseModel):
    """The body `POST /issues/{issue_id}/agent-sessions` takes.

    An agent key may leave `agent_id` out, which names the caller. A person names the agent.
    """

    agent_id: Optional[str] = Field(default=None, min_length=1)
    source_comment_id: Optional[str] = Field(default=None, min_length=1)


class AgentSessionUpdate(BaseModel):
    """The body `PATCH /agent-sessions/{session_id}` takes; a field left out is kept."""

    plan: Optional[list[PlanStep]] = Field(default=None, max_length=PLAN_MAX_STEPS)
    external_urls: Optional[list[ExternalUrl]] = Field(default=None, max_length=EXTERNAL_URLS_MAX)


class AgentActivityRead(BaseModel):
    """One session activity as every surface renders it."""

    id: str
    session_id: str
    issue_id: str
    author_id: str
    actor_kind: ActivityActorKind
    content: ActivityContent
    signal: Optional[AgentActivitySignal] = None
    ephemeral: bool
    source_comment_id: Optional[str] = None
    created_at: datetime

    @classmethod
    def from_row(cls, row: AgentActivity) -> AgentActivityRead:
        """Render a stored activity.

        Args:
            row: The stored activity.

        Returns:
            The response shape.
        """
        return cls(
            id=row.activity_id,
            session_id=row.session_id,
            issue_id=row.issue_id,
            author_id=row.author_id,
            actor_kind=row.actor_kind,
            content=row.content,
            signal=row.signal,
            ephemeral=row.ephemeral,
            source_comment_id=row.source_comment_id,
            created_at=row.created_at,
        )


AgentActivityListRead = cursor_page(AgentActivityRead, "items", model_name="AgentActivityListRead")


class AgentActivityCreate(BaseModel):
    """The body `POST /agent-sessions/{session_id}/activities` takes.

    A signal fits only some types: `stop` and `continue` a prompt, `auth` and
    `select` an elicitation. Only a thought or an action may be ephemeral.
    """

    content: ActivityContent
    signal: Optional[AgentActivitySignal] = None
    ephemeral: bool = False

    @model_validator(mode="after")
    def check_signal(self) -> AgentActivityCreate:
        """Refuse a signal or an ephemeral flag the content type cannot carry.

        Returns:
            The body unchanged.

        Raises:
            ValueError: When the signal or the flag does not fit the type.
        """
        violation = activity_rule_violation(self.content.type, self.signal, self.ephemeral)
        if violation is not None:
            raise ValueError(violation)
        return self

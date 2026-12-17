"""Agent sessions and their activities, stored in the `attachments` table under pseudo issues.

A session is one agent's run of work on one issue, the way Linear's `AgentSession`
is, and its activities are what the agent thought, did, asked and answered, and
what people prompted it with. Both live in the `attachments` table because that is
the table the discussion domain writes and it carries no stream, so nothing that
reacts to comments or issues reads these rows by mistake. They sit under partitions
no issue id can produce, the way the storage counter does:

- `<workspace_id>#agent-sessions` holds every session of the workspace, keyed by
  its ULID, so a session is one `GetItem` from its id alone and the workspace list
  is one query.
- `<workspace_id>#agent-session#<session_id>` holds one session's activities,
  keyed by ULID, so they read oldest first and a page is a plain query.
- `<workspace_id>#agent-session-guards` holds one row per agent and issue naming
  the session that agent last opened there. Opening a session claims that row
  with a conditional put, so two triggers racing for the same agent and issue
  cannot both open one.

An issue's sessions are the workspace partition filtered on `issue_id`. That reads
every session of the workspace, which is fine at today's volume; a sparse index
keyed per issue is the move when it is not.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Iterable, Literal, Mapping, Optional

from boto3.dynamodb.conditions import Attr, Key
from pydantic import BaseModel, Field, model_validator
from webbpulse.dynamodb import ConditionFailed, Page, Repository, new_ulid

from app.common.db.dynamo.attachments import ws_issue
from app.common.db.dynamo.base import as_item, build_repository, delete_partition, utc_now
from app.common.db.dynamo.tables import ATTACHMENTS

AgentSessionState = Literal["pending", "active", "awaiting_input", "error", "complete"]

AGENT_SESSION_STATES: tuple[AgentSessionState, ...] = ("pending", "active", "awaiting_input", "error", "complete")

CLOSED_STATES: frozenset[AgentSessionState] = frozenset({"complete", "error"})
"""The states a session is finished in; any other state counts as open."""

AgentActivityType = Literal["thought", "action", "elicitation", "response", "error", "prompt"]

AGENT_ACTIVITY_TYPES: tuple[AgentActivityType, ...] = (
    "thought",
    "action",
    "elicitation",
    "response",
    "error",
    "prompt",
)

AGENT_AUTHORED_TYPES: frozenset[AgentActivityType] = frozenset(
    {"thought", "action", "elicitation", "response", "error"}
)
"""The activity types only the session's agent writes; `prompt` is the one people write."""

EPHEMERAL_TYPES: frozenset[AgentActivityType] = frozenset({"thought", "action"})
"""The activity types that may be ephemeral, replaced by whatever the session records next."""

AgentActivitySignal = Literal["stop", "auth", "select", "continue"]

SIGNALS_BY_TYPE: Mapping[AgentActivityType, frozenset[AgentActivitySignal]] = {
    "prompt": frozenset({"stop", "continue"}),
    "elicitation": frozenset({"auth", "select"}),
}
"""Which signals each activity type may carry; a type absent here carries none."""

ActivityActorKind = Literal["app", "user"]

PlanStepStatus = Literal["pending", "in_progress", "completed", "canceled"]

SESSIONS_PARTITION = "agent-sessions"
"""The pseudo issue id every session of a workspace sits under, never a ULID."""

ACTIVITY_PARTITION_PREFIX = "agent-session#"
"""The pseudo issue id prefix one session's activities sit under."""

GUARDS_PARTITION = "agent-session-guards"
"""The pseudo issue id the one-open-session-per-agent-and-issue guard rows sit under."""

PARTITION_KEY = "ws_issue"

SORT_KEY = "attachment_id"

BODY_MAX_LENGTH = 65536

FIELD_MAX_LENGTH = 4096

PLAN_MAX_STEPS = 100

EXTERNAL_URLS_MAX = 20

SESSION_SCAN_MAX = 10000
"""The most sessions one workspace read walks, so a filter cannot read without bound."""


def new_agent_session_id() -> str:
    """A fresh session id, a ULID so the workspace partition reads in creation order.

    Returns:
        The new id.
    """
    return new_ulid()


def new_agent_activity_id() -> str:
    """A fresh activity id, a ULID so a session's activities read in the order they were recorded.

    Returns:
        The new id.
    """
    return new_ulid()


def sessions_partition(workspace_id: str) -> str:
    """The partition key every session of one workspace is stored under.

    Args:
        workspace_id: The workspace.

    Returns:
        The partition key.
    """
    return ws_issue(workspace_id, SESSIONS_PARTITION)


def activities_partition(workspace_id: str, session_id: str) -> str:
    """The partition key one session's activities are stored under.

    Args:
        workspace_id: The workspace.
        session_id: The session.

    Returns:
        The partition key.
    """
    return ws_issue(workspace_id, f"{ACTIVITY_PARTITION_PREFIX}{session_id}")


def guards_partition(workspace_id: str) -> str:
    """The partition key every session guard of one workspace is stored under.

    Args:
        workspace_id: The workspace.

    Returns:
        The partition key.
    """
    return ws_issue(workspace_id, GUARDS_PARTITION)


def _guard_key(workspace_id: str, agent_id: str, issue_id: str) -> dict[str, str]:
    """The primary key of the guard row for one agent on one issue.

    Args:
        workspace_id: The workspace.
        agent_id: The agent.
        issue_id: The issue.

    Returns:
        The key.
    """
    return {PARTITION_KEY: guards_partition(workspace_id), SORT_KEY: f"{agent_id}#{issue_id}"}


class PlanStep(BaseModel):
    """One step of the plan an agent shows for its session, as Linear's plan items are."""

    content: str = Field(min_length=1, max_length=FIELD_MAX_LENGTH)
    status: PlanStepStatus


class ExternalUrl(BaseModel):
    """A link the agent offers out of its session, such as its own run page or a pull request."""

    label: str = Field(min_length=1, max_length=200)
    url: str = Field(min_length=1, max_length=2048)


class ActivityContent(BaseModel):
    """What one activity says, Linear's `AgentActivityContent`.

    Every type but `action` carries a `body`. An `action` carries the `action` it
    took and its `parameter`, and a `result` once it has one.
    """

    type: AgentActivityType
    body: Optional[str] = Field(default=None, max_length=BODY_MAX_LENGTH)
    action: Optional[str] = Field(default=None, max_length=FIELD_MAX_LENGTH)
    parameter: Optional[str] = Field(default=None, max_length=BODY_MAX_LENGTH)
    result: Optional[str] = Field(default=None, max_length=BODY_MAX_LENGTH)

    @model_validator(mode="after")
    def check_fields(self) -> ActivityContent:
        """Hold each type to the fields it needs and refuse the ones it cannot carry.

        Returns:
            The content unchanged.

        Raises:
            ValueError: When a required field is missing or blank, or a field the type does not carry is set.
        """
        if self.type == "action":
            if not (self.action or "").strip():
                raise ValueError("An action activity needs an action")
            if self.parameter is None:
                raise ValueError("An action activity needs a parameter")
            if self.body is not None:
                raise ValueError("An action activity carries no body")
            return self
        if not (self.body or "").strip():
            raise ValueError(f"A {self.type} activity needs a body")
        if self.action is not None or self.parameter is not None or self.result is not None:
            raise ValueError(f"A {self.type} activity carries only a body")
        return self


def activity_rule_violation(
    content_type: AgentActivityType, signal: Optional[AgentActivitySignal], ephemeral: bool
) -> Optional[str]:
    """Why a signal or the ephemeral flag does not fit an activity type, or `None` when it does.

    Args:
        content_type: The activity's type.
        signal: The signal it carries, if any.
        ephemeral: Whether it is ephemeral.

    Returns:
        A message naming the violation, or `None`.
    """
    if signal is not None and signal not in SIGNALS_BY_TYPE.get(content_type, frozenset()):
        return f"A {content_type} activity cannot carry the {signal} signal"
    if ephemeral and content_type not in EPHEMERAL_TYPES:
        return f"A {content_type} activity cannot be ephemeral"
    return None


class AgentSession(BaseModel):
    """One agent's session on one issue, with the state its activities have left it in."""

    session_id: str = Field(default_factory=new_agent_session_id)
    workspace_id: str
    issue_id: str
    agent_id: str
    creator_id: str
    source_comment_id: Optional[str] = None
    state: AgentSessionState = "pending"
    plan: list[PlanStep] = Field(default_factory=list)
    external_urls: list[ExternalUrl] = Field(default_factory=list)
    last_activity_id: Optional[str] = None
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)
    started_at: Optional[datetime] = None
    ended_at: Optional[datetime] = None

    @property
    def is_open(self) -> bool:
        """Whether the session is still running or waiting, rather than complete or errored."""
        return self.state not in CLOSED_STATES


class AgentActivity(BaseModel):
    """One entry in a session: something the agent did or said, or a person's prompt."""

    activity_id: str = Field(default_factory=new_agent_activity_id)
    session_id: str
    workspace_id: str
    issue_id: str
    author_id: str
    actor_kind: ActivityActorKind
    content: ActivityContent
    signal: Optional[AgentActivitySignal] = None
    ephemeral: bool = False
    source_comment_id: Optional[str] = None
    created_at: datetime = Field(default_factory=utc_now)


def as_session(item: Mapping[str, Any]) -> AgentSession:
    """One stored item as an `AgentSession`, its key attributes dropped.

    Args:
        item: The stored item.

    Returns:
        The session.
    """
    return AgentSession.model_validate(dict(item))


def as_activity(item: Mapping[str, Any]) -> AgentActivity:
    """One stored item as an `AgentActivity`, its key attributes dropped.

    Args:
        item: The stored item.

    Returns:
        The activity.
    """
    return AgentActivity.model_validate(dict(item))


def _session_key(workspace_id: str, session_id: str) -> dict[str, str]:
    """The primary key of one session row.

    Args:
        workspace_id: The workspace.
        session_id: The session.

    Returns:
        The key.
    """
    return {PARTITION_KEY: sessions_partition(workspace_id), SORT_KEY: session_id}


def _stored(value: Any) -> Any:
    """A model value in its stored JSON shape.

    Args:
        value: A datetime, a list of models, or a plain value.

    Returns:
        The value as it is written to the table.
    """
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, list):
        return [entry.model_dump(mode="json") if isinstance(entry, BaseModel) else entry for entry in value]
    return value


class AgentSessionRepository:
    """Reads and writes agent sessions and their activities, every method workspace first."""

    def __init__(self, repository: Repository | None = None) -> None:
        """Take an injected package repository, or build the `attachments` table's own.

        Args:
            repository: An injected package repository, for a read-only bundle or a test.
        """
        self._repository = build_repository(ATTACHMENTS, repository)

    def create_session(self, session: AgentSession) -> AgentSession:
        """Store a new session.

        Args:
            session: The session to store.

        Returns:
            The stored session.

        Raises:
            ConditionFailed: When the id is already taken.
        """
        self._repository.put(
            as_item(session, **_session_key(session.workspace_id, session.session_id)),
            condition=Attr(SORT_KEY).not_exists(),
        )
        return session

    def delete_session(self, workspace_id: str, session_id: str) -> None:
        """Remove one session row, for a session that lost the race to open.

        Args:
            workspace_id: The workspace.
            session_id: The session.
        """
        self._repository.delete(_session_key(workspace_id, session_id))

    def guarded_session_id(self, workspace_id: str, agent_id: str, issue_id: str) -> Optional[str]:
        """The session an agent last opened on an issue, read consistently, or `None`.

        Args:
            workspace_id: The workspace.
            agent_id: The agent.
            issue_id: The issue.

        Returns:
            The session id the guard names, or `None` when there is no guard.
        """
        item = self._repository.get(_guard_key(workspace_id, agent_id, issue_id), consistent=True)
        if item is None:
            return None
        session_id = item.get("session_id")
        return session_id if isinstance(session_id, str) else None

    def claim_guard(
        self, workspace_id: str, agent_id: str, issue_id: str, session_id: str, *, replacing: Optional[str]
    ) -> bool:
        """Point the agent's guard on an issue at a new session, if it still names what the caller read.

        Args:
            workspace_id: The workspace.
            agent_id: The agent.
            issue_id: The issue.
            session_id: The new session.
            replacing: The finished session the caller saw in the guard, or `None` when it saw no guard.

        Returns:
            Whether the claim held; `False` when another open got there first.
        """
        condition = Attr(SORT_KEY).not_exists() if replacing is None else Attr("session_id").eq(replacing)
        try:
            self._repository.put(
                {
                    **_guard_key(workspace_id, agent_id, issue_id),
                    "session_id": session_id,
                    "agent_id": agent_id,
                    "issue_id": issue_id,
                },
                condition=condition,
            )
        except ConditionFailed:
            return False
        return True

    def get_session(self, workspace_id: str, session_id: str) -> Optional[AgentSession]:
        """One session of this workspace, read consistently, or `None`.

        Args:
            workspace_id: The workspace.
            session_id: The session.

        Returns:
            The session, or `None` when there is none.
        """
        if not workspace_id or not session_id:
            return None
        item = self._repository.get(_session_key(workspace_id, session_id), consistent=True)
        return as_session(item) if item is not None else None

    def list_sessions(
        self,
        workspace_id: str,
        *,
        issue_id: Optional[str] = None,
        agent_id: Optional[str] = None,
        states: Optional[Iterable[AgentSessionState]] = None,
    ) -> list[AgentSession]:
        """The workspace's sessions matching every filter given, oldest first.

        Args:
            workspace_id: The workspace.
            issue_id: Only this issue's sessions, when given.
            agent_id: Only this agent's sessions, when given.
            states: Only sessions in one of these states, when given.

        Returns:
            The matching sessions in creation order.
        """
        if not workspace_id:
            return []
        conditions: list[Any] = []
        if issue_id:
            conditions.append(Attr("issue_id").eq(issue_id))
        if agent_id:
            conditions.append(Attr("agent_id").eq(agent_id))
        wanted = list(dict.fromkeys(states or ()))
        if wanted:
            conditions.append(Attr("state").is_in(wanted))
        filter_expression: Any = None
        for condition in conditions:
            filter_expression = condition if filter_expression is None else filter_expression & condition
        extra: dict[str, Any] = {}
        if filter_expression is not None:
            extra["filter_expression"] = filter_expression
        items = self._repository.iter_query(
            Key(PARTITION_KEY).eq(sessions_partition(workspace_id)),
            max_items=SESSION_SCAN_MAX,
            **extra,
        )
        return [as_session(item) for item in items]

    def update_session(self, workspace_id: str, session_id: str, values: Mapping[str, Any]) -> Optional[AgentSession]:
        """Set some fields of an existing session, returning what it now holds.

        Args:
            workspace_id: The workspace.
            session_id: The session.
            values: The field names and values to set, models and datetimes included.

        Returns:
            The updated session, or `None` when it no longer exists.
        """
        try:
            item = self._repository.set_attributes(
                _session_key(workspace_id, session_id),
                {name: _stored(value) for name, value in values.items()},
                condition=Attr(SORT_KEY).exists(),
            )
        except ConditionFailed:
            return None
        return as_session(item) if item is not None else None

    def record_activity(
        self,
        workspace_id: str,
        session_id: str,
        activity_id: str,
        *,
        set_values: Mapping[str, Any],
        remove_names: Iterable[str] = (),
    ) -> Optional[AgentSession]:
        """Move a session to what one new activity leaves it in, unless a later activity got there first.

        The write holds only while the session's last activity is older than this
        one, so two activities racing cannot leave the session in the earlier one's
        state: the later activity's update wins whichever lands second.

        Args:
            workspace_id: The workspace.
            session_id: The session.
            activity_id: The activity just stored, recorded as the session's last.
            set_values: The fields the activity sets.
            remove_names: The fields the activity clears.

        Returns:
            The updated session, or `None` when a later activity already moved it or it is gone.
        """
        values = {name: _stored(value) for name, value in set_values.items()}
        values["last_activity_id"] = activity_id
        condition = Attr(SORT_KEY).exists() & (
            Attr("last_activity_id").not_exists()
            | Attr("last_activity_id").attribute_type("NULL")
            | Attr("last_activity_id").lt(activity_id)
        )
        try:
            item = self._repository.update_attributes(
                _session_key(workspace_id, session_id),
                set_values=values,
                remove_names=[name for name in remove_names if name not in values],
                condition=condition,
            )
        except ConditionFailed:
            return None
        return as_session(item) if item is not None else None

    def create_activity(self, activity: AgentActivity) -> AgentActivity:
        """Store a new activity in its session's partition.

        Args:
            activity: The activity to store.

        Returns:
            The stored activity.

        Raises:
            ConditionFailed: When the id is already taken.
        """
        self._repository.put(
            as_item(
                activity,
                **{
                    PARTITION_KEY: activities_partition(activity.workspace_id, activity.session_id),
                    SORT_KEY: activity.activity_id,
                },
            ),
            condition=Attr(SORT_KEY).not_exists(),
        )
        return activity

    def list_activities(
        self,
        workspace_id: str,
        session_id: str,
        *,
        limit: int = 50,
        start_key: Optional[Mapping[str, Any]] = None,
        newest_first: bool = False,
    ) -> Page:
        """One page of a session's activities, oldest first by default, superseded ephemeral ones included.

        Args:
            workspace_id: The workspace.
            session_id: The session.
            limit: The most rows to read.
            start_key: Where the previous page stopped.
            newest_first: Read from the newest activity back instead.

        Returns:
            The page of stored items.
        """
        return self._repository.query(
            Key(PARTITION_KEY).eq(activities_partition(workspace_id, session_id)),
            limit=limit,
            start_key=dict(start_key) if start_key else None,
            ascending=not newest_first,
        )

    def delete_for_issue(self, workspace_id: str, issue_id: str) -> int:
        """Remove every session of one issue with all of its activities, returning how many sessions went.

        Activities and the agents' guards go before their session, so a purge that
        stops part way leaves a session that still names what is left for the retry
        to find.

        Args:
            workspace_id: The workspace.
            issue_id: The issue being purged.

        Returns:
            How many sessions were removed.
        """
        sessions = self.list_sessions(workspace_id, issue_id=issue_id)
        for session in sessions:
            delete_partition(self._repository, ATTACHMENTS, activities_partition(workspace_id, session.session_id))
        if not sessions:
            return 0
        guards = {session.agent_id: _guard_key(workspace_id, session.agent_id, issue_id) for session in sessions}
        self._repository.delete_many(list(guards.values()))
        return self._repository.delete_many([_session_key(workspace_id, session.session_id) for session in sessions])

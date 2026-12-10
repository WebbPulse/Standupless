"""Reading a workspace's agents, shared by the agents routes and the MCP tools.

An agent is a user row of kind `app` holding a membership with the role `app`.
Both surfaces find agents here, so an id that names a person, or an agent of
another workspace, answers the same 404 on each. Every surface that renders
issue history marks an agent's changes here too, so the REST route, the MCP
tool and the member activity page agree on which actor is an agent.
"""

from __future__ import annotations

from collections.abc import Iterable

from fastapi import HTTPException, status

from app.common.api.dependencies.repositories import Repositories
from app.common.api.schemas.agents import AgentListRead, AgentRead
from app.common.api.schemas.issues import ActivityRead
from app.common.db.dynamo.activity import Activity
from app.common.db.dynamo.memberships import APP_ROLE, Membership
from app.common.db.dynamo.users import APP_KIND, User

NOT_FOUND = {"error_code": "NOT_FOUND", "message": "Resource not found"}


def list_agents(repositories: Repositories, workspace_id: str) -> AgentListRead:
    """Every agent of the workspace, oldest first, suspended ones included.

    Args:
        repositories: The request's repositories.
        workspace_id: The workspace authorization was decided against.

    Returns:
        The workspace's agents.
    """
    memberships = [m for m in repositories.memberships.list_members(workspace_id) if m.role == APP_ROLE]
    users = repositories.users.get_many([m.user_id for m in memberships])
    return AgentListRead(
        agents=[AgentRead.from_rows(m, users[m.user_id]) for m in memberships if m.user_id in users],
    )


def find_agent(repositories: Repositories, workspace_id: str, agent_id: str) -> tuple[Membership, User]:
    """An agent of this workspace with its account row, or the 404 any other id answers.

    A person's id answers 404 too, so nothing reached through here acts on a person.

    Args:
        repositories: The request's repositories.
        workspace_id: The workspace authorization was decided against.
        agent_id: The agent's user id.

    Returns:
        The agent's membership and account row.

    Raises:
        HTTPException: 404 when the id names no agent of the workspace.
    """
    membership = repositories.memberships.get(workspace_id, agent_id)
    if membership is None or membership.role != APP_ROLE:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=NOT_FOUND)
    user = repositories.users.get(agent_id)
    if user is None or not user.is_app:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=NOT_FOUND)
    return membership, user


def app_user_ids(repositories: Repositories, user_ids: Iterable[str]) -> frozenset[str]:
    """The ids among `user_ids` whose account is an agent, read in one batch.

    Args:
        repositories: The request's repositories.
        user_ids: The ids to check; repeats and empty ids are dropped.

    Returns:
        The ids that name an agent.
    """
    wanted = sorted({user_id for user_id in user_ids if user_id})
    if not wanted:
        return frozenset()
    return frozenset(user_id for user_id, user in repositories.users.get_many(wanted).items() if user.kind == APP_KIND)


def activity_reads(repositories: Repositories, rows: Iterable[Activity]) -> list[ActivityRead]:
    """Stored activity rows in the response shape, an agent's changes marked `app`.

    Args:
        repositories: The request's repositories.
        rows: The stored rows, in the order they are answered.

    Returns:
        One response row per stored row, in the same order.
    """
    rows = list(rows)
    agents = app_user_ids(repositories, (row.actor_id for row in rows if row.actor_kind == "user"))
    return [ActivityRead.from_row(row, agents) for row in rows]

"""Reading and changing a workspace's agents, shared by the agents routes and the MCP tools.

An agent is a user row of kind `app` holding a membership with the role `app`.
Both surfaces find and change agents here, so the handle and alias clash checks
and the audit event are the same on each, and both find agents here, so an id that names a person, or an agent of
another workspace, answers the same 404 on each. Every surface that renders
issue history marks an agent's changes here too, so the REST route, the MCP
tool and the member activity page agree on which actor is an agent.
"""

from __future__ import annotations

from collections.abc import Iterable

from fastapi import HTTPException, status
from webbpulse.audit import changed_fields

from app.common import audit
from app.common.api.dependencies.authz import AuthzContext
from app.common.api.dependencies.repositories import Repositories
from app.common.api.schemas.agents import AgentListRead, AgentRead, AgentUpdate
from app.common.api.schemas.issues import ActivityRead
from app.common.db.dynamo.activity import Activity
from app.common.db.dynamo.memberships import APP_ROLE, Membership
from app.common.db.dynamo.users import APP_KIND, User
from app.common.handles import all_handles, normalise_handle, primary_handles

NOT_FOUND = {"error_code": "NOT_FOUND", "message": "Resource not found"}

HANDLE_TAKEN = {
    "error_code": "HANDLE_TAKEN",
    "message": "Someone in this workspace already answers to that name. Choose another.",
}

ADMIN_REQUIRED = {"error_code": "FORBIDDEN", "message": "Only a workspace admin changes an agent."}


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


def taken_handles(repositories: Repositories, workspace_id: str, agent_id: str | None) -> set[str]:
    """Every handle another member of the workspace answers to, current or former.

    Args:
        repositories: The request's repositories.
        workspace_id: The agent's workspace.
        agent_id: The agent left out of the comparison, or `None` for a new one.

    Returns:
        The normalised handles held by everyone else.
    """
    others = [m.user_id for m in repositories.memberships.list_members(workspace_id) if m.user_id != agent_id]
    taken: set[str] = set()
    for other in repositories.users.get_many(others).values():
        taken.update(all_handles(other))
    return taken


def refuse_taken_handles(
    repositories: Repositories, workspace_id: str, handles: Iterable[str], agent_id: str | None
) -> None:
    """Refuse handles another member of the workspace answers to, so a mention keeps naming one account.

    Args:
        repositories: The request's repositories.
        workspace_id: The agent's workspace.
        handles: The handle or aliases being taken.
        agent_id: The agent taking them, left out of the comparison, or `None` for a new one.

    Raises:
        HTTPException: 409 when another member answers to any of them.
    """
    wanted = {normalise_handle(handle) for handle in handles} - {""}
    if wanted and wanted & taken_handles(repositories, workspace_id, agent_id):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=HANDLE_TAKEN)


def own_aliases(user: User, aliases: list[str]) -> list[str]:
    """The aliases worth storing for `user`: those its primary handles do not already cover.

    Args:
        user: The agent's account row, as it will read after the change.
        aliases: The normalised aliases asked for.

    Returns:
        The aliases in order, without the agent's own display or email handle.
    """
    primary = set(primary_handles(user))
    return [alias for alias in aliases if alias not in primary]


def update_agent(repositories: Repositories, context: AuthzContext, agent_id: str, payload: AgentUpdate) -> AgentRead:
    """Change an agent's handle, name, description or aliases, audited only when something changed.

    Only a caller acting as a workspace admin changes an agent, a person in the
    role or a credential carrying `admin`, so the rule holds on every surface.

    Args:
        repositories: The request's repositories.
        context: The authorized caller.
        agent_id: The agent's user id.
        payload: The fields to change; absent ones are kept.

    Returns:
        The agent after the change.

    Raises:
        HTTPException: 403 for a caller not acting as an admin, 404 for an unknown
            agent, 409 when a new handle or alias clashes with another member's.
    """
    if not context.acts_as_workspace_admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=ADMIN_REQUIRED)
    membership, user = find_agent(repositories, context.workspace_id, agent_id)
    before: dict[str, object] = {
        "name": user.display_name,
        "full_name": user.full_name,
        "description": user.description,
        "aliases": list(user.aliases),
    }
    changes: dict[str, object] = {}
    if payload.name is not None and payload.name != user.display_name:
        refuse_taken_handles(repositories, context.workspace_id, [payload.name], agent_id)
        changes["display_name"] = payload.name
    if payload.full_name is not None and payload.full_name != user.full_name:
        changes["full_name"] = payload.full_name
    if payload.description is not None and payload.description != user.description:
        changes["description"] = payload.description
    renamed = user.model_copy(update={"display_name": payload.name}) if payload.name is not None else user
    aliases = own_aliases(renamed, payload.aliases if payload.aliases is not None else list(user.aliases))
    if aliases != list(user.aliases):
        refuse_taken_handles(repositories, context.workspace_id, aliases, agent_id)
        changes["aliases"] = aliases
    if not changes:
        return AgentRead.from_rows(membership, user)
    try:
        updated = repositories.users.update_agent_fields(agent_id, **changes)
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=NOT_FOUND) from exc
    after: dict[str, object] = {
        "name": updated.display_name,
        "full_name": updated.full_name,
        "description": updated.description,
        "aliases": list(updated.aliases),
    }
    changed_before, changed_after = changed_fields(before, after)
    audit.record(
        repositories,
        context,
        "agent.updated",
        target_type="agent",
        target_id=agent_id,
        target_label=updated.display_name,
        before=changed_before,
        after=changed_after,
    )
    return AgentRead.from_rows(membership, updated)

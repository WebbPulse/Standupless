"""Agent routes: create, list, read, change and deactivate a workspace's agents.

An agent is a user row of kind `app` holding a workspace membership with the role
`app`. It acts in the workspace as itself, takes no seat, and is counted against
the plan's agent cap instead, under the same conditional counter every capped
resource uses. Only a workspace admin creates, changes or deactivates one.

An admin mints `agent` API keys from the agent's routes. A key's subject is the
agent, so everything written with it is the agent's.

Deactivating removes the agent's membership and team memberships, revokes its
keys, frees its agent slot and disables its account, but keeps the account row,
so the work it did stays attributed to it.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Response, status
from webbpulse.audit import changed_fields
from webbpulse.dynamodb import TransactionCanceled
from webbpulse.identity.api_keys import ApiKeyRecord

from app.common import agents, audit, plan_usage
from app.common.api.dependencies.authz import AuthzContext, Capability, refuse_api_key_actor, require
from app.common.api.dependencies.repositories import Repositories, get_repositories
from app.common.api.schemas.agents import AgentCreate, AgentListRead, AgentRead, AgentUpdate
from app.common.db.dynamo.api_keys import AGENT_KEY_KIND
from app.common.db.dynamo.memberships import APP_ROLE, Membership, workspace_member_key
from app.common.db.dynamo.users import APP_KIND, User, new_user_id
from app.common.handles import all_handles, normalise_handle
from app.common.plan_limits import LimitedResource
from app.domains.workspaces.endpoints.api_keys import NOT_FOUND, mint_key, revoke_key
from app.domains.workspaces.schemas.api_key import AgentApiKeyCreate, ApiKeyCreated, ApiKeyListRead, ApiKeyRead

router = APIRouter()

HANDLE_TAKEN = {
    "error_code": "HANDLE_TAKEN",
    "message": "Someone in this workspace already answers to that name. Choose another.",
}

AGENT_EMAIL_DOMAIN = "agents.standupless.invalid"
"""The reserved domain an agent's synthesized address sits under, which nothing can mail."""


def agent_email(agent_id: str) -> str:
    """The synthesized address an agent's account carries in place of a person's.

    Args:
        agent_id: The agent's user id.

    Returns:
        An address under the reserved `.invalid` domain, unique to the agent.
    """
    return f"agent-{agent_id.lower()}@{AGENT_EMAIL_DOMAIN}"


@router.get("/{workspace_id}/agents", response_model=AgentListRead)
def list_agents(
    context: Annotated[AuthzContext, Depends(require(Capability.WORKSPACE_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> AgentListRead:
    """Every agent of the workspace, oldest first, suspended ones included.

    Args:
        context: The authorized caller.
        repositories: The request's repositories.

    Returns:
        The workspace's agents.
    """
    return agents.list_agents(repositories, context.workspace_id)


@router.post("/{workspace_id}/agents", response_model=AgentRead, status_code=status.HTTP_201_CREATED)
def create_agent(
    payload: AgentCreate,
    context: Annotated[AuthzContext, Depends(require(Capability.WORKSPACE_ADMIN))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
) -> AgentRead:
    """Create an agent: its account row and its membership, in one transaction within the agent cap.

    Args:
        payload: The agent's handle, name and description.
        context: The authorized workspace admin.
        repositories: The request's repositories.

    Returns:
        The new agent.

    Raises:
        HTTPException: 409 when the handle clashes with a member's, or the plan's
            403 when the workspace holds its plan's limit of agents.
    """
    _refuse_taken_handle(repositories, context.workspace_id, payload.name, None)
    agent_id = new_user_id()
    user = User(
        id=agent_id,
        email=agent_email(agent_id),
        kind=APP_KIND,
        display_name=payload.name,
        full_name=payload.full_name,
        description=payload.description,
        email_notifications=False,
    )
    membership = Membership(
        workspace_id=context.workspace_id,
        member_key=workspace_member_key(agent_id),
        user_id=agent_id,
        role=APP_ROLE,
    )
    plan_usage.commit(
        repositories,
        context.workspace_id,
        [repositories.users.create_action(user), repositories.memberships.create_action(membership)],
        [plan_usage.Delta(LimitedResource.AGENTS, 1)],
    )
    audit.record(
        repositories,
        context,
        "agent.created",
        target_type="agent",
        target_id=agent_id,
        target_label=user.display_name,
        after={"name": user.display_name, "full_name": user.full_name, "description": user.description},
    )
    return AgentRead.from_rows(membership, user)


@router.get("/{workspace_id}/agents/{agent_id}", response_model=AgentRead)
def get_agent(
    context: Annotated[AuthzContext, Depends(require(Capability.WORKSPACE_READ))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
    agent_id: str = Path(..., min_length=1),
) -> AgentRead:
    """One agent of the workspace.

    Args:
        context: The authorized caller.
        repositories: The request's repositories.
        agent_id: The agent's user id.

    Returns:
        The agent.

    Raises:
        HTTPException: 404 when no agent of this workspace has the id.
    """
    membership, user = agents.find_agent(repositories, context.workspace_id, agent_id)
    return AgentRead.from_rows(membership, user)


@router.patch("/{workspace_id}/agents/{agent_id}", response_model=AgentRead)
def update_agent(
    payload: AgentUpdate,
    context: Annotated[AuthzContext, Depends(require(Capability.WORKSPACE_ADMIN))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
    agent_id: str = Path(..., min_length=1),
) -> AgentRead:
    """Change an agent's handle, name or description, audited only when something changed.

    Args:
        payload: The fields to change; absent ones are kept.
        context: The authorized workspace admin.
        repositories: The request's repositories.
        agent_id: The agent's user id.

    Returns:
        The agent after the change.

    Raises:
        HTTPException: 404 for an unknown agent, 409 when a new handle clashes.
    """
    membership, user = agents.find_agent(repositories, context.workspace_id, agent_id)
    before = {"name": user.display_name, "full_name": user.full_name, "description": user.description}
    changes: dict[str, str] = {}
    if payload.name is not None and payload.name != user.display_name:
        _refuse_taken_handle(repositories, context.workspace_id, payload.name, agent_id)
        changes["display_name"] = payload.name
    if payload.full_name is not None and payload.full_name != user.full_name:
        changes["full_name"] = payload.full_name
    if payload.description is not None and payload.description != user.description:
        changes["description"] = payload.description
    if not changes:
        return AgentRead.from_rows(membership, user)
    updated = repositories.users.update(agent_id, **changes)
    after = {"name": updated.display_name, "full_name": updated.full_name, "description": updated.description}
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


@router.delete("/{workspace_id}/agents/{agent_id}", status_code=status.HTTP_204_NO_CONTENT)
def deactivate_agent(
    context: Annotated[AuthzContext, Depends(require(Capability.WORKSPACE_ADMIN))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
    agent_id: str = Path(..., min_length=1),
) -> Response:
    """Deactivate an agent: remove its memberships, revoke its keys, free its slot and disable its account.

    The account row stays, so issues and comments it wrote keep their author.

    Args:
        context: The authorized workspace admin.
        repositories: The request's repositories.
        agent_id: The agent's user id.

    Returns:
        An empty 204.

    Raises:
        HTTPException: 404 for an unknown agent.
    """
    _, user = agents.find_agent(repositories, context.workspace_id, agent_id)
    memberships = repositories.memberships
    for _ in range(plan_usage.ATTEMPTS):
        current = memberships.get_consistent(context.workspace_id, agent_id)
        if current is None or current.role != APP_ROLE:
            break
        try:
            plan_usage.commit(
                repositories,
                context.workspace_id,
                [memberships.delete_action(context.workspace_id, agent_id, current=APP_ROLE)],
                [plan_usage.Delta(LimitedResource.AGENTS, -1)],
            )
        except TransactionCanceled:
            continue
        break
    else:
        raise plan_usage.busy()
    memberships.remove_user(context.workspace_id, agent_id)
    for key in _agent_keys(repositories, context.workspace_id, agent_id):
        revoke_key(repositories, context, key)
    repositories.users.update(agent_id, disabled=True)
    audit.record(
        repositories,
        context,
        "agent.deactivated",
        target_type="agent",
        target_id=agent_id,
        target_label=user.display_name,
        before={"status": "active"},
        after={"status": "deactivated"},
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{workspace_id}/agents/{agent_id}/api-keys", response_model=ApiKeyListRead)
def list_agent_api_keys(
    context: Annotated[AuthzContext, Depends(require(Capability.WORKSPACE_ADMIN))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
    agent_id: str = Path(..., min_length=1),
) -> ApiKeyListRead:
    """The keys that act as one agent, newest first, revoked ones included.

    Args:
        context: The authorized workspace admin, signed in rather than holding a key.
        repositories: The request's repositories.
        agent_id: The agent's user id.

    Returns:
        The agent's keys, without any secret.

    Raises:
        HTTPException: 403 for an API key caller, 404 for an unknown agent.
    """
    refuse_api_key_actor(context)
    agents.find_agent(repositories, context.workspace_id, agent_id)
    keys = sorted(
        _agent_keys(repositories, context.workspace_id, agent_id), key=lambda row: row.created_at, reverse=True
    )
    return ApiKeyListRead(api_keys=[ApiKeyRead.from_row(row) for row in keys])


@router.post(
    "/{workspace_id}/agents/{agent_id}/api-keys",
    response_model=ApiKeyCreated,
    status_code=status.HTTP_201_CREATED,
)
def create_agent_api_key(
    payload: AgentApiKeyCreate,
    context: Annotated[AuthzContext, Depends(require(Capability.WORKSPACE_ADMIN))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
    agent_id: str = Path(..., min_length=1),
) -> ApiKeyCreated:
    """Mint a key that acts as the agent, and show its plaintext once.

    The key's subject is the agent, so what it writes is the agent's and its reach
    is the agent's `app` role cut down to the key's scopes. It counts against the
    plan's API key cap like any key, and it stops working when the agent is
    suspended or deactivated, whatever happens to the admin who minted it.

    Args:
        payload: The key's name, scopes, expiry and team restriction.
        context: The authorized workspace admin, signed in rather than holding a key.
        repositories: The request's repositories.
        agent_id: The agent's user id.

    Returns:
        The key with its plaintext.

    Raises:
        HTTPException: 403 for an API key caller or at the plan's cap, 404 for an
            unknown agent, 422 for a team the admin cannot see.
    """
    refuse_api_key_actor(context)
    agents.find_agent(repositories, context.workspace_id, agent_id)
    return mint_key(repositories, context, payload, subject=agent_id, kind=AGENT_KEY_KIND)


@router.delete("/{workspace_id}/agents/{agent_id}/api-keys/{key_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_agent_api_key(
    context: Annotated[AuthzContext, Depends(require(Capability.WORKSPACE_ADMIN))],
    repositories: Annotated[Repositories, Depends(get_repositories)],
    agent_id: str = Path(..., min_length=1),
    key_id: str = Path(..., min_length=1),
) -> Response:
    """Revoke one of the agent's keys; revoking one already revoked answers 204 as well.

    Args:
        context: The authorized workspace admin, signed in rather than holding a key.
        repositories: The request's repositories.
        agent_id: The agent's user id.
        key_id: The key to revoke.

    Returns:
        An empty 204.

    Raises:
        HTTPException: 403 for an API key caller, 404 for an unknown agent or a key
            that does not act as it.
    """
    refuse_api_key_actor(context)
    agents.find_agent(repositories, context.workspace_id, agent_id)
    existing = repositories.api_keys.get_by_id(context.workspace_id, key_id)
    if existing is None or existing.kind != AGENT_KEY_KIND or existing.user_id != agent_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=NOT_FOUND)
    revoke_key(repositories, context, existing)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _agent_keys(repositories: Repositories, workspace_id: str, agent_id: str) -> list[ApiKeyRecord]:
    """Every key, revoked ones included, that acts as the agent in this workspace.

    Args:
        repositories: The request's repositories.
        workspace_id: The agent's workspace.
        agent_id: The agent's user id.

    Returns:
        The agent's keys, in storage order.
    """
    return [row for row in repositories.api_keys.list_for_tenant(workspace_id) if row.user_id == agent_id]


def _refuse_taken_handle(repositories: Repositories, workspace_id: str, handle: str, agent_id: str | None) -> None:
    """Refuse a handle another member of the workspace answers to, so a mention keeps naming one account.

    Args:
        repositories: The request's repositories.
        workspace_id: The agent's workspace.
        handle: The handle being taken.
        agent_id: The agent taking it, left out of the comparison, or `None` for a new one.

    Raises:
        HTTPException: 409 when another member answers to the handle.
    """
    wanted = normalise_handle(handle)
    others = [m.user_id for m in repositories.memberships.list_members(workspace_id) if m.user_id != agent_id]
    if any(wanted in all_handles(other) for other in repositories.users.get_many(others).values()):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=HANDLE_TAKEN)

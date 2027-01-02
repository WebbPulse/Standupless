"""Writing a new workspace with its first owner, within the one Free workspace each person may own.

The limit is judged here and nowhere else, so it can only refuse a new workspace:
one that already exists is never locked, blocked or moved to another plan by it.
"""

from __future__ import annotations

from fastapi import HTTPException
from webbpulse.dynamodb import TransactionCanceled

from app.common.api.dependencies.repositories import Repositories
from app.common.db.dynamo.memberships import Membership, workspace_member_key
from app.common.db.dynamo.users import User
from app.common.db.dynamo.workspaces import DEFAULT_PLAN, Workspace
from app.common.plan_limits import (
    FREE_WORKSPACES_PER_PERSON,
    FREE_WORKSPACES_RESOURCE,
    limits_free_workspaces,
    plan_limit_reached,
    takes_free_slot,
)

OWNER_ROLE = "owner"

CLAIM_ATTEMPTS = 3
"""How many times a creation that lost a race reads the person's Free workspace again before giving up."""


def create_owned_workspace(repositories: Repositories, workspace: Workspace, creator: User) -> Workspace:
    """Store a new workspace and its creator's owner membership.

    While the Free workspace limit applies, one transaction writes the workspace, the
    owner membership and a claim on the creator's user row naming the workspace. The
    claim is conditioned on the value read before the check, so of two creations
    racing for one person only the first lands and the other is judged again.

    Args:
        repositories: The serving repository bundle.
        workspace: The workspace to store.
        creator: The signed in person creating it.

    Returns:
        The stored workspace.

    Raises:
        SlugTaken: When another workspace holds or once held the slug.
        HTTPException: 403 `PLAN_LIMIT_REACHED` when the creator already owns a Free workspace.
        TransactionCanceled: When the write kept losing to other writes.
    """
    owner = Membership(
        workspace_id=workspace.id,
        member_key=workspace_member_key(creator.id),
        user_id=creator.id,
        role=OWNER_ROLE,
    )
    if not limits_free_workspaces(creator):
        created = repositories.workspaces.create(workspace)
        repositories.memberships.put(owner)
        return created

    for attempt in range(1, CLAIM_ATTEMPTS + 1):
        claimed = repositories.users.claimed_free_workspace(creator.id)
        held = held_free_workspace(repositories, creator.id, claimed)
        if held is not None:
            raise free_workspace_refusal(held)
        actions = [
            repositories.workspaces.create_action(workspace),
            repositories.memberships.create_action(owner),
            repositories.users.claim_free_workspace_action(creator.id, workspace.id, current=claimed),
        ]
        try:
            repositories.workspaces.transact(actions)
        except TransactionCanceled as exc:
            if attempt == CLAIM_ATTEMPTS or not (exc.conditional_check_failed or exc.retryable):
                raise
            continue
        break
    return workspace


def held_free_workspace(repositories: Repositories, user_id: str, claimed: str | None) -> Workspace | None:
    """The workspace using up this person's Free workspace, or `None` when they may create one.

    The claimed workspace is read strongly consistently, which is what a creation that
    lost a race relies on. Every other workspace they own is found through the
    memberships index, which covers workspaces older than the claim and ownership
    received from someone else. Workspaces they only belong to never count. One scheduled
    for deletion counts, and is named only when they own no other.

    Args:
        repositories: The serving repository bundle.
        user_id: The person creating a workspace.
        claimed: The workspace id their user row names, or `None`.

    Returns:
        One Free workspace they own whose purge has not started, or `None`.
    """
    held: list[Workspace] = []
    if claimed:
        membership = repositories.memberships.get(claimed, user_id, consistent=True)
        workspace = repositories.workspaces.get(claimed, consistent=True)
        if workspace is not None and membership is not None and membership.role == OWNER_ROLE:
            if takes_free_slot(workspace):
                held.append(workspace)
    owned = [
        membership.workspace_id
        for membership in repositories.memberships.list_workspaces_for_user(user_id)
        if membership.role == OWNER_ROLE
    ]
    if owned:
        found = repositories.workspaces.get_many(owned)
        held.extend(workspace for _, workspace in sorted(found.items()) if takes_free_slot(workspace))
    return min(held, key=lambda workspace: workspace.purge_after is not None, default=None)


def free_workspace_refusal(held: Workspace) -> HTTPException:
    """The 403 a second Free workspace answers, naming the one already held and what to do about it.

    Args:
        held: The Free workspace the person already owns.

    Returns:
        A 403 whose message gives the purge date when `held` is scheduled for deletion.
    """
    if held.purge_after is not None:
        message = (
            f"Your Free workspace {held.name} is scheduled for deletion on {held.purge_after:%d %B %Y}. "
            "You can create another one once it has been deleted, or cancel the deletion and keep using it."
        )
    else:
        message = (
            f"You already own a Free workspace, {held.name}. Upgrade it to Pro to create another one. "
            "If you delete it instead, you can create another once the deletion is complete."
        )
    return plan_limit_reached(
        DEFAULT_PLAN,
        FREE_WORKSPACES_RESOURCE,
        FREE_WORKSPACES_PER_PERSON,
        message,
    )

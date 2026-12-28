"""Whether the person an install state names may still connect an App to its workspace.

An install callback is reached with no session, so the signed state alone names the
workspace and the person. The state proves they were an admin when it was minted,
and this reads whether they still are when the install is bound.
"""

from __future__ import annotations

from app.common.api.dependencies.authz import WORKSPACE_CAPABILITIES, Capability
from app.common.api.dependencies.repositories import Repositories

NOT_ADMIN = "not_admin"
"""The outcome code a bind is refused with when its person is not a current admin."""


def is_current_admin(repositories: Repositories, workspace_id: str, user_id: str) -> bool:
    """Whether a person holds the role the install link asked for, right now.

    Read strongly consistently, so a demotion, suspension or removal that has
    already been written is never missed.

    Args:
        repositories: The repository bundle.
        workspace_id: The workspace the install would bind to.
        user_id: The person who started the install.

    Returns:
        True only for a live workspace membership whose role carries `WORKSPACE_ADMIN`.
    """
    membership = repositories.memberships.get_consistent(workspace_id, user_id)
    if membership is None or membership.is_suspended:
        return False
    return membership.role in WORKSPACE_CAPABILITIES[Capability.WORKSPACE_ADMIN]

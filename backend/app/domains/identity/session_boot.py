"""The `user` and `boot` data a token response carries, so the web app boots without reading them.

A refresh, login, MFA completion, sign-up or desktop handoff that settles a session
answers the caller's own profile, as `GET /users/me` shapes it, and the caller's own
workspace list, as `GET /workspaces` shapes it. Both are built from the caller's
`sub` and nothing a client sent, so the payload can only ever describe the caller.

The workspace list's policy flags depend on how the session signed in, which a
token response hook cannot see. The list is therefore carried only when every
listed workspace's policy answers the same for any session of this person; when
one does not, `workspaces` is left out and the client reads the list itself.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict

from app.common.api.schemas.workspaces import WorkspaceRead
from app.common.db.dynamo.memberships import SIGN_IN_METHODS, AuthPolicy
from app.common.db.dynamo.users import User
from app.common.workspace_list import PolicyJudge, member_workspace_list
from app.domains.identity.endpoints.users import UserRead, user_read

if TYPE_CHECKING:
    from webbpulse.identity import SessionPayload

    from app.common.api.dependencies.authz import AuthPolicyRefusal
    from app.common.api.dependencies.repositories import Repositories


class SessionBoot(BaseModel):
    """The `boot` field of a token response.

    `workspaces` is the caller's workspace list as `GET /workspaces` answers its
    `workspaces` field, or absent when a listed workspace's policy depends on the
    session, in which case the client reads the list itself.
    """

    model_config = ConfigDict(extra="forbid")

    workspaces: list[WorkspaceRead] | None = None


class SessionDependentPolicy(Exception):
    """A workspace's policy refuses or admits a session by how it signed in, which a token hook cannot see."""


def policy_is_session_independent(policy: AuthPolicy, *, two_factor: bool) -> bool:
    """Whether this policy admits every session of a person with this second factor state.

    Single sign-on and a narrowed list of sign-in methods turn on the session's own
    sign-in, and a two-factor requirement on a person with no enrolled factor turns
    on whether the session answered one. Any of those is session dependent.

    Args:
        policy: The workspace's authentication policy.
        two_factor: Whether the person has an enrolled second factor.

    Returns:
        True when no session of this person is refused by the policy.
    """
    if policy.require_sso:
        return False
    if set(policy.allowed_methods) != set(SIGN_IN_METHODS):
        return False
    return not policy.require_two_factor or two_factor


def _boot_judge(repositories: Repositories, *, two_factor: bool) -> PolicyJudge:
    """A policy judge that admits session independent policies and gives up on the rest.

    Args:
        repositories: The bundle to read each workspace's policy through.
        two_factor: Whether the person has an enrolled second factor.

    Returns:
        The judge `member_workspace_list` takes.
    """

    def judge(workspace_id: str, role: str | None) -> AuthPolicyRefusal | None:
        """Admit the caller, or raise when the answer depends on the session.

        Args:
            workspace_id: The listed workspace.
            role: The caller's role there, unused because no admitted policy reads it.

        Returns:
            Always `None`, since only a policy that admits every session gets this far.

        Raises:
            SessionDependentPolicy: The policy's answer turns on the session.
        """
        del role
        policy = repositories.memberships.get_auth_policy(workspace_id)
        if not policy_is_session_independent(policy, two_factor=two_factor):
            raise SessionDependentPolicy(workspace_id)
        return None

    return judge


def build_session_boot(repositories: Repositories, user_id: str, *, two_factor: bool) -> SessionBoot:
    """The boot data for this user's token response.

    Args:
        repositories: The bundle to read memberships, workspaces and policies through.
        user_id: The signed-in user's id, the token's `sub`.
        two_factor: Whether the person has an enrolled second factor.

    Returns:
        The boot data, with `workspaces` left unset when a policy depends on the session.
    """
    try:
        listing = member_workspace_list(repositories, user_id, _boot_judge(repositories, two_factor=two_factor))
    except SessionDependentPolicy:
        return SessionBoot()
    return SessionBoot(workspaces=listing.workspaces)


def build_session_payload(
    user: Mapping[str, Any],
    repositories: Repositories,
    *,
    two_factor: bool,
) -> SessionPayload | None:
    """The `user` and `boot` a token response embeds for this signed-in user.

    Args:
        user: The users row the identity flow loaded for the token, as the hooks map it.
        repositories: The bundle to read the workspace list through.
        two_factor: Whether the person has an enrolled second factor, as the token's claim says.

    Returns:
        The caller's own profile and boot data, or `None` for a row that is not a
        live person, which leaves the token response as the tokens alone.
    """
    row = User.model_validate(dict(user))
    if row.is_deleted or not row.id:
        return None
    profile: UserRead = user_read(row, two_factor=two_factor)
    boot = build_session_boot(repositories, row.id, two_factor=two_factor)
    payload: SessionPayload = {"user": profile.model_dump(mode="json")}
    if boot.workspaces is not None:
        payload["boot"] = {"workspaces": [workspace.model_dump(mode="json") for workspace in boot.workspaces]}
    return payload

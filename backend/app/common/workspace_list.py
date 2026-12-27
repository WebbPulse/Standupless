"""The caller's workspace list, as `GET /workspaces` and the session boot data both answer it.

One builder, so the list a token response carries and the list the route reads
cannot drift apart: the same memberships, the same suspension and purge rules and
the same row shape. The caller supplies how a workspace's authentication policy is
judged, since a route has the session's claims and a token response does not.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from app.common.api.schemas.workspaces import WorkspaceListRead, WorkspaceRead

if TYPE_CHECKING:
    from app.common.api.dependencies.authz import AuthPolicyRefusal
    from app.common.api.dependencies.repositories import Repositories

PolicyJudge = Callable[[str, "str | None"], "AuthPolicyRefusal | None"]
"""Why a workspace's policy refuses the caller, given the workspace id and the caller's role there, or `None`."""


def member_workspace_list(
    repositories: Repositories,
    subject: str,
    judge: PolicyJudge,
    *,
    bound: str = "",
) -> WorkspaceListRead:
    """Every workspace `subject` is an unsuspended member of, with their role and any policy refusal.

    Read through the memberships user index, so a member who does not own the
    workspace still sees it. A workspace being purged is left out, and so is one that
    suspended the caller, since it grants them nothing.

    Args:
        repositories: The repository bundle to read memberships and workspaces through.
        subject: The caller's user id. An empty subject lists nothing.
        judge: Decides each listed workspace's authentication policy refusal.
        bound: The one workspace a delegated credential is bound to, or empty for none.

    Returns:
        The listed workspaces, sorted by id.
    """
    if not subject:
        return WorkspaceListRead(workspaces=[])
    roles = {
        membership.workspace_id: membership.role
        for membership in repositories.memberships.list_workspaces_for_user(subject)
        if not membership.is_suspended and (not bound or membership.workspace_id == bound)
    }
    if not roles:
        return WorkspaceListRead(workspaces=[])
    found = repositories.workspaces.get_many(list(roles))
    rows: list[WorkspaceRead] = []
    for workspace_id, workspace in sorted(found.items()):
        if workspace.is_purging:
            continue
        role = roles.get(workspace_id)
        refusal = judge(workspace_id, role)
        rows.append(
            WorkspaceRead.from_row(
                workspace,
                role,
                auth_policy_blocked=refusal is not None,
                auth_policy_reason=refusal.reason if refusal is not None else None,
                auth_policy_allowed_methods=(list(refusal.allowed_methods) or None) if refusal is not None else None,
            )
        )
    return WorkspaceListRead(workspaces=rows)

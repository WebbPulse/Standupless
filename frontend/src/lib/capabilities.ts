/**
 * What each role may do, read from the "Who" column of the M1 API contract.
 * These decide what the UI offers, never whether an action is allowed: the
 * server authorizes every call, and hiding a control is presentation only.
 */

import type {
  MemberRole,
  PermissionLevel,
  TeamRole,
  ViewScope,
  WorkspaceRead,
  WorkspaceRole,
} from '../types/Api';

/**
 * Whether the role is the read-only viewer, who may open everything a member
 * reads and change nothing. The server refuses each of their writes; the UI
 * hides the controls so a viewer is not offered what will be refused.
 */
export const isReadOnlyRole = (role: MemberRole | null | undefined): boolean =>
  role === 'viewer';

/** Whether the role may schedule or cancel the workspace's deletion. */
export const canDeleteWorkspace = (
  role: MemberRole | null | undefined
): boolean => role === 'owner' || role === 'admin';

/** Whether the role may rename the workspace. */
export const canEditWorkspace = (
  role: MemberRole | null | undefined
): boolean => role === 'owner' || role === 'admin';

/** Whether the role may read and change the member list and invites. */
export const canManageMembers = (
  role: MemberRole | null | undefined
): boolean => role === 'owner' || role === 'admin';

/**
 * Whether the role may grant or remove `owner`. The contract reserves this to
 * an owner even though an admin may otherwise change roles.
 */
export const canGrantOwner = (role: MemberRole | null | undefined): boolean =>
  role === 'owner';

/**
 * Whether the role may create a team. A guest never may, and a member only
 * while the workspace lets every member create teams, which is the default.
 */
export const canCreateTeam = (
  role: MemberRole | null | undefined,
  permission: PermissionLevel | undefined = 'members'
): boolean =>
  role === 'owner' ||
  role === 'admin' ||
  (role === 'member' && permission === 'members');

/**
 * Whether the caller may invite people. Admins always may, and a member only
 * while the workspace lets every member invite. A guest never may.
 */
export const canInviteMembers = (
  workspace: Pick<WorkspaceRead, 'role' | 'invite_permission'>
): boolean =>
  canManageMembers(workspace.role) ||
  (workspace.role === 'member' && workspace.invite_permission === 'members');

/** Whether the role may delete a team, which the contract reserves. */
export const canDeleteTeam = (role: MemberRole | null | undefined): boolean =>
  role === 'owner' || role === 'admin';

/**
 * Whether the caller administers a team: a workspace owner or admin, or a
 * team member holding `admin`. The team role the API reports already
 * folds the workspace role in, so it is sufficient on its own when present.
 */
export const isTeamAdmin = (
  workspaceRole: MemberRole | null | undefined,
  teamRole: TeamRole | null | undefined
): boolean =>
  !isReadOnlyRole(workspaceRole) &&
  (workspaceRole === 'owner' ||
    workspaceRole === 'admin' ||
    teamRole === 'admin');

/**
 * Whether the caller may change a view other people open: its owner, a workspace
 * admin on a workspace view, or a team admin on a team view. A personal view is
 * no one else's to open, so a change meant for everyone has nothing to reach.
 */
export const canEditSharedView = (
  view: { scope: ViewScope; owner_id: string },
  userId: string | undefined,
  workspaceRole: MemberRole | null | undefined,
  teamRole: TeamRole | null | undefined
): boolean => {
  if (view.scope === 'personal') return false;
  if (view.owner_id === userId) return true;
  return view.scope === 'workspace'
    ? canManageMembers(workspaceRole)
    : isTeamAdmin(workspaceRole, teamRole);
};

/** The roles a member's role may be changed to, given the caller's own role. */
export const assignableRoles = (
  callerRole: MemberRole | null | undefined
): WorkspaceRole[] =>
  canGrantOwner(callerRole)
    ? ['owner', 'admin', 'member', 'guest', 'viewer']
    : ['admin', 'member', 'guest', 'viewer'];

/** How a role reads in the interface; an agent's `app` role reads as Agent. */
export const roleLabel = (role: MemberRole | TeamRole): string =>
  role === 'app' ? 'Agent' : role.charAt(0).toUpperCase() + role.slice(1);

/**
 * Whether the caller may write issues in a team. Every role the teams
 * route reports carries at least team membership, and a guest without one
 * never sees the team at all, so the presence of a role is the gate.
 */
export const canWriteIssues = (
  workspaceRole: MemberRole | null | undefined,
  teamRole: TeamRole | null | undefined
): boolean =>
  !isReadOnlyRole(workspaceRole) &&
  (workspaceRole === 'owner' ||
    workspaceRole === 'admin' ||
    workspaceRole === 'member' ||
    teamRole === 'admin' ||
    teamRole === 'member');

/**
 * Whether the caller may delete any issue in a team. The contract also lets
 * a creator delete a childless issue of their own, which the server decides,
 * so the page offers delete to a team admin and leaves the rest to a refusal.
 */
export const canDeleteAnyIssue = (
  workspaceRole: MemberRole | null | undefined,
  teamRole: TeamRole | null | undefined
): boolean => isTeamAdmin(workspaceRole, teamRole);

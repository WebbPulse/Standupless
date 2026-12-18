/**
 * The permission settings decide what a member is offered: inviting only when
 * the workspace opens invites to members, creating teams unless it closes them
 * to admins, and a guest neither. An agent's role reads as Agent and no role
 * picker offers it.
 */

import { describe, expect, it } from 'vitest';
import {
  assignableRoles,
  canCreateTeam,
  canInviteMembers,
  canManageMembers,
  canWriteIssues,
  isReadOnlyRole,
  isTeamAdmin,
  roleLabel,
} from './capabilities';

describe('canCreateTeam', () => {
  it('lets every member create teams by default and never a guest', () => {
    expect(canCreateTeam('member')).toBe(true);
    expect(canCreateTeam('admin')).toBe(true);
    expect(canCreateTeam('guest')).toBe(false);
    expect(canCreateTeam('guest', 'members')).toBe(false);
  });

  it('keeps team creation to admins when the workspace says so', () => {
    expect(canCreateTeam('member', 'admins')).toBe(false);
    expect(canCreateTeam('admin', 'admins')).toBe(true);
    expect(canCreateTeam('owner', 'admins')).toBe(true);
  });
});

describe('canInviteMembers', () => {
  it('keeps invites to admins by default', () => {
    expect(canInviteMembers({ role: 'member' })).toBe(false);
    expect(canInviteMembers({ role: 'admin' })).toBe(true);
    expect(
      canInviteMembers({ role: 'owner', invite_permission: 'admins' })
    ).toBe(true);
  });

  it('lets a member invite when the workspace allows it, never a guest', () => {
    expect(
      canInviteMembers({ role: 'member', invite_permission: 'members' })
    ).toBe(true);
    expect(
      canInviteMembers({ role: 'guest', invite_permission: 'members' })
    ).toBe(false);
  });
});

describe('roleLabel', () => {
  it('reads an agent role as Agent and every other role capitalised', () => {
    expect(roleLabel('app')).toBe('Agent');
    expect(roleLabel('owner')).toBe('Owner');
    expect(roleLabel('guest')).toBe('Guest');
  });
});

describe('assignableRoles', () => {
  it('never offers the agent role, to an owner or an admin', () => {
    expect(assignableRoles('owner')).not.toContain('app');
    expect(assignableRoles('admin')).not.toContain('app');
    expect(assignableRoles('owner')).toContain('owner');
    expect(assignableRoles('admin')).not.toContain('owner');
  });
});

describe('the viewer role', () => {
  it('is read-only and offered as an assignable role', () => {
    expect(isReadOnlyRole('viewer')).toBe(true);
    expect(isReadOnlyRole('member')).toBe(false);
    expect(assignableRoles('admin')).toContain('viewer');
  });

  it('is never offered issue writes or team administration, whatever the team role', () => {
    expect(canWriteIssues('viewer', 'admin')).toBe(false);
    expect(isTeamAdmin('viewer', 'admin')).toBe(false);
    expect(canWriteIssues('member', 'member')).toBe(true);
  });

  it('cannot create teams, invite or manage members', () => {
    expect(canCreateTeam('viewer')).toBe(false);
    expect(canManageMembers('viewer')).toBe(false);
    expect(
      canInviteMembers({ role: 'viewer', invite_permission: 'members' })
    ).toBe(false);
  });
});

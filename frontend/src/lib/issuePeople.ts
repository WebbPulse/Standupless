/**
 * How the people an issue can name read in the interface. Kept out of the
 * components so the list, the detail page and the activity feed resolve an id
 * the same way, and so a component file exports only components.
 */

import { prefersFullNames } from './preferences';
import type {
  MemberRead,
  MemberStatus,
  TeamMemberRead,
  UserStatusRead,
} from '../types/Api';

/** Anyone an issue may be assigned to, from either membership list. */
export type Assignable = Pick<
  MemberRead | TeamMemberRead,
  'user_id' | 'email' | 'display_name' | 'avatar_url' | 'full_name'
> & {
  status?: MemberStatus;
  /** The person's status while it is in force, when the list carries it. */
  user_status?: UserStatusRead | null;
};

/** Whether a person may be offered for new work: anyone not suspended. */
export const isPickable = (person: Assignable): boolean =>
  person.status !== 'suspended';

/**
 * How a person reads: their full name when the viewer asked for full names and
 * one is set, otherwise their username, falling back to their email.
 */
export const personLabel = (person: Assignable | undefined): string => {
  if (person === undefined) return 'Unknown';
  const fullName = person.full_name?.trim() ?? '';
  if (prefersFullNames() && fullName !== '') return fullName;
  return person.display_name ?? person.email;
};

/** A person's avatar image, or null when they show their initials. */
export const personAvatar = (person: Assignable | undefined): string | null =>
  person?.avatar_url ?? null;

/** Resolves a person id to their avatar image against the people the page knows about. */
export const avatarOf = (
  userId: string | null,
  people: Assignable[]
): string | null =>
  userId === null
    ? null
    : personAvatar(people.find((person) => person.user_id === userId));

/** Resolves an assignee id against the people the page knows about. */
export const assigneeLabel = (
  assigneeId: string | null,
  people: Assignable[]
): string =>
  assigneeId === null
    ? 'Unassigned'
    : personLabel(people.find((person) => person.user_id === assigneeId));

/** The name an activity entry reads under when a workspace API key made it. */
export const WORKSPACE_KEY_ACTOR = 'Workspace API key';

/** Names an activity entry's actor, which may be the product, an integration or a workspace key. */
export const actorLabel = (
  actorKind: string,
  actorId: string,
  people: Assignable[]
): string => {
  if (actorKind === 'github') return 'GitHub';
  if (actorKind === 'system') return 'Standupless';
  if (actorKind === 'app') return WORKSPACE_KEY_ACTOR;
  return personLabel(people.find((person) => person.user_id === actorId));
};

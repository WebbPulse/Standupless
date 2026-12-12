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
  UserKind,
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
  /** `app` when this is an agent rather than a person. */
  kind?: UserKind;
  /** Extra handles an agent answers to, when the list carries them. */
  aliases?: string[];
};

/** Whether a pickable entry is an agent rather than a person. */
export const isAgent = (person: Assignable): boolean => person.kind === 'app';

/**
 * The workspace's agents among its members, marked as apps, for the pickers
 * that offer them beside a team's people. A suspended agent is left out.
 */
export const agentsOf = (members: readonly MemberRead[]): Assignable[] =>
  members
    .filter((member) => member.role === 'app' && member.status !== 'suspended')
    .map((member) => ({ ...member, kind: 'app' }));

/** `people` with every agent not already among them appended, so a picker offers both. */
export const withAgents = (
  people: readonly Assignable[],
  agents: readonly Assignable[]
): Assignable[] => {
  const held = new Set(people.map((person) => person.user_id));
  return [...people, ...agents.filter((agent) => !held.has(agent.user_id))];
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

/**
 * Names an activity entry's actor, which may be the product, an integration, an
 * agent or a workspace key. An `app` actor the page knows is an agent and reads
 * under its name; any other `app` actor is a workspace key.
 */
export const actorLabel = (
  actorKind: string,
  actorId: string,
  people: Assignable[]
): string => {
  if (actorKind === 'github') return 'GitHub';
  if (actorKind === 'system') return 'Standupless';
  const actor = people.find((person) => person.user_id === actorId);
  if (actorKind === 'app' && actor === undefined) return WORKSPACE_KEY_ACTOR;
  return personLabel(actor);
};

/** Whether an activity entry's actor is an agent the page knows, rather than a person, the product or a workspace key. */
export const isAgentActor = (
  actorKind: string,
  actorId: string,
  people: readonly Assignable[]
): boolean =>
  actorKind === 'app' && people.some((person) => person.user_id === actorId);

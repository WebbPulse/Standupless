/**
 * The composer's @mention autocomplete and the directory a rendered mention is
 * read against. The server reads a handle as a letter or digit followed by
 * letters, digits, underscores and hyphens, and resolves it against a member's
 * display name with the spaces removed, their email local part, then the
 * aliases an agent was given, and then any handle they gave up in a rename, so
 * the composer inserts the first of those that fits the handle form, or the
 * alias being typed, and a mention written under an alias or an old handle
 * renders as the member's handle today.
 */

import type { MemberRead } from '../types/Api';
import { isPickable, type Assignable } from './issuePeople';

/** The mention being typed: where its `@` sits and what follows it. */
export interface MentionQuery {
  start: number;
  query: string;
}

/** How many people the autocomplete offers at once. */
export const MENTION_LIMIT = 6;

/**
 * The mention the caret is in, or null. The `@` must start the text or follow
 * whitespace, so an email address being typed does not open the list.
 */
export const mentionQuery = (
  text: string,
  caret: number
): MentionQuery | null => {
  const before = text.slice(0, caret);
  const match = /(^|\s)@([\w-]*)$/.exec(before);
  if (match === null) return null;
  const query = match[2] ?? '';
  return { start: caret - query.length - 1, query };
};

/** The shape the server reads a handle in. */
const HANDLE = /^[A-Za-z0-9][A-Za-z0-9_-]{0,38}$/;

/**
 * The handle a person is mentioned by: their display name without spaces when
 * it fits the handle form, else their email's local part, else the local part
 * with the characters a handle cannot hold dropped.
 */
export const mentionHandle = (person: Assignable): string => {
  const display = (person.display_name ?? '').replace(/\s+/g, '');
  if (HANDLE.test(display)) return display;
  const local = person.email.split('@')[0] ?? person.email;
  if (HANDLE.test(local)) return local;
  return local.replace(/[^A-Za-z0-9_-]/g, '');
};

/** The handles a member answers to by name and email, lowercased, display name first. */
const primaryHandles = (member: Assignable): string[] => {
  const display = (member.display_name ?? '').replace(/\s+/g, '').toLowerCase();
  const local = (member.email.split('@')[0] ?? '').trim().toLowerCase();
  return [display, local].filter((handle) => handle !== '');
};

/** The member fields a mention is resolved against. */
type MentionMember = Pick<
  MemberRead,
  'user_id' | 'email' | 'display_name' | 'previous_handles' | 'aliases'
>;

/**
 * Every handle that names each member, lowercased, in the order the server
 * resolves them: everyone's name and email handles, then agents' aliases, then
 * former handles, so an alias never takes a name somebody holds by name or
 * email, and a former handle never takes one somebody holds now.
 *
 * @param members - The workspace's members.
 * @returns Each handle paired with the member it names, earlier pairs winning.
 */
const handlePairs = <Member extends MentionMember>(
  members: readonly Member[]
): [string, Member][] => {
  const pairs: [string, Member][] = [];
  for (const member of members) {
    for (const handle of primaryHandles(member)) pairs.push([handle, member]);
  }
  for (const kind of ['aliases', 'previous_handles'] as const) {
    for (const member of members) {
      for (const handle of member[kind] ?? []) {
        const key = handle.toLowerCase();
        if (key !== '') pairs.push([key, member]);
      }
    }
  }
  return pairs;
};

/**
 * Maps every handle that names a member, lowercased, to the handle they are
 * mentioned by today, the first entry winning in the order the server
 * resolves in.
 *
 * @param members - The workspace's members.
 * @returns The directory.
 */
export const mentionDirectory = (
  members: MentionMember[]
): ReadonlyMap<string, string> => {
  const directory = new Map<string, string>();
  for (const [handle, member] of handlePairs(members)) {
    if (!directory.has(handle)) directory.set(handle, mentionHandle(member));
  }
  return directory;
};

/**
 * Maps every handle that names a member, lowercased, to that member, in the
 * same order {@link mentionDirectory} resolves handles, so a mention's card
 * names the person its label does.
 */
export const mentionMembers = <Member extends MentionMember>(
  members: Member[]
): ReadonlyMap<string, Member> => {
  const found = new Map<string, Member>();
  for (const [handle, member] of handlePairs(members)) {
    if (!found.has(handle)) found.set(handle, member);
  }
  return found;
};

/**
 * The handle to insert for a person given what was typed: the first alias the
 * query starts when it does not start their main handle or name, else their
 * main handle, so typing `@omn` toward an agent's alias `omni` inserts `@omni`.
 *
 * @param person - The person picked.
 * @param query - What was typed after the `@`.
 * @returns The handle to insert, without the `@`.
 */
export const mentionHandleFor = (person: Assignable, query: string): string => {
  const main = mentionHandle(person);
  const term = query.toLowerCase();
  if (term === '') return main;
  const name = (person.display_name ?? '').toLowerCase();
  if (main.toLowerCase().startsWith(term) || name.startsWith(term)) return main;
  const alias = (person.aliases ?? []).find((candidate) =>
    candidate.toLowerCase().startsWith(term)
  );
  return alias ?? main;
};

/** The people whose name, email or alias matches the query, best matches first. */
export const matchPeople = (
  people: Assignable[],
  query: string
): Assignable[] => {
  const term = query.toLowerCase();
  const scored = people.filter(isPickable).flatMap((person) => {
    const name = (person.display_name ?? '').toLowerCase();
    const handle = mentionHandle(person).toLowerCase();
    const aliases = (person.aliases ?? []).map((alias) => alias.toLowerCase());
    if (term === '') return [{ person, score: 1 }];
    if (
      handle.startsWith(term) ||
      name.startsWith(term) ||
      aliases.some((alias) => alias.startsWith(term))
    ) {
      return [{ person, score: 0 }];
    }
    if (
      handle.includes(term) ||
      name.includes(term) ||
      person.email.toLowerCase().includes(term) ||
      aliases.some((alias) => alias.includes(term))
    ) {
      return [{ person, score: 1 }];
    }
    return [];
  });
  return scored
    .sort((a, b) => a.score - b.score)
    .slice(0, MENTION_LIMIT)
    .map((row) => row.person);
};

/** The text with the mention at `query` replaced by the person's handle. */
export const insertMention = (
  text: string,
  query: MentionQuery,
  person: Assignable
): { text: string; caret: number } => {
  const end = query.start + 1 + query.query.length;
  const inserted = `@${mentionHandleFor(person, query.query)} `;
  return {
    text: `${text.slice(0, query.start)}${inserted}${text.slice(end)}`,
    caret: query.start + inserted.length,
  };
};

import { describe, expect, it } from 'vitest';
import {
  insertMention,
  matchPeople,
  mentionDirectory,
  mentionHandle,
  mentionMembers,
  mentionQuery,
} from './mentions';

const people = [
  { user_id: 'u-1', email: 'tyler@example.com', display_name: 'Tyler Webb' },
  { user_id: 'u-2', email: 'sam.lee@example.com', display_name: 'Sam Lee' },
];

describe('mentionQuery', () => {
  it('finds the mention the caret sits in', () => {
    expect(mentionQuery('hey @ty', 7)).toEqual({ start: 4, query: 'ty' });
    expect(mentionQuery('@', 1)).toEqual({ start: 0, query: '' });
  });

  it('ignores an email address being typed', () => {
    expect(mentionQuery('mail a@b', 8)).toBeNull();
  });

  it('closes once a space follows the handle', () => {
    expect(mentionQuery('@tyler ', 7)).toBeNull();
  });
});

describe('matchPeople', () => {
  it('ranks a prefix match first', () => {
    expect(matchPeople(people, 'sam').map((row) => row.user_id)).toEqual([
      'u-2',
    ]);
    expect(matchPeople(people, 'webb').map((row) => row.user_id)).toEqual([
      'u-1',
    ]);
  });

  it('offers everyone for an empty query', () => {
    expect(matchPeople(people, '')).toHaveLength(2);
  });
});

describe('insertMention', () => {
  it('replaces the partial handle with the handle and a space', () => {
    const query = mentionQuery('hi @sa there', 6);
    expect(query).not.toBeNull();
    if (query === null) return;
    const person = people[1];
    if (person === undefined) return;
    expect(insertMention('hi @sa there', query, person)).toEqual({
      text: 'hi @SamLee  there',
      caret: 11,
    });
    expect(mentionHandle(person)).toBe('SamLee');
  });
});

describe('mentionHandle', () => {
  it('prefers the display name over the email local part', () => {
    expect(
      mentionHandle({
        user_id: 'u-3',
        email: 'ada@example.com',
        display_name: 'lovelace',
      })
    ).toBe('lovelace');
  });

  it('falls back to the local part when the display name cannot be a handle', () => {
    expect(
      mentionHandle({
        user_id: 'u-4',
        email: 'grace@example.com',
        display_name: 'Grace: Admiral',
      })
    ).toBe('grace');
  });
});

describe('mentionDirectory', () => {
  it('reads a former handle as the handle the person uses now', () => {
    const directory = mentionDirectory([
      {
        user_id: 'u-1',
        email: 'ada@example.com',
        display_name: 'lovelace',
        previous_handles: ['countess'],
      },
    ]);
    expect(directory.get('countess')).toBe('lovelace');
    expect(directory.get('ada')).toBe('lovelace');
    expect(directory.get('lovelace')).toBe('lovelace');
  });

  it('never lets a former handle take over one somebody holds now', () => {
    const directory = mentionDirectory([
      {
        user_id: 'u-1',
        email: 'ada@example.com',
        display_name: 'lovelace',
        previous_handles: ['grace'],
      },
      { user_id: 'u-2', email: 'grace@example.com', display_name: 'hopper' },
    ]);
    expect(directory.get('grace')).toBe('hopper');
  });
});

describe('agent aliases', () => {
  const agent = {
    user_id: 'a-1',
    email: 'agent-a-1@agents.standupless.invalid',
    display_name: 'omnissiah',
    aliases: ['omni'],
  };

  it('offers an agent for a query that starts one of its aliases', () => {
    expect(
      matchPeople([...people, agent], 'omn').map((row) => row.user_id)
    ).toEqual(['a-1']);
  });

  it('inserts the alias being typed, and the main handle otherwise', () => {
    expect(insertMention('@om', { start: 0, query: 'om' }, agent).text).toBe(
      '@omnissiah '
    );
    expect(
      insertMention('@omni', { start: 0, query: 'omni' }, agent).text
    ).toBe('@omnissiah ');
    const short = { ...agent, aliases: ['bot'] };
    expect(insertMention('@bo', { start: 0, query: 'bo' }, short).text).toBe(
      '@bot '
    );
  });

  it('renders an alias mention as the agent and lets a name or email win', () => {
    const omar = {
      user_id: 'u-3',
      email: 'bot@example.com',
      display_name: 'Omar',
      previous_handles: ['omni'],
    };
    const short = { ...agent, aliases: ['omni', 'bot'] };
    const directory = mentionDirectory([omar, short]);
    expect(directory.get('omni')).toBe('omnissiah');
    expect(directory.get('bot')).toBe('Omar');
    expect(mentionMembers([omar, short]).get('omni')?.user_id).toBe('a-1');
  });
});

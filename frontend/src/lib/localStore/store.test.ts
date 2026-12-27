/**
 * The local store across tabs: one leader bootstraps into IndexedDB, the other
 * tabs follow its broadcasts, leadership passes on close without a second
 * bootstrap, a schema bump discards the old database, another person's
 * database is deleted at start-up, a wipe closes every tab,
 * and eviction under a small budget drops closed work before open work.
 */

import { IDBFactory } from 'fake-indexeddb';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  ChannelHub,
  FakeLocks,
  FakeSource,
  syncIssue,
  type FakeTeam,
} from '../../test/localStore';
import { openLocalDatabase } from './database';
import { LOCAL_STORE_SCHEMA_VERSION, localStoreName } from './names';
import { LocalStore, type LocalStoreOptions } from './store';
import { wipeLocalStores } from './wipe';

const USER = 'user-1';
const WS = 'ws-1';

/**
 * Two teams of open and closed work.
 *
 * @returns The teams, by id.
 */
const twoTeams = (): Record<string, FakeTeam> => ({
  eng: {
    active: [
      syncIssue('e1', 'eng'),
      syncIssue('e2', 'eng'),
      syncIssue('e3', 'eng'),
    ],
    closed: [syncIssue('e9', 'eng', { completed_at: '2026-12-01T00:00:00Z' })],
  },
  ops: {
    active: [syncIssue('o1', 'ops')],
    closed: [syncIssue('o9', 'ops', { cancelled_at: '2026-12-01T00:00:00Z' })],
  },
});

let factory: IDBFactory;
let locks: FakeLocks;
let hub: ChannelHub;
let source: FakeSource;
let stores: LocalStore[];

/**
 * Builds and starts one tab's store.
 *
 * @param overrides - Options to change.
 * @returns The started store.
 */
const openTab = async (
  overrides: Partial<LocalStoreOptions> = {}
): Promise<LocalStore> => {
  const store = new LocalStore({
    userId: USER,
    workspaceId: WS,
    factory,
    locks,
    openChannel: hub.open,
    source,
    now: () => 1000,
    ...overrides,
  });
  stores.push(store);
  await store.start();
  return store;
};

/**
 * Reads what the database holds, through a connection of its own.
 *
 * @returns The ids of the issues stored, sorted.
 */
const storedIssueIds = async (): Promise<string[]> => {
  const db = await openLocalDatabase(factory, localStoreName(USER, WS));
  const snapshot = await db.read();
  db.close();
  return snapshot.issues.map((issue) => issue.id).sort();
};

beforeEach(() => {
  factory = new IDBFactory();
  locks = new FakeLocks();
  hub = new ChannelHub();
  source = new FakeSource(twoTeams());
  stores = [];
});

afterEach(() => {
  for (const store of stores) store.close();
});

describe('LocalStore bootstrap', () => {
  it('lands every visible team’s open work in IndexedDB and leaves closed work out', async () => {
    const store = await openTab();
    await store.whenIdle();

    expect(store.leading).toBe(true);
    expect(await storedIssueIds()).toEqual(['e1', 'e2', 'e3', 'o1']);
    expect(store.mirror.issuesOfTeam('eng')).toHaveLength(3);
    expect(store.mirror.reference?.teams.map((team) => team.id)).toEqual([
      'eng',
      'ops',
    ]);
    expect(store.mirror.teams.get('eng')).toMatchObject({
      cursor: '2026-12-18T00:00:00Z#eng',
      completeness: 'active',
    });
    expect(store.mirror.meta).toMatchObject({
      last_bootstrap_at: 1000,
      access: ['eng', 'ops'],
    });
    expect(source.pageCalls.some((call) => call.includes(':closed:'))).toBe(
      false
    );
  });

  it('asks the browser to persist storage once, across reloads', async () => {
    const persist = vi.fn(() => Promise.resolve(true));
    const first = await openTab({ persist });
    await first.whenIdle();
    first.close();
    const second = await openTab({ persist });
    await second.whenIdle();

    expect(persist).toHaveBeenCalledTimes(1);
  });

  it('does not bootstrap again on reload once a bootstrap finished', async () => {
    const first = await openTab();
    await first.whenIdle();
    first.close();
    const pagesBefore = source.pageCalls.length;

    const second = await openTab();
    await second.whenIdle();

    expect(source.referenceCalls).toBe(1);
    expect(source.pageCalls).toHaveLength(pagesBefore);
    expect(second.mirror.issues.size).toBe(4);
  });

  it('drops an issue write older than the row it holds', async () => {
    const store = await openTab();
    await store.whenIdle();
    const newer = syncIssue('e1', 'eng', { revision: 5, title: 'New' });
    const older = syncIssue('e1', 'eng', { revision: 3, title: 'Old' });

    store.mirror.apply({ kind: 'issues', upsert: [newer], remove: [] });
    const effective = store.mirror.apply({
      kind: 'issues',
      upsert: [older],
      remove: [],
    });

    expect(effective).toEqual({ kind: 'issues', upsert: [], remove: [] });
    expect(store.mirror.issues.get('e1')?.title).toBe('New');
  });
});

describe('LocalStore leadership', () => {
  it('lets only one tab lead and keeps the follower’s mirror in step', async () => {
    const leader = await openTab({ tabId: 'a' });
    const follower = await openTab({ tabId: 'b' });
    await leader.whenIdle();

    expect(leader.leading).toBe(true);
    expect(follower.leading).toBe(false);
    expect(locks.waitingFor(`standupless-store:${USER}:${WS}`)).toBe(1);
    await vi.waitFor(() => {
      expect(follower.mirror.issues.size).toBe(4);
    });
    expect(source.referenceCalls).toBe(1);
  });

  it('hands leadership to another tab on close with no second bootstrap', async () => {
    const leader = await openTab({ tabId: 'a' });
    const follower = await openTab({ tabId: 'b' });
    await leader.whenIdle();
    const pagesBefore = source.pageCalls.length;

    leader.close();
    await vi.waitFor(() => {
      expect(follower.leading).toBe(true);
    });
    await follower.whenIdle();

    expect(source.referenceCalls).toBe(1);
    expect(source.pageCalls).toHaveLength(pagesBefore);
    expect(follower.mirror.issues.size).toBe(4);
  });

  it('finishes only the teams a closed leader left without a cursor', async () => {
    const pending = new FakeSource(twoTeams());
    const leader = await openTab({
      tabId: 'a',
      source: pending,
      bootstrapConcurrency: 1,
    });
    await vi.waitFor(() => {
      expect(leader.mirror.teams.has('eng')).toBe(true);
    });
    leader.close();

    const next = await openTab({ tabId: 'b', source: pending });
    await next.whenIdle();

    expect(pending.pageCalls.filter((call) => call.startsWith('eng:'))).toEqual(
      ['eng:active:', 'eng:active:2']
    );
    expect(next.mirror.teams.get('ops')?.cursor).toBe(
      '2026-12-18T00:00:00Z#ops'
    );
    expect(await storedIssueIds()).toEqual(['e1', 'e2', 'e3', 'o1']);
  });

  it('reads a team’s closed work when a follower’s view asks for it', async () => {
    const leader = await openTab({ tabId: 'a' });
    const follower = await openTab({ tabId: 'b' });
    await leader.whenIdle();

    await follower.requestClosed('eng');
    await vi.waitFor(() => {
      expect(follower.mirror.issues.has('e9')).toBe(true);
    });

    expect(leader.mirror.teams.get('eng')?.completeness).toBe('full');
    expect(await storedIssueIds()).toContain('e9');
  });

  it('ignores a broadcast that does not parse', async () => {
    const leader = await openTab({ tabId: 'a' });
    const follower = await openTab({ tabId: 'b' });
    await leader.whenIdle();
    await vi.waitFor(() => {
      expect(follower.mirror.issues.size).toBe(4);
    });

    hub
      .open(`standupless-store:${USER}:${WS}:changes`)
      .post({ type: 'change', change: { kind: 'issues', upsert: [{}] } });
    await Promise.resolve();

    expect(follower.mirror.issues.size).toBe(4);
  });
});

describe('LocalStore schema and wipe', () => {
  it('discards a database written under an older schema version', async () => {
    const oldName = localStoreName(USER, WS, LOCAL_STORE_SCHEMA_VERSION - 1);
    const old = await openLocalDatabase(factory, oldName);
    await old.write({ putIssues: [syncIssue('stale', 'eng')] });
    old.close();

    const store = await openTab();
    await store.whenIdle();

    const names = (await factory.databases()).map((info) => info.name);
    expect(names).not.toContain(oldName);
    expect(names).toContain(localStoreName(USER, WS));
    expect(store.mirror.issues.has('stale')).toBe(false);
  });

  it('deletes another person’s database at start-up and keeps this person’s other workspaces', async () => {
    const otherName = localStoreName('other-user', WS);
    const other = await openLocalDatabase(factory, otherName);
    await other.write({ putIssues: [syncIssue('theirs', 'eng')] });
    other.close();
    const elsewhere = localStoreName(USER, 'ws-2');
    (await openLocalDatabase(factory, elsewhere)).close();

    const store = await openTab();
    await store.whenIdle();

    const names = (await factory.databases()).map((info) => info.name);
    expect(names).not.toContain(otherName);
    expect(names).toContain(elsewhere);
    expect(names).toContain(localStoreName(USER, WS));
    expect(store.mirror.issues.has('theirs')).toBe(false);
  });

  it('leaves a second tab of the same person open at start-up', async () => {
    const first = await openTab({ tabId: 'a' });
    await first.whenIdle();
    const second = await openTab({ tabId: 'b' });
    await second.whenIdle();

    expect(first.mirror.issues.size).toBe(4);
    expect(second.mirror.issues.size).toBe(4);
    expect(first.leading).toBe(true);
  });

  it('closes every tab’s store and deletes its database on a wipe', async () => {
    const leader = await openTab({ tabId: 'a' });
    const follower = await openTab({ tabId: 'b' });
    await leader.whenIdle();

    const deleted = await wipeLocalStores({ factory, openChannel: hub.open });

    expect(deleted).toEqual([localStoreName(USER, WS)]);
    expect(await factory.databases()).toEqual([]);
    expect(leader.mirror.issues.size).toBe(0);
    expect(follower.mirror.issues.size).toBe(0);
    expect(leader.leading).toBe(false);
  });
});

describe('LocalStore eviction', () => {
  it('drops closed work before open work and keeps what a view holds', async () => {
    const store = await openTab({ budgetBytes: Number.MAX_SAFE_INTEGER });
    await store.whenIdle();
    await store.requestClosed('eng');
    await store.requestClosed('ops');
    expect(store.mirror.issues.size).toBe(6);

    const release = store.hold({ team_ids: ['ops'], issue_ids: [] });
    const tight = await openTab({ tabId: 'tight', budgetBytes: 1 });
    expect(tight.leading).toBe(false);
    release();
    store.close();
    await vi.waitFor(() => {
      expect(tight.leading).toBe(true);
    });
    await tight.whenIdle();

    expect(tight.mirror.issues.has('e1')).toBe(true);
    expect(tight.mirror.issues.has('o1')).toBe(true);
    expect(tight.mirror.issues.has('e9')).toBe(false);
    expect(tight.mirror.issues.has('o9')).toBe(false);
    expect(tight.mirror.teams.get('eng')?.completeness).toBe('active');
  });

  it('never drops a closed team a view holds open', async () => {
    const store = await openTab({ budgetBytes: 1 });
    await store.whenIdle();
    store.hold({ team_ids: ['eng'], issue_ids: [] });

    await store.requestClosed('eng');

    expect(store.mirror.issues.has('e9')).toBe(true);
    expect(store.mirror.teams.get('eng')?.completeness).toBe('full');
  });
});

describe('LocalStore bodies', () => {
  it('caches a description by issue and body version', async () => {
    const store = await openTab();
    await store.whenIdle();

    await store.rememberBody('e1', 'v2', 'Hello');

    expect(store.readBody('e1', 'v2')).toBe('Hello');
    expect(store.readBody('e1', 'v1')).toBeNull();
  });

  it('hands a follower’s description to the leader to write', async () => {
    const leader = await openTab({ tabId: 'a' });
    const follower = await openTab({ tabId: 'b' });
    await leader.whenIdle();

    await follower.rememberBody('e1', 'v1', 'From follower');

    await vi.waitFor(() => {
      expect(leader.readBody('e1', 'v1')).toBe('From follower');
    });
  });
});

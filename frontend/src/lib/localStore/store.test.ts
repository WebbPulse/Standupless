/**
 * The local store across tabs: one leader bootstraps into IndexedDB, the other
 * tabs follow its broadcasts, leadership passes on close without a second
 * bootstrap, a schema bump discards the old database, another person's
 * database is deleted at start-up, a wipe closes every tab,
 * eviction under a small budget drops closed work before open work, the
 * leader keeps the store current from the change feed, and two tabs editing
 * one issue converge on the server's row.
 */

import { IDBFactory } from 'fake-indexeddb';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  ChannelHub,
  FakeLocks,
  FakeSource,
  FakeTriggers,
  syncChanges,
  syncIssue,
  syncReference,
  type FakeTeam,
} from '../../test/localStore';
import { BODIES_STORE, openLocalDatabase } from './database';
import { estimateBytes } from './eviction';
import {
  LOCAL_STORE_SCHEMA_VERSION,
  changeChannelName,
  leaderLockName,
  localStoreName,
} from './names';
import { PULL_FALLBACK_DOWN_MS } from './puller';
import type { IssueRead } from '../../types/Api';
import {
  LocalStore,
  type IssueWriteTransport,
  type LocalStoreOptions,
} from './store';
import { StoreMessageSchema, type SyncIssue } from './types';
import type { IssueFieldPatch } from './writes';
import {
  discardLostWorkspaces,
  listLocalStores,
  registerLocalStore,
  wipeLocalStores,
} from './wipe';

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
 * Opens a database the way a frozen tab holds it: the connection ignores every
 * request to close.
 *
 * @param name - The database name.
 * @returns The connection, for the test to close when the tab wakes.
 */
const holdFrozen = (name: string): Promise<IDBDatabase> =>
  new Promise((resolve, reject) => {
    const request = factory.open(name);
    request.onsuccess = () => {
      resolve(request.result);
    };
    request.onerror = () => {
      reject(request.error ?? new Error(`Could not open ${name}`));
    };
  });

/**
 * The databases the factory holds.
 *
 * @returns Their names.
 */
const databaseNames = async (): Promise<(string | undefined)[]> =>
  (await factory.databases()).map((info) => info.name);

/**
 * Holds the leader lock as a tab still closing does, so no store can lead yet.
 *
 * @returns Releases the lock.
 */
const holdLeaderLock = (): (() => void) => {
  let release: () => void = () => undefined;
  const closing = new Promise<void>((resolve) => {
    release = resolve;
  });
  void locks.request(
    leaderLockName(USER, WS),
    { signal: new AbortController().signal },
    () => closing
  );
  return release;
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

/**
 * Reads the description keys the database holds, through a connection of its own.
 *
 * @returns The keys of the descriptions stored, sorted.
 */
const storedBodyKeys = async (): Promise<string[]> => {
  const db = await openLocalDatabase(factory, localStoreName(USER, WS));
  const snapshot = await db.read();
  db.close();
  return snapshot.bodies.map((entry) => entry.key).sort();
};

/**
 * Runs one request against the stored descriptions as they are on disk,
 * without the store's own parsing.
 *
 * @param run - Makes the request.
 * @returns The request's result.
 */
const onStoredBodies = <T>(
  run: (bodies: IDBObjectStore) => IDBRequest<T>
): Promise<T> =>
  new Promise((resolve, reject) => {
    const open = factory.open(localStoreName(USER, WS));
    open.onerror = () => {
      reject(open.error ?? new Error('Could not open the store'));
    };
    open.onsuccess = () => {
      const db = open.result;
      const transaction = db.transaction(BODIES_STORE, 'readwrite');
      const request = run(transaction.objectStore(BODIES_STORE));
      transaction.oncomplete = () => {
        db.close();
        resolve(request.result);
      };
      transaction.onerror = () => {
        db.close();
        reject(transaction.error ?? new Error('The request failed'));
      };
    };
  });

/**
 * Opens a leading tab that caches a description of a closed issue in `ops`
 * and then evicts the issue's row, keeping the description.
 *
 * @returns The store.
 */
const openWithEvictedRow = async (): Promise<LocalStore> => {
  const ops = source.teams['ops'];
  if (ops === undefined) throw new Error('ops is missing');
  ops.closed = [
    syncIssue('o9', 'ops', {
      cancelled_at: '2026-12-01T00:00:00Z',
      title: 'x'.repeat(4000),
    }),
  ];
  const first = await openTab();
  await first.whenIdle();
  await first.requestClosed('ops');
  await first.rememberBody('o9', 'v1', 'Ops secret');
  await first.rememberBody('e1', 'v1', 'Eng note');
  const held = [
    ...first.mirror.issues.values(),
    ...first.mirror.bodies.values(),
  ].reduce((sum, value) => sum + estimateBytes(value), 0);
  first.close();

  const store = await openTab({ budgetBytes: held - 1000 });
  await store.whenIdle();
  expect(store.mirror.issues.has('o9')).toBe(false);
  expect(store.readBody('o9', 'v1')).toBe('Ops secret');
  expect(await storedBodyKeys()).toEqual(['e1:v1', 'o9:v1']);
  return store;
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

  it('reads closed work asked for before the reloaded tab leads', async () => {
    const before = await openTab({ tabId: 'a' });
    await before.whenIdle();
    before.close();
    const release = holdLeaderLock();
    const reloaded = await openTab({ tabId: 'b' });

    await reloaded.requestClosed('eng');
    expect(reloaded.leading).toBe(false);
    release();

    await vi.waitFor(() => {
      expect(reloaded.mirror.teams.get('eng')?.completeness).toBe('full');
    });
    expect(await storedIssueIds()).toContain('e9');
    expect(reloaded.mirror.teams.get('ops')?.completeness).toBe('active');
  });

  it('asks the next leader again for closed work no leader heard of', async () => {
    const before = await openTab({ tabId: 'a' });
    await before.whenIdle();
    before.close();
    const release = holdLeaderLock();
    const next = await openTab({ tabId: 'b' });
    const follower = await openTab({ tabId: 'c' });

    await follower.requestClosed('eng');
    release();

    await vi.waitFor(() => {
      expect(follower.mirror.issues.has('e9')).toBe(true);
    });
    expect(next.leading).toBe(true);
    expect(follower.leading).toBe(false);
  });

  it('does not ask a later leader for closed work already read', async () => {
    const leader = await openTab({ tabId: 'a' });
    const follower = await openTab({ tabId: 'b' });
    await leader.whenIdle();
    await follower.requestClosed('eng');
    await vi.waitFor(() => {
      expect(follower.mirror.teams.get('eng')?.completeness).toBe('full');
    });
    const pagesBefore = source.pageCalls.length;
    const viewedAt = follower.mirror.teams.get('eng')?.last_viewed_at;

    leader.close();
    await vi.waitFor(() => {
      expect(follower.leading).toBe(true);
    });
    await follower.whenIdle();

    expect(source.pageCalls).toHaveLength(pagesBefore);
    expect(follower.mirror.teams.get('eng')?.last_viewed_at).toBe(viewedAt);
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

    await vi.waitFor(async () => {
      expect(await databaseNames()).not.toContain(oldName);
    });
    expect(await databaseNames()).toContain(localStoreName(USER, WS));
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

    await vi.waitFor(async () => {
      expect(await databaseNames()).not.toContain(otherName);
    });
    const names = await databaseNames();
    expect(names).toContain(elsewhere);
    expect(names).toContain(localStoreName(USER, WS));
    expect(store.mirror.issues.has('theirs')).toBe(false);
  });

  it.each([
    ['another person’s database', localStoreName('other-user', WS)],
    [
      'an older schema version',
      localStoreName(USER, WS, LOCAL_STORE_SCHEMA_VERSION - 1),
    ],
  ])(
    'opens and saves while a frozen tab holds %s, which goes once the tab lets go',
    async (_, heldName) => {
      const old = await openLocalDatabase(factory, heldName);
      await old.write({ putIssues: [syncIssue('theirs', 'eng')] });
      old.close();
      registerLocalStore(heldName);
      const frozen = await holdFrozen(heldName);

      const store = await openTab();
      await store.whenIdle();

      expect(await storedIssueIds()).toEqual(['e1', 'e2', 'e3', 'o1']);
      expect(store.mirror.issues.has('theirs')).toBe(false);
      expect(await listLocalStores(factory)).toContain(heldName);

      frozen.close();
      await vi.waitFor(async () => {
        expect(await listLocalStores(factory)).toEqual([
          localStoreName(USER, WS),
        ]);
      });
    }
  );

  it('keeps its own database listed when a wipe a frozen tab held up finishes as it opens', async () => {
    const name = localStoreName(USER, WS);
    (await openLocalDatabase(factory, name)).close();
    registerLocalStore(name);
    const frozen = await holdFrozen(name);
    const wiped = wipeLocalStores({ factory, openChannel: hub.open });
    await vi.waitFor(async () => {
      expect(await listLocalStores(factory)).toEqual([name]);
    });

    const opening = openTab();
    frozen.close();
    await wiped;
    await opening;

    const unlisted = Object.assign(factory, { databases: undefined });
    expect(await listLocalStores(unlisted)).toEqual([name]);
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

describe('LocalStore lost access', () => {
  /** Writes what a first load cut off partway leaves: a page of a team's issues and no record of the team. */
  const leaveCutOffLoad = async (): Promise<void> => {
    const db = await openLocalDatabase(factory, localStoreName(USER, WS));
    await db.write({ putIssues: [syncIssue('x1', 'lost')] });
    db.close();
  };

  it('drops the rows of a lost team whose first load was cut off', async () => {
    await leaveCutOffLoad();

    const store = await openTab();
    await store.whenIdle();

    expect(await storedIssueIds()).toEqual(['e1', 'e2', 'e3', 'o1']);
    expect(store.mirror.issues.has('x1')).toBe(false);
  });

  it('drops them on a pull when the store was already bootstrapped', async () => {
    const first = await openTab();
    await first.whenIdle();
    first.close();
    await leaveCutOffLoad();
    const store = await openTab();
    await store.whenIdle();
    expect(store.mirror.issues.has('x1')).toBe(true);

    await store.pull();

    expect(await storedIssueIds()).toEqual(['e1', 'e2', 'e3', 'o1']);
    expect(store.mirror.issues.has('x1')).toBe(false);
  });

  it('keeps them on a pull that says the team can be read, until it loads again', async () => {
    const first = await openTab();
    await first.whenIdle();
    first.close();
    await leaveCutOffLoad();
    const store = await openTab();
    await store.whenIdle();
    source.teams['lost'] = { active: [syncIssue('x1', 'lost')], closed: [] };
    source.feed.push(
      syncChanges({
        teams: [
          { team_id: 'eng', cursor: 'c2' },
          { team_id: 'ops', cursor: 'c2' },
        ],
        teams_added: ['lost'],
      })
    );
    const seen: boolean[] = [];
    const stop = store.mirror.subscribe(() => {
      seen.push(store.mirror.issues.has('x1'));
    });

    await store.pull();
    stop();

    expect(seen.length).toBeGreaterThan(0);
    expect(seen).not.toContain(false);
    expect(await storedIssueIds()).toEqual(['e1', 'e2', 'e3', 'o1', 'x1']);
  });

  it('closes and empties the store of a lost workspace, and no other', async () => {
    const lost = await openTab();
    const kept = await openTab({ workspaceId: 'ws-2' });
    await lost.whenIdle();
    await kept.whenIdle();

    await discardLostWorkspaces(USER, ['ws-2'], {
      factory,
      openChannel: hub.open,
    });

    await vi.waitFor(() => {
      expect(lost.mirror.issues.size).toBe(0);
    });
    expect(lost.leading).toBe(false);
    expect(kept.mirror.issues.size).toBe(4);
    expect(kept.leading).toBe(true);
    expect((await factory.databases()).map((info) => info.name)).toEqual([
      localStoreName(USER, 'ws-2'),
    ]);
  });

  it('keeps every row of the teams still readable when a pull drops another team', async () => {
    const first = await openTab();
    await first.whenIdle();
    first.close();
    const db = await openLocalDatabase(factory, localStoreName(USER, WS));
    await db.write({ putIssues: [syncIssue('w1', 'web')] });
    db.close();
    const store = await openTab();
    await store.whenIdle();
    source.feed.push(
      syncChanges({
        teams: [{ team_id: 'eng', cursor: 'c-2' }],
        teams_removed: ['ops'],
        teams_added: ['web'],
      })
    );
    vi.spyOn(source, 'issuePage').mockReturnValue(
      new Promise<never>(() => undefined)
    );

    void store.pull();

    await vi.waitFor(() => {
      expect(store.mirror.issues.has('o1')).toBe(false);
    });
    expect([...store.mirror.issues.keys()].sort()).toEqual([
      'e1',
      'e2',
      'e3',
      'w1',
    ]);
    expect(await storedIssueIds()).toEqual(['e1', 'e2', 'e3', 'w1']);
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

  it('stores every description under its issue’s team', async () => {
    const store = await openTab();
    await store.whenIdle();

    await store.rememberBody('e1', 'v1', 'Eng note');
    await store.rememberBody('o1', 'v1', 'Ops note');

    expect(await onStoredBodies((bodies) => bodies.getAll())).toMatchObject([
      { id: 'e1', team_id: 'eng' },
      { id: 'o1', team_id: 'ops' },
    ]);
  });

  it('stores nothing for an issue it does not hold', async () => {
    const store = await openTab();
    await store.whenIdle();

    await store.rememberBody('unknown', 'v1', 'No team');

    expect(store.readBody('unknown', 'v1')).toBeNull();
    expect(await onStoredBodies((bodies) => bodies.count())).toBe(0);
  });

  it('leaves out another tab’s description of an issue the leader does not hold', async () => {
    const leader = await openTab();
    await leader.whenIdle();
    const entry = { body_version: 'v1', body: 'Text', last_read_at: 1 };

    hub.open(changeChannelName(USER, WS)).post({
      type: 'propose-bodies',
      upsert: [
        { ...entry, key: 'gone:v1', id: 'gone', team_id: 'ops' },
        { ...entry, key: 'e1:v1', id: 'e1', team_id: 'ops' },
      ],
    });

    await vi.waitFor(() => {
      expect(leader.mirror.bodies.get('e1:v1')?.team_id).toBe('eng');
    });
    expect(leader.mirror.bodies.has('gone:v1')).toBe(false);
    expect(await storedBodyKeys()).toEqual(['e1:v1']);
  });

  it('deletes stored descriptions that name no team, without another bootstrap', async () => {
    const first = await openTab();
    await first.whenIdle();
    await first.rememberBody('e1', 'v1', 'Eng note');
    first.close();
    await onStoredBodies((bodies) =>
      bodies.put({
        key: 'o1:v1',
        id: 'o1',
        body_version: 'v1',
        body: 'Ops secret',
        last_read_at: 1,
      })
    );
    const pagesBefore = source.pageCalls.length;

    const store = await openTab();
    await store.whenIdle();

    expect(await onStoredBodies((bodies) => bodies.getAllKeys())).toEqual([
      'e1:v1',
    ]);
    expect(store.readBody('e1', 'v1')).toBe('Eng note');
    expect(source.pageCalls).toHaveLength(pagesBefore);
  });
});

describe('LocalStore change pull', () => {
  const CURSOR = '2026-12-18T00:00:00Z';

  it('sends the cursor held for each team and the reference tag', async () => {
    const store = await openTab();
    await store.whenIdle();

    await store.pull();

    expect(source.changeCalls).toEqual([
      {
        cursors: { eng: `${CURSOR}#eng`, ops: `${CURSOR}#ops` },
        reference_etag: 'etag-1',
      },
    ]);
  });

  it('applies changed and removed rows, advances the cursor and tells the followers', async () => {
    const leader = await openTab({ tabId: 'a' });
    const follower = await openTab({ tabId: 'b' });
    await leader.whenIdle();
    source.feed.push(
      syncChanges({
        teams: [
          {
            team_id: 'eng',
            cursor: 'c2',
            issues: [syncIssue('e1', 'eng', { revision: 2, title: 'Moved' })],
            removed_ids: ['e2'],
          },
          { team_id: 'ops', cursor: 'c2-ops' },
        ],
      })
    );

    await leader.pull();
    await vi.waitFor(() => {
      expect(follower.mirror.issues.has('e2')).toBe(false);
    });

    expect(leader.mirror.issues.get('e1')?.title).toBe('Moved');
    expect(follower.mirror.issues.get('e1')?.title).toBe('Moved');
    expect(await storedIssueIds()).toEqual(['e1', 'e3', 'o1']);
    expect(leader.mirror.teams.get('eng')?.cursor).toBe('c2');
    await leader.pull();
    expect(source.changeCalls[1]?.cursors).toEqual({
      eng: 'c2',
      ops: 'c2-ops',
    });
  });

  it('never lets a stale delta row overwrite a newer one', async () => {
    const store = await openTab();
    await store.whenIdle();
    source.feed.push(
      syncChanges({
        teams: [
          {
            team_id: 'eng',
            cursor: 'c2',
            issues: [syncIssue('e1', 'eng', { revision: 5, title: 'New' })],
          },
        ],
      }),
      syncChanges({
        teams: [
          {
            team_id: 'eng',
            cursor: 'c3',
            issues: [syncIssue('e1', 'eng', { revision: 4, title: 'Old' })],
          },
        ],
      })
    );

    await store.pull();
    await store.pull();

    expect(store.mirror.issues.get('e1')?.title).toBe('New');
    expect(store.mirror.issues.get('e1')?.revision).toBe(5);
  });

  it('applies every change made during a gap exactly once across overlapping re-reads', async () => {
    const triggers = new FakeTriggers(false);
    const store = await openTab({ triggers });
    await store.whenIdle();
    const gap = [
      syncIssue('e1', 'eng', { revision: 2, title: 'First' }),
      syncIssue('n1', 'eng', { revision: 1, title: 'Created' }),
    ];
    source.feed.push(
      syncChanges({
        teams: [{ team_id: 'eng', cursor: 'c2', issues: gap }],
      }),
      syncChanges({
        teams: [
          {
            team_id: 'eng',
            cursor: 'c3',
            issues: [
              ...gap,
              syncIssue('e3', 'eng', { revision: 2, title: 'Later' }),
            ],
          },
        ],
      })
    );
    const posted = hub.posted.length;

    triggers.setHealthy(true);
    await store.whenIdle();
    await store.pull();

    const upserted = hub.posted.slice(posted).flatMap(({ message }) => {
      const parsed = StoreMessageSchema.safeParse(message);
      return parsed.success &&
        parsed.data.type === 'change' &&
        parsed.data.change.kind === 'issues'
        ? parsed.data.change.upsert.map((row) => row.id)
        : [];
    });
    expect(upserted.sort()).toEqual(['e1', 'e3', 'n1']);
    expect(store.mirror.issues.get('e1')?.title).toBe('First');
    expect(store.mirror.issues.get('n1')?.title).toBe('Created');
    expect(store.mirror.teams.get('eng')?.cursor).toBe('c3');
  });

  it('purges every row, description and the cursor of a team it can no longer read', async () => {
    const store = await openTab();
    await store.whenIdle();
    await store.rememberBody('o1', 'v1', 'Ops secret');
    await store.rememberBody('e1', 'v1', 'Eng note');
    source.feed.push(
      syncChanges({
        teams: [{ team_id: 'eng', cursor: 'c2' }],
        teams_removed: ['ops'],
      })
    );

    await store.pull();

    expect(store.mirror.issuesOfTeam('ops')).toEqual([]);
    expect(store.mirror.teams.has('ops')).toBe(false);
    expect(store.mirror.meta?.access).toEqual(['eng']);
    expect(await storedIssueIds()).toEqual(['e1', 'e2', 'e3']);
    expect(store.readBody('o1', 'v1')).toBeNull();
    expect(store.readBody('e1', 'v1')).toBe('Eng note');
    expect(await storedBodyKeys()).toEqual(['e1:v1']);
  });

  it('purges a removed team’s description whose issue row was already evicted', async () => {
    const store = await openWithEvictedRow();
    source.feed.push(
      syncChanges({
        teams: [{ team_id: 'eng', cursor: 'c2' }],
        teams_removed: ['ops'],
      })
    );

    await store.pull();

    expect(store.readBody('o9', 'v1')).toBeNull();
    expect(store.readBody('e1', 'v1')).toBe('Eng note');
    expect(await onStoredBodies((bodies) => bodies.getAllKeys())).toEqual([
      'e1:v1',
    ]);
  });

  it('drops the description of a removed issue whose row was already evicted', async () => {
    const store = await openWithEvictedRow();
    source.feed.push(
      syncChanges({
        teams: [
          { team_id: 'eng', cursor: 'c2' },
          { team_id: 'ops', cursor: 'c2', removed_ids: ['o9'] },
        ],
      })
    );

    await store.pull();

    expect(await storedBodyKeys()).toEqual(['e1:v1']);
  });

  it('keeps a moved issue’s description under its new team', async () => {
    const store = await openTab();
    await store.whenIdle();
    await store.rememberBody('o1', 'v1', 'Moved note');
    source.feed.push(
      syncChanges({
        teams: [
          {
            team_id: 'eng',
            cursor: 'c2',
            issues: [syncIssue('o1', 'eng', { revision: 2 })],
          },
        ],
        teams_removed: ['ops'],
      })
    );
    await store.pull();

    expect(store.readBody('o1', 'v1')).toBe('Moved note');
    expect(await onStoredBodies((bodies) => bodies.getAll())).toMatchObject([
      { id: 'o1', team_id: 'eng' },
    ]);

    source.feed.push(syncChanges({ teams_removed: ['eng'] }));
    await store.pull();

    expect(store.readBody('o1', 'v1')).toBeNull();
    expect(await storedBodyKeys()).toEqual([]);
  });

  it('drops a description only a follower holds when its team is removed', async () => {
    const leader = await openTab({ tabId: 'a' });
    const follower = await openTab({ tabId: 'b' });
    await leader.whenIdle();
    follower.mirror.apply({
      kind: 'bodies',
      upsert: [
        {
          key: 'o1:v1',
          id: 'o1',
          team_id: 'ops',
          body_version: 'v1',
          body: 'Ops secret',
          last_read_at: 1,
        },
      ],
      remove: [],
    });
    source.feed.push(syncChanges({ teams_removed: ['ops'] }));

    await leader.pull();

    await vi.waitFor(() => {
      expect(follower.mirror.teams.has('ops')).toBe(false);
    });
    expect(follower.readBody('o1', 'v1')).toBeNull();
  });

  it('drops descriptions of issues a resync no longer reads', async () => {
    const store = await openTab();
    await store.whenIdle();
    await store.rememberBody('e1', 'v1', 'Kept');
    await store.rememberBody('e2', 'v1', 'Gone');
    await store.rememberBody('o1', 'v1', 'Ops note');
    const eng = source.teams['eng'];
    if (eng === undefined) throw new Error('eng is missing');
    eng.active = [syncIssue('e1', 'eng')];
    source.feed.push(
      syncChanges({
        teams: [{ team_id: 'eng', cursor: 'stale', resync_required: true }],
      })
    );

    await store.pull();

    expect(await storedBodyKeys()).toEqual(['e1:v1', 'o1:v1']);
  });

  it('drops descriptions of teams a repeated bootstrap no longer lists', async () => {
    const first = await openTab();
    await first.whenIdle();
    await first.rememberBody('o1', 'v1', 'Ops secret');
    await first.rememberBody('e1', 'v1', 'Eng note');
    first.close();
    const db = await openLocalDatabase(factory, localStoreName(USER, WS));
    await db.write({ deleteTeamIds: ['eng'] });
    db.close();
    delete source.teams['ops'];

    const store = await openTab();
    await store.whenIdle();

    expect(store.readBody('o1', 'v1')).toBeNull();
    expect(await storedBodyKeys()).toEqual(['e1:v1']);
  });

  it('bootstraps a team it can newly read and replaces the reference', async () => {
    const store = await openTab();
    await store.whenIdle();
    source.teams['new'] = { active: [syncIssue('n1', 'new')], closed: [] };
    source.feed.push(
      syncChanges({
        teams: [
          { team_id: 'eng', cursor: 'c2' },
          { team_id: 'ops', cursor: 'c2' },
        ],
        teams_added: ['new'],
        reference: syncReference(['eng', 'ops', 'new'], 'etag-2'),
      })
    );

    await store.pull();

    expect(store.mirror.issuesOfTeam('new').map((issue) => issue.id)).toEqual([
      'n1',
    ]);
    expect(store.mirror.teams.get('new')?.cursor).toBe(`${CURSOR}#new`);
    expect(store.mirror.reference?.etag).toBe('etag-2');
    expect(store.mirror.meta).toMatchObject({
      reference_etag: 'etag-2',
      access: ['eng', 'ops', 'new'],
    });
  });

  it('bootstraps only the team the feed asks to resync, dropping rows the gap removed', async () => {
    const store = await openTab();
    await store.whenIdle();
    await store.requestClosed('eng');
    const team = source.teams['eng'];
    if (team === undefined) throw new Error('eng is missing');
    team.active = [
      syncIssue('e1', 'eng', { revision: 3 }),
      syncIssue('e4', 'eng'),
    ];
    const opsPagesBefore = source.pageCalls.filter((call) =>
      call.startsWith('ops:')
    ).length;
    source.feed.push(
      syncChanges({
        teams: [
          { team_id: 'eng', cursor: 'stale', resync_required: true },
          { team_id: 'ops', cursor: 'c2' },
        ],
      })
    );

    await store.pull();

    expect(
      store.mirror
        .issuesOfTeam('eng')
        .map((issue) => issue.id)
        .sort()
    ).toEqual(['e1', 'e4']);
    expect(store.mirror.issuesOfTeam('ops')).toHaveLength(1);
    expect(store.mirror.teams.get('eng')).toMatchObject({
      cursor: `${CURSOR}#eng`,
      completeness: 'active',
    });
    expect(
      source.pageCalls.filter((call) => call.startsWith('ops:'))
    ).toHaveLength(opsPagesBefore);
  });

  it('shows a change within one fallback interval while the socket is down', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    try {
      const triggers = new FakeTriggers(false);
      const store = await openTab({ triggers });
      await store.whenIdle();
      source.feed.push(
        syncChanges({
          teams: [
            {
              team_id: 'eng',
              cursor: 'c2',
              issues: [
                syncIssue('e1', 'eng', { revision: 2, title: 'Polled' }),
              ],
            },
          ],
        })
      );

      await vi.advanceTimersByTimeAsync(PULL_FALLBACK_DOWN_MS);
      await store.whenIdle();

      expect(store.mirror.issues.get('e1')?.title).toBe('Polled');
    } finally {
      vi.useRealTimers();
    }
  });

  it('pulls only in the leading tab', async () => {
    const leader = await openTab({ tabId: 'a', triggers: new FakeTriggers() });
    const follower = await openTab({
      tabId: 'b',
      triggers: new FakeTriggers(),
    });
    await leader.whenIdle();
    await follower.pull();

    expect(source.changeCalls).toHaveLength(1);
  });
});

describe('LocalStore issue edits', () => {
  /** The issue rows a fake server holds, written by each PATCH in the order it arrives. */
  class FakeIssueServer {
    private readonly rows = new Map<string, SyncIssue>();
    private writes = 0;

    /**
     * Builds the server over the rows the store bootstraps.
     *
     * @param initial - The rows it starts with.
     */
    constructor(initial: readonly SyncIssue[]) {
      for (const row of initial) this.rows.set(row.id, row);
    }

    /**
     * Writes a patch, queues the new row on the change feed, and answers it.
     *
     * @param issueId - The issue.
     * @param patch - The fields written.
     * @returns The row as written, without its revision.
     */
    send = (issueId: string, patch: IssueFieldPatch): Promise<IssueRead> => {
      const held = this.rows.get(issueId);
      if (held === undefined) return Promise.reject(new Error('missing'));
      this.writes += 1;
      const row: SyncIssue = {
        ...held,
        ...patch,
        revision: held.revision + 1,
        updated_at: `2026-12-20T00:0${String(this.writes)}:00Z`,
      };
      this.rows.set(issueId, row);
      source.feed.push(
        syncChanges({
          teams: [
            {
              team_id: row.team_id,
              cursor: `c-${String(this.writes)}`,
              issues: [row],
            },
          ],
        })
      );
      const { revision: _revision, ...answer } = row;
      return Promise.resolve({ ...answer, body: null });
    };

    /**
     * The row as the server holds it now.
     *
     * @param issueId - The issue.
     * @returns The row.
     */
    row(issueId: string): SyncIssue | undefined {
      return this.rows.get(issueId);
    }
  }

  /**
   * The write transport over a fake server, collecting notices.
   *
   * @param server - The server.
   * @param notices - Where notices go.
   * @returns The transport.
   */
  const transport = (
    server: FakeIssueServer,
    notices: string[] = []
  ): IssueWriteTransport => ({
    send: server.send,
    isOnline: () => true,
    notify: (message) => {
      notices.push(message);
    },
  });

  it('converges two tabs editing the same issue on the server’s final row', async () => {
    const server = new FakeIssueServer(twoTeams()['eng']?.active ?? []);
    const leader = await openTab({ tabId: 'a', writes: transport(server) });
    const follower = await openTab({ tabId: 'b', writes: transport(server) });
    await leader.whenIdle();

    const fromLeader = leader.writeIssue('e1', { priority: 'urgent' });
    const fromFollower = follower.writeIssue('e1', {
      priority: 'high',
      assignee_id: 'user-2',
    });
    expect(leader.mirror.visibleIssue('e1')?.priority).toBe('urgent');
    expect(follower.mirror.visibleIssue('e1')?.priority).toBe('high');
    expect(await fromLeader).toMatchObject({ ok: true });
    expect(await fromFollower).toMatchObject({ ok: true });

    const final = server.row('e1');
    await vi.waitFor(async () => {
      await leader.whenIdle();
      expect(follower.mirror.issues.get('e1')).toEqual(final);
    });
    expect(final).toMatchObject({ priority: 'high', assignee_id: 'user-2' });
    expect(leader.mirror.visibleIssue('e1')).toEqual(final);
    expect(follower.mirror.visibleIssue('e1')).toEqual(final);
    expect(leader.mirror.overlayCount).toBe(0);
    expect(follower.mirror.overlayCount).toBe(0);
  });

  it('has the leader pull when another tab’s edit is written', async () => {
    const server = new FakeIssueServer(twoTeams()['eng']?.active ?? []);
    const leader = await openTab({ tabId: 'a' });
    const follower = await openTab({ tabId: 'b', writes: transport(server) });
    await leader.whenIdle();

    await follower.writeIssue('e2', { estimate: '3' });

    await vi.waitFor(() => {
      expect(source.changeCalls).toHaveLength(1);
    });
    await leader.whenIdle();
    expect(leader.mirror.issues.get('e2')?.estimate).toBe('3');
  });

  it('takes edits only of issues it holds, and none once closed', async () => {
    const server = new FakeIssueServer(twoTeams()['eng']?.active ?? []);
    const store = await openTab({ writes: transport(server) });
    await store.whenIdle();

    expect(store.holdsIssue('e1')).toBe(true);
    expect(store.holdsIssue('elsewhere')).toBe(false);
    store.close();
    expect(store.holdsIssue('e1')).toBe(false);
  });

  it('finishes an edit in flight when its database is discarded', async () => {
    const server = new FakeIssueServer(twoTeams()['eng']?.active ?? []);
    const store = await openTab({ writes: transport(server) });
    await store.whenIdle();

    const edit = store.writeIssue('e1', { priority: 'urgent' });
    await discardLostWorkspaces(USER, [], { factory, openChannel: hub.open });

    expect(await edit).toMatchObject({ ok: true });
    expect(await factory.databases()).toEqual([]);
  });

  it('still says so when an edit in flight fails after its database is discarded', async () => {
    const notices: string[] = [];
    const server = new FakeIssueServer([]);
    const store = await openTab({ writes: transport(server, notices) });
    await store.whenIdle();

    const edit = store.writeIssue('e1', { priority: 'urgent' });
    await discardLostWorkspaces(USER, [], { factory, openChannel: hub.open });

    expect(await edit).toEqual({ ok: false, reason: 'rejected' });
    expect(notices).toHaveLength(1);
  });

  it('answers unheld when it takes no edits', async () => {
    const store = await openTab();
    await store.whenIdle();

    expect(await store.writeIssue('e1', { priority: 'urgent' })).toEqual({
      ok: false,
      reason: 'unheld',
    });
  });
});

/**
 * The device copy of the workspace's reads stores only the listed keys, never
 * the admin member directory, keeps the most recently opened issues, keeps one
 * workspace at a time, and is deleted on sign out.
 */

import { IDBFactory } from 'fake-indexeddb';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { joinDeviceSession, resetDeviceSession } from './deviceSession';
import { openLocalDatabase } from './localStore/database';
import { localStoreName } from './localStore/names';
import {
  clearPolledQueryCache,
  createMemoryQueryCacheStore,
  getPolledQueryData,
  serializeQueryKey,
  setPolledQueryData,
  type QueryCacheStore,
} from '@webbpulse/api-client/react';
import {
  billingKey,
  issueKey,
  memberDirectoryKey,
  membersKey,
  statusesKey,
  teamConfigKey,
  teamsKey,
  workspaceAuthPolicyKey,
} from './queryKeys';
import {
  PERSISTED_COLLECTION_LIMIT,
  PERSISTED_ISSUE_LIMIT,
  clearQueryPersistence,
  discardLostNamespaces,
  isHollowRequiredConfig,
  persistedCacheVersion,
  persistedNamespace,
  persistedQueryExclusions,
  persistedQueryPrefixes,
  recordOpenedIssue,
  rememberWorkspaceId,
  rememberedWorkspaceId,
  startQueryPersistence,
  withCollectionLimit,
  withRequiredConfigGuard,
} from './queryPersistence';

/** A stored record under one key, written by the build under test. */
const record = (
  key: string,
  fetchedAt = Date.now(),
  data: unknown = { ok: true },
  version: string = persistedCacheVersion('')
) => ({
  key,
  data,
  etag: undefined,
  fetchedAt,
  version,
});

/** The stored key of workspace ws-1's team config. */
const config = serializeQueryKey(teamConfigKey('ws-1'));

/** One team's config with the given statuses. */
const team = (statuses: unknown[]) => ({
  team_id: 't-1',
  statuses,
  labels: [],
  members: [],
  cycles: [],
});

/** The stored key of one issue in workspace ws-1. */
const issue = (ref: string): string => serializeQueryKey(issueKey('ws-1', ref));

/** The stored key of one issue list in workspace ws-1. */
const list = (scope: string): string =>
  serializeQueryKey(['issue-collection', 'ws-1', scope, '{}']);

/** The keys a namespace holds. */
const keysIn = async (
  held: QueryCacheStore,
  namespace: string
): Promise<string[]> => (await held.load(namespace)).map((each) => each.key);

/** Lets queued promise callbacks run. */
const settle = (): Promise<void> =>
  new Promise((resolve) => setTimeout(resolve, 0));

describe('queryPersistence', () => {
  let store: QueryCacheStore;

  beforeEach(() => {
    globalThis.localStorage.clear();
    store = createMemoryQueryCacheStore();
    resetDeviceSession();
    joinDeviceSession('u-1');
  });

  afterEach(async () => {
    vi.unstubAllEnvs();
    await clearQueryPersistence(store);
    clearPolledQueryCache();
    globalThis.localStorage.clear();
  });

  it('lists workspace scoped keys and no auth or settings keys', () => {
    const heads = persistedQueryPrefixes('ws-1').map((prefix): unknown =>
      typeof prefix === 'string' ? prefix : prefix[0]
    );
    expect(heads).toContain('issue-collection');
    expect(heads).toContain('issue');
    expect(heads).toContain('members');
    expect(heads).toContain('statuses');
    expect(heads).toContain('labels');
    expect(heads).toContain('favorites');
    expect(heads).not.toContain('current-user');
    expect(heads).not.toContain('api-keys');
    expect(heads).not.toContain(billingKey('ws-1')[0]);
    expect(heads).not.toContain(workspaceAuthPolicyKey('ws-1')[0]);
    for (const prefix of persistedQueryPrefixes('ws-1')) {
      if (typeof prefix !== 'string' && prefix.length > 1) {
        expect(prefix[1]).toBe('ws-1');
      }
    }
  });

  it('stores each team display defaults beside the teams list', () => {
    const prefixes = persistedQueryPrefixes('ws-1');
    expect(prefixes).toContainEqual(teamsKey('ws-1'));
    expect(prefixes).toContainEqual(['team-display-defaults', 'ws-1']);
  });

  it('stores the members but never the admin directory', () => {
    expect(persistedQueryPrefixes('ws-1')).toContainEqual(membersKey('ws-1'));
    expect(persistedQueryExclusions('ws-1')).toEqual([
      memberDirectoryKey('ws-1'),
    ]);
  });

  it('scopes the namespace to the person and the workspace', () => {
    expect(persistedNamespace('u-1', 'ws-1')).not.toBe(
      persistedNamespace('u-2', 'ws-1')
    );
    expect(persistedNamespace('u-1', 'ws-1')).not.toBe(
      persistedNamespace('u-1', 'ws-2')
    );
  });

  it('keeps only the most recently opened issues', async () => {
    const namespace = persistedNamespace('u-1', 'ws-1');
    const total = PERSISTED_ISSUE_LIMIT + 2;
    await store.save(
      namespace,
      Array.from({ length: total }, (_, index) =>
        record(issue(`i-${String(index)}`), Date.now() - (total - index))
      )
    );

    await startQueryPersistence('u-1', 'ws-1', store)?.ready;
    const kept = (await store.load(namespace)).map((held) => held.key);
    expect(kept).toHaveLength(PERSISTED_ISSUE_LIMIT);
    expect(kept).not.toContain(issue('i-0'));
    expect(kept).not.toContain(issue('i-1'));

    recordOpenedIssue('ws-1', 'i-new');
    await settle();
    const after = (await store.load(namespace)).map((held) => held.key);
    expect(after).not.toContain(issue('i-2'));
    expect(after).toContain(issue('i-3'));
  });

  it('loads and keeps only the most recently read issue lists', async () => {
    const namespace = persistedNamespace('u-1', 'ws-1');
    const total = PERSISTED_COLLECTION_LIMIT + 2;
    await store.save(namespace, [
      record(issue('i-1')),
      ...Array.from({ length: total }, (_, index) =>
        record(list(`team-${String(index)}`), Date.now() - (total - index))
      ),
    ]);
    const limited = withCollectionLimit(store, namespace);

    const loaded = (await limited.load(namespace)).map((each) => each.key);

    expect(loaded).toHaveLength(PERSISTED_COLLECTION_LIMIT + 1);
    expect(loaded).toContain(issue('i-1'));
    expect(loaded).not.toContain(list('team-0'));
    expect(loaded).not.toContain(list('team-1'));
    expect(loaded).toContain(list(`team-${String(total - 1)}`));
    await expect(keysIn(store, namespace)).resolves.toEqual(
      expect.not.arrayContaining([list('team-0'), list('team-1')])
    );
  });

  it('pushes the oldest issue list out when another is written', async () => {
    const namespace = persistedNamespace('u-1', 'ws-1');
    await store.save(
      namespace,
      Array.from({ length: PERSISTED_COLLECTION_LIMIT }, (_, index) =>
        record(list(`team-${String(index)}`), Date.now() - 100 + index)
      )
    );
    const limited = withCollectionLimit(store, namespace);
    await limited.load(namespace);

    await limited.save(namespace, [record(list('team-new'))]);

    const kept = await keysIn(store, namespace);
    expect(kept).toHaveLength(PERSISTED_COLLECTION_LIMIT);
    expect(kept).toContain(list('team-new'));
    expect(kept).not.toContain(list('team-0'));
  });

  it('leaves the issue lists of other namespaces alone', async () => {
    const other = persistedNamespace('u-2', 'ws-1');
    const total = PERSISTED_COLLECTION_LIMIT + 1;
    await store.save(
      other,
      Array.from({ length: total }, (_, index) =>
        record(list(`team-${String(index)}`))
      )
    );
    const limited = withCollectionLimit(
      store,
      persistedNamespace('u-1', 'ws-1')
    );

    await expect(limited.load(other)).resolves.toHaveLength(total);
  });

  it('deletes the previous workspace when another opens', async () => {
    const first = persistedNamespace('u-1', 'ws-1');
    const second = persistedNamespace('u-1', 'ws-2');
    await store.save(first, [record(issue('i-1'))]);
    startQueryPersistence('u-1', 'ws-1', store);
    await settle();
    await expect(store.load(first)).resolves.toHaveLength(1);

    await store.save(second, [
      record(serializeQueryKey(issueKey('ws-2', 'i-2'))),
    ]);
    startQueryPersistence('u-1', 'ws-2', store);
    await settle();
    await expect(store.load(first)).resolves.toEqual([]);
    await expect(store.listNamespaces?.()).resolves.toEqual([second]);
  });

  it('deletes every namespace on sign out', async () => {
    const stale = persistedNamespace('u-9', 'ws-9');
    await store.save(stale, [record('b')]);
    globalThis.localStorage.setItem(
      'standupless.queryCache.v1.namespaces',
      JSON.stringify([stale])
    );
    rememberWorkspaceId('acme', 'ws-1');

    await clearQueryPersistence(store);

    await expect(store.load(stale)).resolves.toEqual([]);
    expect(
      globalThis.localStorage.getItem('standupless.queryCache.v1.namespaces')
    ).toBeNull();
    expect(rememberedWorkspaceId('acme')).toBeNull();
  });

  it('deletes the local store databases in the same sign out', async () => {
    const factory = new IDBFactory();
    vi.stubGlobal('indexedDB', factory);
    const db = await openLocalDatabase(factory, localStoreName('u-1', 'ws-1'));
    db.close();

    await clearQueryPersistence(store);

    await expect(factory.databases()).resolves.toEqual([]);
    vi.unstubAllGlobals();
  });

  it('remembers the workspace id a slug resolved to', () => {
    expect(rememberedWorkspaceId('acme')).toBeNull();
    rememberWorkspaceId('acme', 'ws-1');
    expect(rememberedWorkspaceId('acme')).toBe('ws-1');
  });

  it('ties the stored version to the build', () => {
    expect(persistedCacheVersion('abc')).not.toBe(persistedCacheVersion('def'));
    expect(persistedCacheVersion('')).not.toBe(persistedCacheVersion('abc'));
  });

  it('discards reads an earlier build stored', async () => {
    vi.stubEnv('VITE_BUILD_ID', 'build-2');
    const namespace = persistedNamespace('u-1', 'ws-1');
    await store.save(namespace, [
      record(
        issue('old'),
        Date.now(),
        { ok: true },
        persistedCacheVersion('build-1')
      ),
      record(
        issue('new'),
        Date.now(),
        { ok: true },
        persistedCacheVersion('build-2')
      ),
    ]);

    await startQueryPersistence('u-1', 'ws-1', store)?.ready;

    expect(getPolledQueryData(issueKey('ws-1', 'old'))).toBeUndefined();
    expect(getPolledQueryData(issueKey('ws-1', 'new'))).toEqual({ ok: true });
    const kept = await keysIn(store, namespace);
    expect(kept).toContain(issue('new'));
    expect(kept).not.toContain(issue('old'));
  });

  it('keeps each person and workspace apart on the device', async () => {
    const mine = persistedNamespace('u-1', 'ws-1');
    const theirs = persistedNamespace('u-2', 'ws-1');
    await store.save(theirs, [record(issue('theirs'))]);

    startQueryPersistence('u-1', 'ws-1', store);
    await settle();

    await expect(keysIn(store, mine)).resolves.not.toContain(issue('theirs'));
    await expect(store.listNamespaces?.()).resolves.not.toContain(theirs);
  });

  it('treats config naming no status as hollow', () => {
    const statuses = serializeQueryKey(statusesKey('t-1'));
    expect(isHollowRequiredConfig(config, [])).toBe(true);
    expect(isHollowRequiredConfig(config, null)).toBe(true);
    expect(isHollowRequiredConfig(config, [team([])])).toBe(true);
    expect(isHollowRequiredConfig(config, [team([{ id: 's-1' }])])).toBe(false);
    expect(isHollowRequiredConfig(statuses, [])).toBe(true);
    expect(isHollowRequiredConfig(statuses, [{ id: 's-1' }])).toBe(false);
    expect(isHollowRequiredConfig(issue('i-1'), [])).toBe(false);
    expect(isHollowRequiredConfig('not json', [])).toBe(false);
  });

  it('never stores config naming no status, and drops the copy it replaces', async () => {
    const namespace = persistedNamespace('u-1', 'ws-1');
    const guarded = withRequiredConfigGuard(store, namespace);
    await guarded.save(namespace, [
      record(config, Date.now(), [team([{ id: 's-1' }])]),
    ]);
    await expect(keysIn(store, namespace)).resolves.toEqual([config]);

    await guarded.save(namespace, [
      record(config, Date.now(), []),
      record(issue('i-1')),
    ]);

    await expect(keysIn(store, namespace)).resolves.toEqual([issue('i-1')]);
  });

  it('never paints a cached empty config in place of the live read', async () => {
    const namespace = persistedNamespace('u-1', 'ws-1');
    await store.save(namespace, [
      record(config, Date.now(), [team([])]),
      record(issue('i-1')),
    ]);

    await startQueryPersistence('u-1', 'ws-1', store)?.ready;

    expect(getPolledQueryData(teamConfigKey('ws-1'))).toBeUndefined();
    expect(getPolledQueryData(issueKey('ws-1', 'i-1'))).toEqual({ ok: true });
    await expect(keysIn(store, namespace)).resolves.toEqual([issue('i-1')]);
  });

  it('guards only its own namespace', async () => {
    const other = persistedNamespace('u-2', 'ws-1');
    await store.save(other, [record(config, Date.now(), [])]);
    const guarded = withRequiredConfigGuard(
      store,
      persistedNamespace('u-1', 'ws-1')
    );

    await expect(guarded.load(other)).resolves.toHaveLength(1);
  });

  describe('when a team is no longer visible', () => {
    const namespace = persistedNamespace('u-1', 'ws-1');
    const teamList = serializeQueryKey(teamsKey('ws-1'));
    const ops = { team_id: 't-ops', key: 'OPS' };
    const web = { team_id: 't-web', key: 'WEB' };
    const opsList = list('t-ops');
    const webList = list('t-web');
    const mixedList = list('mine');
    const opsStatuses = serializeQueryKey(statusesKey('t-ops'));

    /** Stores what a person in both teams left on the device. */
    const seed = (): Promise<void> =>
      store.save(namespace, [
        record(teamList, Date.now(), [ops, web]),
        record(opsList, Date.now(), { issues: [{ title: 'Secret' }] }),
        record(webList, Date.now(), { issues: [{ team_id: 't-web' }] }),
        record(mixedList, Date.now(), {
          issues: [{ team_id: 't-web' }, { team_id: 't-ops' }],
        }),
        record(opsStatuses, Date.now(), [{ status_id: 's-1' }]),
        record(issue('OPS-1'), Date.now(), { title: 'Secret' }),
        record(issue('WEB-1'), Date.now(), { team_id: 't-web' }),
        record(issue('WEB-2'), Date.now(), { parent_key: 'OPS-1' }),
      ]);

    /** Opens the workspace, paints from the device, then reads a live team list. */
    const reopenWith = async (teams: unknown[]): Promise<void> => {
      const persistence = startQueryPersistence('u-1', 'ws-1', store);
      await persistence?.ready;
      setPolledQueryData(teamsKey('ws-1'), teams);
      await persistence?.flush();
    };

    it('deletes that team’s records and keeps the others', async () => {
      await seed();
      await reopenWith([web]);

      expect((await keysIn(store, namespace)).sort()).toEqual(
        [teamList, webList, issue('WEB-1')].sort()
      );
      expect(JSON.stringify(await store.load(namespace))).not.toContain(
        'Secret'
      );
    });

    it('deletes a private team’s records once its owner or admin is no longer in it', async () => {
      const inOps = { ...ops, private: true, is_member: true };
      await seed();
      await store.save(namespace, [record(teamList, Date.now(), [inOps, web])]);
      await reopenWith([{ ...inOps, is_member: false }, web]);

      expect((await keysIn(store, namespace)).sort()).toEqual(
        [teamList, webList, issue('WEB-1')].sort()
      );
    });

    it('deletes a team’s records when it is made private without the person', async () => {
      await seed();
      await reopenWith([{ ...ops, private: true, is_member: false }, web]);
      expect(await keysIn(store, namespace)).not.toContain(opsList);
    });

    it('keeps the records of a private team the person is in', async () => {
      await seed();
      await reopenWith([{ ...ops, private: true, is_member: true }, web]);
      expect(await keysIn(store, namespace)).toHaveLength(8);
    });

    it.each(['inbox', 'favorites', 'reviews', 'views', 'issue-context'])(
      'deletes saved %s rows that name no team, and stores a later read',
      async (head) => {
        const key = [head, 'ws-1', 'all', ''];
        const mixed = serializeQueryKey(key);
        await seed();
        await store.save(namespace, [
          record(mixed, Date.now(), [{ team_id: '', summary: 'Secret' }]),
        ]);
        await reopenWith([web]);
        expect(await keysIn(store, namespace)).not.toContain(mixed);

        setPolledQueryData(key, [{ team_id: '', summary: 'Fresh' }]);
        await startQueryPersistence('u-1', 'ws-1', store)?.flush();
        expect(await keysIn(store, namespace)).toContain(mixed);
      }
    );

    it('drops the copies already painted into memory', async () => {
      await seed();
      await reopenWith([web]);
      expect(getPolledQueryData(issueKey('ws-1', 'OPS-1'))).toBeUndefined();
    });

    it('deletes nothing until a live team list is read', async () => {
      await seed();
      const persistence = startQueryPersistence('u-1', 'ws-1', store);
      await persistence?.ready;
      setPolledQueryData(issueKey('ws-1', 'WEB-1'), { team_id: 't-web' });
      await persistence?.flush();
      expect(await keysIn(store, namespace)).toHaveLength(8);
    });

    it('deletes nothing when the same teams are still visible', async () => {
      await seed();
      await reopenWith([ops, web, { team_id: 't-new', key: 'NEW' }]);
      expect(await keysIn(store, namespace)).toHaveLength(8);
    });

    it('does not store a late read of the lost team', async () => {
      await seed();
      await reopenWith([web]);
      const key = ['issue-collection', 'ws-1', 't-ops', '{}'];
      setPolledQueryData(key, { issues: [] });
      await startQueryPersistence('u-1', 'ws-1', store)?.flush();
      expect(await keysIn(store, namespace)).not.toContain(opsList);
    });

    it('stores the team again once it is visible again', async () => {
      await seed();
      await reopenWith([web]);
      await reopenWith([ops, web]);
      const key = ['issue-collection', 'ws-1', 't-ops', '{}'];
      setPolledQueryData(key, { issues: [] });
      await startQueryPersistence('u-1', 'ws-1', store)?.flush();
      expect(await keysIn(store, namespace)).toContain(opsList);
    });

    it('keeps the old team list when the delete fails, so the next visit retries', async () => {
      await seed();
      const remove = vi
        .spyOn(store, 'remove')
        .mockRejectedValue(new Error('blocked'));
      await reopenWith([web]);
      remove.mockRestore();
      const held = await store.load(namespace);
      expect(held.find((each) => each.key === teamList)?.data).toEqual([
        ops,
        web,
      ]);
    });

    it('deletes records held with no team list to compare', async () => {
      await store.save(namespace, [record(opsList)]);
      await reopenWith([web]);
      expect(await keysIn(store, namespace)).toEqual([teamList]);
    });
  });

  describe('when a workspace is no longer listed', () => {
    const lost = persistedNamespace('u-1', 'ws-1');
    const kept = persistedNamespace('u-1', 'ws-2');
    const other = persistedNamespace('u-2', 'ws-1');

    it('deletes it and an earlier person’s copies, and keeps the rest', async () => {
      for (const namespace of [lost, kept, other]) {
        await store.save(namespace, [record(issue('A-1'))]);
      }
      await discardLostNamespaces('u-1', ['ws-2'], store);
      expect(await keysIn(store, lost)).toEqual([]);
      expect(await keysIn(store, kept)).toHaveLength(1);
      expect(await keysIn(store, other)).toEqual([]);
    });

    it('stops persisting the open one and drops it from memory', async () => {
      await store.save(lost, [record(issue('A-1'))]);
      const persistence = startQueryPersistence('u-1', 'ws-1', store);
      await persistence?.ready;
      expect(getPolledQueryData(issueKey('ws-1', 'A-1'))).toBeDefined();

      await discardLostNamespaces('u-1', [], store);
      setPolledQueryData(issueKey('ws-1', 'A-1'), { late: true });
      await persistence?.flush();
      expect(await keysIn(store, lost)).toEqual([]);
      expect(persistence?.active).toBe(false);
    });

    it('persists again when the workspace comes back', async () => {
      startQueryPersistence('u-1', 'ws-1', store);
      await discardLostNamespaces('u-1', [], store);
      expect(startQueryPersistence('u-1', 'ws-1', store)?.active).toBe(true);
    });

    it('keeps the open workspace running while it is listed', async () => {
      await store.save(lost, [record(issue('A-1'))]);
      const persistence = startQueryPersistence('u-1', 'ws-1', store);
      await persistence?.ready;
      await discardLostNamespaces('u-1', ['ws-1'], store);
      expect(persistence?.active).toBe(true);
      expect(await keysIn(store, lost)).toHaveLength(1);
    });
  });
});

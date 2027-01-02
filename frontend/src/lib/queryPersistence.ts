/**
 * The copy of the workspace this device keeps between sessions, so a reload
 * paints the last lists, issues and sidebar before the network answers and a
 * lost connection still has something to show.
 *
 * Only the reads named in {@link persistedQueryPrefixes}, less those in
 * {@link persistedQueryExclusions}, are stored, in IndexedDB through the
 * shared polled query persister, under a namespace of the signed in person
 * and the open workspace. Nothing from auth, tokens or settings is ever on
 * that list. Of the issues read, only the {@link PERSISTED_ISSUE_LIMIT} most
 * recently opened are kept, so hover cards and chips do not crowd out the
 * issues a person actually looked at. Of the issue lists and boards, only the
 * {@link PERSISTED_COLLECTION_LIMIT} most recently read are kept, since each
 * can hold hundreds of rows and every stored record is read back and handed
 * to the cache on each reload, before the first list paints. Opening another
 * workspace deletes every
 * other namespace this browser holds, and signing out deletes them all.
 * Every record carries the build it was written by, so a deploy discards
 * what an older bundle stored, and required config that names no status is
 * never stored, so a cached empty read cannot stand in for a failed one.
 * When a live team list no longer names a team the stored one did, every
 * record that mentions that team is deleted before the new list is stored.
 *
 * The browser's local storage holds one small index beside it: the workspace
 * id each slug last resolved to, so a reload starts the persister before the
 * workspace list has been read.
 */

import { useEffect } from 'react';
import {
  clearAllPersistedPolledQueries,
  clearPersistedPolledQueries,
  clearPolledQueryCache,
  createIndexedDbQueryStore,
  listPersistedNamespaces,
  persistPolledQueryCache,
  serializeQueryKey,
  type PolledQueryPersistence,
  type QueryCacheStore,
  type QueryKey,
} from '@webbpulse/api-client/react';
import { mayStoreFor } from './deviceSession';
import {
  WORKSPACES_KEY,
  favoritesKey,
  inboxCountsKey,
  issueKey,
  memberDirectoryKey,
  membersKey,
  pulseCountKey,
  reviewsKey,
  teamConfigKey,
  teamsKey,
  triageSummaryKey,
  viewsKey,
} from './queryKeys';

/** The shape version of what is stored. Bump it when a persisted read changes shape. */
export const PERSISTED_QUERY_VERSION = 2;

/** The build id a bundle built outside CI stores its reads under. */
const LOCAL_BUILD_ID = 'dev';

/**
 * The version every stored read is written and loaded under: the shape
 * version and the build the bundle came from, so each deploy discards what
 * an earlier build stored instead of painting it under a newer schema.
 *
 * @param buildId - The commit the bundle was built from, or empty outside CI.
 * @returns The version stored reads must carry to be loaded.
 */
export const persistedCacheVersion = (buildId: string): string =>
  `${String(PERSISTED_QUERY_VERSION)}:${buildId === '' ? LOCAL_BUILD_ID : buildId}`;

/** The build id this bundle was built with, read at call time. */
const currentBuildId = (): string => import.meta.env.VITE_BUILD_ID ?? '';

/** The largest read stored, in characters of its JSON, which fits a full 500 row list. */
export const PERSISTED_QUERY_MAX_ENTRY_CHARS = 4_000_000;

/** How many reads one namespace keeps, room for the lists, the issues and every team's lookups. */
export const PERSISTED_QUERY_MAX_ENTRIES = 300;

/** How many opened issues one namespace keeps. */
export const PERSISTED_ISSUE_LIMIT = 50;

/** How many issue lists and boards one namespace keeps. */
export const PERSISTED_COLLECTION_LIMIT = 4;

/** The local storage key the namespace index used to live under, removed on sign out. */
const LEGACY_NAMESPACES_STORAGE_KEY = 'standupless.queryCache.v1.namespaces';

/** Where the workspace id each slug last resolved to is held. */
export const PERSISTED_WORKSPACE_IDS_STORAGE_KEY =
  'standupless.queryCache.v1.workspaceIds';

/** What every namespace this app writes starts with. */
const NAMESPACE_PREFIX = 'standupless:';

/** The namespace one person's copy of one workspace is stored under. */
export const persistedNamespace = (
  userId: string,
  workspaceId: string
): string => `${NAMESPACE_PREFIX}${userId}:${workspaceId}`;

/**
 * The key prefixes stored for one workspace: the workspace list, the team
 * list, each team's display defaults, every issue list and board with the statuses, labels and people its
 * rows resolve against, every team's config in one entry, the issues opened, the workspace's members, each
 * team's statuses and labels, the inbox, and the sidebar's views, favorites
 * and badges. Statuses and labels are keyed by team alone, which the
 * workspace namespace already scopes.
 */
export const persistedQueryPrefixes = (workspaceId: string): QueryKey[] => [
  WORKSPACES_KEY,
  teamsKey(workspaceId),
  ['team-display-defaults', workspaceId],
  ['issue-collection', workspaceId],
  teamConfigKey(workspaceId),
  ['issue-context', workspaceId],
  ['issue', workspaceId],
  membersKey(workspaceId),
  ['statuses'],
  ['labels'],
  ['inbox', workspaceId],
  inboxCountsKey(workspaceId),
  triageSummaryKey(workspaceId),
  viewsKey(workspaceId, 'all', ''),
  reviewsKey(workspaceId),
  pulseCountKey(workspaceId),
  favoritesKey(workspaceId),
];

/**
 * The keys under those prefixes never stored: the admin member directory,
 * which carries invites, suspensions and email addresses.
 */
export const persistedQueryExclusions = (workspaceId: string): QueryKey[] => [
  memberDirectoryKey(workspaceId),
];

/** The key heads whose reads a page needs before it can name a status. */
const REQUIRED_CONFIG_HEADS: ReadonlySet<string> = new Set([
  'team-config',
  'statuses',
]);

/** Whether a value is an array with at least one entry. */
const isFilledArray = (value: unknown): value is unknown[] =>
  Array.isArray(value) && value.length > 0;

/**
 * Whether a stored read is required config that names no status: a team
 * config list that is empty or holds a team without statuses, or an empty
 * status list. Painted from the device, such a read would show a page as
 * having no statuses while the live read is still pending or has failed.
 *
 * @param key - The serialised query key.
 * @param data - The data stored on it.
 * @returns True when the record must never be stored or painted.
 */
export const isHollowRequiredConfig = (key: string, data: unknown): boolean => {
  let head: unknown;
  try {
    const parts: unknown = JSON.parse(key);
    head = Array.isArray(parts) ? parts[0] : undefined;
  } catch {
    return false;
  }
  if (typeof head !== 'string' || !REQUIRED_CONFIG_HEADS.has(head)) {
    return false;
  }
  if (!isFilledArray(data)) return true;
  if (head !== 'team-config') return false;
  return data.some(
    (team) =>
      typeof team !== 'object' ||
      team === null ||
      !isFilledArray(Reflect.get(team, 'statuses'))
  );
};

/**
 * Wraps a store so that required config naming no status is never written
 * to or loaded from one namespace. Writing such a read deletes the copy held
 * before it, since the server no longer stands behind it, and loading one
 * deletes it, so a failed required read is never masked by a cached empty
 * one. Other namespaces and every other record pass straight through.
 *
 * @param base - The store to wrap.
 * @param namespace - The namespace whose config is guarded.
 * @returns The wrapped store.
 */
export const withRequiredConfigGuard = (
  base: QueryCacheStore,
  namespace: string
): QueryCacheStore => {
  const listNamespaces = base.listNamespaces?.bind(base);
  const clearAll = base.clearAll?.bind(base);
  return {
    load: async (ns) => {
      const records = await base.load(ns);
      if (ns !== namespace) return records;
      const hollow = records
        .filter((record) => isHollowRequiredConfig(record.key, record.data))
        .map((record) => record.key);
      if (hollow.length === 0) return records;
      await base.remove(ns, hollow);
      return records.filter((record) => !hollow.includes(record.key));
    },
    save: async (ns, queries) => {
      if (ns !== namespace) {
        await base.save(ns, queries);
        return;
      }
      const hollow = queries
        .filter((query) => isHollowRequiredConfig(query.key, query.data))
        .map((query) => query.key);
      await base.save(
        ns,
        queries.filter((query) => !hollow.includes(query.key))
      );
      if (hollow.length > 0) await base.remove(ns, hollow);
    },
    remove: (ns, keys) => base.remove(ns, keys),
    clear: (ns) => base.clear(ns),
    ...(listNamespaces === undefined ? {} : { listNamespaces }),
    ...(clearAll === undefined ? {} : { clearAll }),
  };
};

/** A team as the stored team list names it. */
interface KnownTeam {
  id: string;
  key: string;
}

/** The key heads whose records mix teams in rows that may not name one. */
const MIXED_TEAM_HEADS: ReadonlySet<string> = new Set([
  'inbox',
  'favorites',
  'reviews',
  'views',
  'issue-context',
]);

/**
 * Whether a record mixes rows of several teams, some of which may not say
 * which team they came from.
 *
 * @param key - The serialised query key.
 * @returns True when losing any team makes the whole record suspect.
 */
const mixesTeams = (key: string): boolean => {
  try {
    const parts: unknown = JSON.parse(key);
    const head: unknown = Array.isArray(parts) ? parts[0] : undefined;
    return typeof head === 'string' && MIXED_TEAM_HEADS.has(head);
  } catch {
    return false;
  }
};

/**
 * The teams in a team list whose issues the person can read. A private team
 * they are not in can still be listed, and does not count.
 *
 * @param data - The data stored on the team list's key.
 * @returns The teams, or null when the data is not a team list.
 */
const teamsIn = (data: unknown): KnownTeam[] | null => {
  if (!Array.isArray(data)) return null;
  const teams: KnownTeam[] = [];
  for (const each of data as unknown[]) {
    if (typeof each !== 'object' || each === null) return null;
    const id: unknown = Reflect.get(each, 'team_id');
    const key: unknown = Reflect.get(each, 'key');
    if (typeof id !== 'string' || id === '') return null;
    const isPrivate = Reflect.get(each, 'private') === true;
    if (isPrivate && Reflect.get(each, 'is_member') !== true) continue;
    teams.push({ id, key: typeof key === 'string' ? key : '' });
  }
  return teams;
};

/**
 * Whether a record names a team, by the team's id or by the key of one of its
 * issues, such as OPS-12, anywhere in its query key or its data.
 *
 * @param record - The stored record.
 * @param team - The team to look for.
 * @returns True when the record mentions the team.
 */
const mentionsTeam = (
  record: { key: string; data: unknown },
  team: KnownTeam
): boolean => {
  const text = `${record.key}\n${JSON.stringify(record.data) ?? ''}`;
  if (text.includes(team.id)) return true;
  return (
    /^[A-Za-z0-9]+$/.test(team.key) &&
    new RegExp(`\\b${team.key}-\\d`).test(text)
  );
};

/**
 * Wraps a store so that one namespace never outlives the person's access to a
 * team. Each team list written is compared with the one held before it. When a
 * team is gone from it, or is now a private team they are not in, every record
 * mentioning that team or mixing several teams is deleted first and the list is written last, so a tab that stops halfway, or a device that was
 * offline when access ended, finishes the job on its next successful read.
 * Records found with no team list to compare against are all deleted, since
 * nothing shows which teams they came from. Only a list the server answered is
 * ever written, so a failed or offline read deletes nothing.
 *
 * @param base - The store to wrap.
 * @param namespace - The namespace guarded.
 * @param workspaceId - The workspace the namespace holds.
 * @param onLost - Called once the records are deleted, to drop the copies in memory.
 * @returns The wrapped store.
 */
export const withTeamAccessGuard = (
  base: QueryCacheStore,
  namespace: string,
  workspaceId: string,
  onLost: () => void
): QueryCacheStore => {
  const listKey = serializeQueryKey(teamsKey(workspaceId));
  let known: KnownTeam[] | null = null;
  let unattributed = false;
  const lost = new Map<string, KnownTeam>();
  const isLost = (record: { key: string; data: unknown }): boolean =>
    record.key !== listKey &&
    [...lost.values()].some((team) => mentionsTeam(record, team));
  const listNamespaces = base.listNamespaces?.bind(base);
  const clearAll = base.clearAll?.bind(base);
  return {
    load: async (ns) => {
      const records = await base.load(ns);
      if (ns !== namespace) return records;
      known = teamsIn(records.find((each) => each.key === listKey)?.data);
      unattributed = known === null && records.length > 0;
      return records;
    },
    save: async (ns, queries) => {
      if (ns !== namespace) {
        await base.save(ns, queries);
        return;
      }
      const live = teamsIn(queries.find((each) => each.key === listKey)?.data);
      let losing = false;
      const isStale = (record: { key: string; data: unknown }): boolean =>
        isLost(record) || (losing && mixesTeams(record.key));
      if (live !== null) {
        const visible = new Set(live.map((team) => team.id));
        for (const id of visible) lost.delete(id);
        const gone = (known ?? []).filter((team) => !visible.has(team.id));
        for (const team of gone) lost.set(team.id, team);
        losing = gone.length > 0;
        if (losing || unattributed) {
          const doomed = (await base.load(ns))
            .filter((record) => unattributed || isStale(record))
            .map((record) => record.key);
          if (doomed.length > 0) await base.remove(ns, doomed);
          onLost();
        }
      }
      await base.save(
        ns,
        queries.filter((query) => !isStale(query))
      );
      if (live !== null) {
        known = live;
        unattributed = false;
      }
    },
    remove: (ns, keys) => base.remove(ns, keys),
    clear: (ns) => base.clear(ns),
    ...(listNamespaces === undefined ? {} : { listNamespaces }),
    ...(clearAll === undefined ? {} : { clearAll }),
  };
};

/** Whether a stored record holds one issue. */
const isIssueRecord = (key: string): boolean => {
  try {
    const parts: unknown = JSON.parse(key);
    return Array.isArray(parts) && parts[0] === 'issue';
  } catch {
    return false;
  }
};

/** Whether a stored record holds the rows of an issue list or board. */
const isCollectionRecord = (key: string): boolean => {
  try {
    const parts: unknown = JSON.parse(key);
    return Array.isArray(parts) && parts[0] === 'issue-collection';
  } catch {
    return false;
  }
};

/**
 * Wraps a store so that, of the issue list and board records in one
 * namespace, only the {@link PERSISTED_COLLECTION_LIMIT} most recently read
 * are loaded, written and kept. A write counts as a read, newest first, and
 * pushes the oldest list out of the store. Other namespaces and every other
 * record pass straight through.
 *
 * @param base - The store to wrap.
 * @param namespace - The namespace whose lists are limited.
 * @returns The wrapped store.
 */
export const withCollectionLimit = (
  base: QueryCacheStore,
  namespace: string
): QueryCacheStore => {
  let recent: string[] = [];
  const keep = (keys: readonly string[]): string[] => {
    recent = [...new Set([...keys, ...recent])];
    const dropped = recent.slice(PERSISTED_COLLECTION_LIMIT);
    recent = recent.slice(0, PERSISTED_COLLECTION_LIMIT);
    return dropped;
  };
  const listNamespaces = base.listNamespaces?.bind(base);
  const clearAll = base.clearAll?.bind(base);
  return {
    load: async (ns) => {
      const records = await base.load(ns);
      if (ns !== namespace) return records;
      const held = records
        .filter((record) => isCollectionRecord(record.key))
        .sort((a, b) => b.fetchedAt - a.fetchedAt)
        .map((record) => record.key);
      recent = [];
      const dropped = new Set(keep(held));
      if (dropped.size > 0) await base.remove(ns, [...dropped]);
      return records.filter((record) => !dropped.has(record.key));
    },
    save: async (ns, queries) => {
      if (ns !== namespace) {
        await base.save(ns, queries);
        return;
      }
      const written = queries
        .filter((query) => isCollectionRecord(query.key))
        .sort((a, b) => b.fetchedAt - a.fetchedAt)
        .map((query) => query.key);
      const dropped = new Set(keep(written));
      await base.save(
        ns,
        queries.filter((query) => !dropped.has(query.key))
      );
      if (dropped.size > 0) await base.remove(ns, [...dropped]);
    },
    remove: (ns, keys) => base.remove(ns, keys),
    clear: (ns) => base.clear(ns),
    ...(listNamespaces === undefined ? {} : { listNamespaces }),
    ...(clearAll === undefined ? {} : { clearAll }),
  };
};

/** A store that keeps only the most recently opened issues, and the call that opens one. */
interface IssueLimitedStore {
  store: QueryCacheStore;
  workspaceId: string;
  open: (key: string) => void;
}

/**
 * Wraps a store so that, of the issue records in one namespace, only the
 * {@link PERSISTED_ISSUE_LIMIT} most recently opened are written and kept.
 * Records already stored count as opened, newest first, so the list survives
 * a reload. Other namespaces and every other record pass straight through.
 */
const withIssueLimit = (
  base: QueryCacheStore,
  namespace: string,
  workspaceId: string
): IssueLimitedStore => {
  let recent: string[] = [];
  const trim = (): string[] => {
    const dropped = recent.slice(PERSISTED_ISSUE_LIMIT);
    recent = recent.slice(0, PERSISTED_ISSUE_LIMIT);
    return dropped;
  };
  const listNamespaces = base.listNamespaces?.bind(base);
  const clearAll = base.clearAll?.bind(base);
  const store: QueryCacheStore = {
    load: async (ns) => {
      const records = await base.load(ns);
      if (ns !== namespace) return records;
      const stored = records
        .filter((record) => isIssueRecord(record.key))
        .sort((a, b) => b.fetchedAt - a.fetchedAt)
        .map((record) => record.key);
      recent = [...new Set([...recent, ...stored])];
      const dropped = new Set(trim());
      if (dropped.size > 0) await base.remove(ns, [...dropped]);
      return records.filter((record) => !dropped.has(record.key));
    },
    save: (ns, queries) =>
      base.save(
        ns,
        ns !== namespace
          ? queries
          : queries.filter(
              (query) => !isIssueRecord(query.key) || recent.includes(query.key)
            )
      ),
    remove: (ns, keys) => base.remove(ns, keys),
    clear: (ns) => base.clear(ns),
    ...(listNamespaces === undefined ? {} : { listNamespaces }),
    ...(clearAll === undefined ? {} : { clearAll }),
  };
  const open = (key: string): void => {
    recent = [key, ...recent.filter((held) => held !== key)];
    const dropped = trim();
    if (dropped.length > 0) {
      void base.remove(namespace, dropped).catch(() => undefined);
    }
  };
  return { store, workspaceId, open };
};

/** Reads a JSON value from local storage, or the fallback when absent or unreadable. */
const readStored = <T>(
  key: string,
  fallback: T,
  valid: (v: unknown) => boolean
): T => {
  try {
    const raw = globalThis.localStorage.getItem(key);
    if (raw === null) return fallback;
    const parsed: unknown = JSON.parse(raw);
    return valid(parsed) ? (parsed as T) : fallback;
  } catch {
    return fallback;
  }
};

/** Writes a JSON value to local storage, or removes the key for null. */
const writeStored = (key: string, value: unknown): void => {
  try {
    if (value === null) globalThis.localStorage.removeItem(key);
    else globalThis.localStorage.setItem(key, JSON.stringify(value));
  } catch {
    return;
  }
};

/** The workspace ids slugs last resolved to. */
const readWorkspaceIds = (): Record<string, string> =>
  readStored<Record<string, string>>(
    PERSISTED_WORKSPACE_IDS_STORAGE_KEY,
    {},
    (value) =>
      typeof value === 'object' && value !== null && !Array.isArray(value)
  );

/** The workspace id a slug last resolved to here, or null. */
export const rememberedWorkspaceId = (slug: string): string | null => {
  const id = readWorkspaceIds()[slug];
  return typeof id === 'string' && id !== '' ? id : null;
};

/** Records the workspace id a slug resolved to. */
export const rememberWorkspaceId = (
  slug: string,
  workspaceId: string
): void => {
  if (slug === '' || workspaceId === '') return;
  const held = readWorkspaceIds();
  if (held[slug] === workspaceId) return;
  writeStored(PERSISTED_WORKSPACE_IDS_STORAGE_KEY, {
    ...held,
    [slug]: workspaceId,
  });
};

/**
 * Drops a save once the browser's session is no longer the person's, so a tab
 * that slept through a sign out writes nothing back when it wakes.
 *
 * @param base - The store to write through to.
 * @param userId - The signed in person.
 * @returns The guarded store.
 */
const withSessionGuard = (
  base: QueryCacheStore,
  userId: string
): QueryCacheStore => {
  const listNamespaces = base.listNamespaces?.bind(base);
  const clearAll = base.clearAll?.bind(base);
  return {
    load: (namespace) => base.load(namespace),
    save: async (namespace, queries) => {
      if (mayStoreFor(userId)) await base.save(namespace, queries);
    },
    remove: (namespace, keys) => base.remove(namespace, keys),
    clear: (namespace) => base.clear(namespace),
    ...(listNamespaces === undefined ? {} : { listNamespaces }),
    ...(clearAll === undefined ? {} : { clearAll }),
  };
};

/** The persister this tab is running, with the namespace it writes. */
let running: PolledQueryPersistence | null = null;

/** The running persister's store, which tracks the issues opened. */
let opened: IssueLimitedStore | null = null;

/**
 * Deletes every namespace of this app except the one kept, skipping any that
 * became the running one in the meantime. Never rejects.
 */
const clearOtherNamespaces = async (
  keep: string,
  store?: QueryCacheStore
): Promise<void> => {
  const held = await listPersistedNamespaces(store);
  await Promise.all(
    held
      .filter(
        (namespace) =>
          namespace !== keep &&
          namespace.startsWith(NAMESPACE_PREFIX) &&
          running?.namespace !== namespace
      )
      .map((namespace) => clearPersistedPolledQueries(namespace, store))
  );
};

/**
 * Starts persisting one person's reads of one workspace, and deletes every
 * other namespace this browser holds, so a workspace switch leaves only the
 * open workspace on the device. Calling it again for the namespace already
 * running does nothing.
 */
export const startQueryPersistence = (
  userId: string,
  workspaceId: string,
  store?: QueryCacheStore
): PolledQueryPersistence | null => {
  if (userId === '' || workspaceId === '') return null;
  const namespace = persistedNamespace(userId, workspaceId);
  if (running?.namespace === namespace) return running;
  const base = store ?? createIndexedDbQueryStore();
  opened =
    base === undefined
      ? null
      : withIssueLimit(
          withCollectionLimit(
            withRequiredConfigGuard(
              withTeamAccessGuard(
                withSessionGuard(base, userId),
                namespace,
                workspaceId,
                clearPolledQueryCache
              ),
              namespace
            ),
            namespace
          ),
          namespace,
          workspaceId
        );
  running = persistPolledQueryCache({
    namespace,
    prefixes: persistedQueryPrefixes(workspaceId),
    exclude: persistedQueryExclusions(workspaceId),
    version: persistedCacheVersion(currentBuildId()),
    maxEntries: PERSISTED_QUERY_MAX_ENTRIES,
    maxEntryBytes: PERSISTED_QUERY_MAX_ENTRY_CHARS,
    ...(opened === null ? {} : { store: opened.store }),
  });
  void clearOtherNamespaces(namespace, store);
  return running;
};

/**
 * Marks an issue as opened, so its read is kept on this device among the
 * {@link PERSISTED_ISSUE_LIMIT} most recent. The ref is the id or key the
 * view read the issue by. Does nothing for another workspace than the one
 * persisting.
 */
export const recordOpenedIssue = (
  workspaceId: string,
  issueRef: string
): void => {
  if (workspaceId === '' || issueRef === '') return;
  if (opened === null || opened.workspaceId !== workspaceId) return;
  opened.open(serializeQueryKey(issueKey(workspaceId, issueRef)));
};

/**
 * Stops this tab saving, dropping what it had yet to write, and leaves what
 * the browser holds alone, for a tab whose session ended somewhere else.
 */
export const stopQueryPersistence = (): void => {
  running?.stop();
  running = null;
  opened = null;
};

/**
 * Stops persisting and deletes every namespace this browser holds, for a
 * session that ended. The upstream clear stops writes before anything is
 * deleted, so a read settling during sign out is not written back. The
 * local store's databases go in the same pass, in every tab, so one sign out
 * path clears both. Never rejects.
 */
export const clearQueryPersistence = async (
  store?: QueryCacheStore
): Promise<void> => {
  running = null;
  opened = null;
  writeStored(PERSISTED_WORKSPACE_IDS_STORAGE_KEY, null);
  writeStored(LEGACY_NAMESPACES_STORAGE_KEY, null);
  await Promise.all([
    clearAllPersistedPolledQueries(store),
    import('./localStore/wipe')
      .then(({ wipeLocalStores }) => wipeLocalStores())
      .catch(() => []),
  ]);
};

/**
 * Deletes every saved read but the signed in person's own copies of the
 * workspaces they still have, so neither a lost workspace nor an earlier
 * person's copy stays on the device. When the workspace this tab is showing is
 * one of them, persisting stops before its copy is deleted and the copies in
 * memory go too, so nothing is written back. Never rejects.
 *
 * @param userId - The signed in person.
 * @param workspaceIds - The workspaces they still have, from a read that succeeded.
 * @param store - The store to use instead of the browser's.
 */
export const discardLostNamespaces = async (
  userId: string,
  workspaceIds: readonly string[],
  store?: QueryCacheStore
): Promise<void> => {
  if (userId === '') return;
  const kept = new Set(
    workspaceIds.map((workspaceId) => persistedNamespace(userId, workspaceId))
  );
  const isLost = (namespace: string): boolean =>
    namespace.startsWith(NAMESPACE_PREFIX) && !kept.has(namespace);
  const open = running?.namespace;
  if (open !== undefined && isLost(open)) {
    running = null;
    opened = null;
    await clearPersistedPolledQueries(open, store);
    clearPolledQueryCache();
  }
  const held = await listPersistedNamespaces(store);
  await Promise.all(
    held
      .filter(isLost)
      .map((namespace) => clearPersistedPolledQueries(namespace, store))
  );
};

/**
 * Keeps the persister on the signed in person and the open workspace. Until
 * the workspace list has been read, the slug's last known id stands in, so a
 * reload paints from the device copy instead of waiting on that read.
 */
export const useQueryPersistence = (
  userId: string | undefined,
  slug: string | undefined,
  workspaceId: string
): void => {
  const routeSlug = slug ?? '';
  const resolved =
    workspaceId !== ''
      ? workspaceId
      : ((routeSlug === '' ? null : rememberedWorkspaceId(routeSlug)) ?? '');

  useEffect(() => {
    rememberWorkspaceId(routeSlug, workspaceId);
  }, [routeSlug, workspaceId]);

  useEffect(() => {
    if (userId === undefined || userId === '' || resolved === '') return;
    startQueryPersistence(userId, resolved);
  }, [userId, resolved]);
};

/**
 * Deletes the local store from this browser. Sign out, a session that cannot
 * be refreshed, and account deletion all end here, through the same hook that
 * clears the persisted query cache. Every tab is told first, so each closes
 * its connection and drops what it holds in memory, and then every store
 * database is deleted.
 *
 * The browser's own list of databases is the main source, and a small index
 * in local storage of every store database this bundle opened backs it up
 * where `indexedDB.databases()` is missing.
 */

import { z } from 'zod';
import { openBrowserChannel } from './channel';
import {
  LOCAL_STORE_PREFIX,
  LOCAL_STORE_WIPE_CHANNEL,
  parseLocalStoreName,
} from './names';
import type { OpenChannel } from './types';

/** Where the names of the store databases this browser opened are kept. */
export const LOCAL_STORE_REGISTRY_KEY = 'standupless.localStore.databases';

const RegistrySchema = z.array(z.string());

/**
 * The store database names the local storage index holds.
 *
 * @returns The names, empty when the index is missing or unreadable.
 */
const readRegistry = (): string[] => {
  try {
    const raw = globalThis.localStorage.getItem(LOCAL_STORE_REGISTRY_KEY);
    if (raw === null) return [];
    const parsed = RegistrySchema.safeParse(JSON.parse(raw));
    return parsed.success ? parsed.data : [];
  } catch {
    return [];
  }
};

/**
 * Replaces the local storage index of store database names.
 *
 * @param names - The names to keep; an empty list removes the index.
 */
const writeRegistry = (names: readonly string[]): void => {
  try {
    if (names.length === 0) {
      globalThis.localStorage.removeItem(LOCAL_STORE_REGISTRY_KEY);
    } else {
      globalThis.localStorage.setItem(
        LOCAL_STORE_REGISTRY_KEY,
        JSON.stringify([...new Set(names)])
      );
    }
  } catch {
    return;
  }
};

/**
 * Records that a store database exists, so a wipe finds it where the browser cannot list databases.
 *
 * @param name - The database name.
 */
export const registerLocalStore = (name: string): void => {
  const names = readRegistry();
  if (!names.includes(name)) writeRegistry([...names, name]);
};

/**
 * Every store database this browser holds, from the browser's list and the local index.
 *
 * @param factory - The IndexedDB factory to list.
 * @returns The database names that start with the store prefix.
 */
export const listLocalStores = async (
  factory: IDBFactory
): Promise<string[]> => {
  const names = new Set(readRegistry());
  if (typeof factory.databases === 'function') {
    try {
      for (const info of await factory.databases()) {
        if (info.name?.startsWith(LOCAL_STORE_PREFIX) === true) {
          names.add(info.name);
        }
      }
    } catch {
      void 0;
    }
  }
  return [...names].filter((name) => name.startsWith(LOCAL_STORE_PREFIX));
};

/**
 * Deletes one database. A delete another tab's open connection blocks waits
 * until that tab closes it, which every store connection does on a version
 * change. A frozen tab cannot hear the change, so the wait can last until that
 * tab wakes or closes.
 *
 * @param factory - The IndexedDB factory.
 * @param name - The database to delete.
 * @returns Resolves once the database is gone.
 * @throws DOMException when the browser refuses the delete.
 */
export const deleteDatabase = (
  factory: IDBFactory,
  name: string
): Promise<void> =>
  new Promise((resolve, reject) => {
    const request = factory.deleteDatabase(name);
    request.onsuccess = () => {
      resolve();
    };
    request.onerror = () => {
      reject(request.error ?? new Error(`Could not delete ${name}`));
    };
  });

/**
 * Removes deleted names from the local index.
 *
 * @param deleted - The names that were deleted.
 */
const forget = (deleted: readonly string[]): void => {
  writeRegistry(readRegistry().filter((name) => !deleted.includes(name)));
};

/**
 * Deletes databases side by side. Each name leaves the local index as soon as
 * its own database is gone, so one that waits on a frozen tab holds back no
 * other, and one the browser refuses to delete stays listed for the next try.
 *
 * @param factory - The IndexedDB factory.
 * @param names - The databases to delete.
 * @returns The names deleted, once every delete has settled.
 */
const deleteAll = async (
  factory: IDBFactory,
  names: readonly string[]
): Promise<string[]> => {
  const results = await Promise.allSettled(
    names.map(async (name) => {
      await deleteDatabase(factory, name);
      forget([name]);
    })
  );
  return names.filter((_, index) => results[index]?.status === 'fulfilled');
};

/**
 * Deletes the store databases of one person and workspace written under any other schema version.
 *
 * @param factory - The IndexedDB factory.
 * @param userId - The signed in person.
 * @param workspaceId - The workspace copied.
 * @param version - The schema version to keep.
 * @returns The names deleted.
 */
export const discardStaleVersions = async (
  factory: IDBFactory,
  userId: string,
  workspaceId: string,
  version: number
): Promise<string[]> => {
  const stale = (await listLocalStores(factory)).filter((name) => {
    const parts = parseLocalStoreName(name);
    return (
      parts !== null &&
      parts.userId === userId &&
      parts.workspaceId === workspaceId &&
      parts.version !== version
    );
  });
  return deleteAll(factory, stale);
};

/**
 * Deletes every store database that belongs to anyone but the signed in
 * person, so a sign out wipe that failed cannot leave the last person's copy
 * readable by the next. Names that are not store databases are never touched,
 * and a database the browser refuses to delete stays in the local index so the
 * next start tries it again.
 *
 * @param factory - The IndexedDB factory.
 * @param userId - The signed in person, whose databases are kept.
 * @returns The names deleted.
 */
export const discardOtherUsers = async (
  factory: IDBFactory,
  userId: string
): Promise<string[]> => {
  const others = (await listLocalStores(factory)).filter((name) => {
    const parts = parseLocalStoreName(name);
    return parts !== null && parts.userId !== userId;
  });
  return deleteAll(factory, others);
};

/** What a wipe runs against; each defaults to the browser's own. */
export interface WipeOptions {
  /** The IndexedDB factory, or null where the browser has none. */
  factory?: IDBFactory | null;
  /** Opens the channel every tab hears the wipe on. */
  openChannel?: OpenChannel;
}

/**
 * The browser's IndexedDB factory, or null where there is none.
 *
 * @returns The factory.
 */
export const browserIndexedDb = (): IDBFactory | null =>
  typeof globalThis.indexedDB === 'undefined' ? null : globalThis.indexedDB;

/**
 * Tells every tab to close its store, then deletes every store database in
 * this browser. Never throws, since it runs on the way out of a session.
 *
 * @param options - The factory and channel to use instead of the browser's.
 * @returns The names deleted.
 */
export const wipeLocalStores = async (
  options: WipeOptions = {}
): Promise<string[]> => {
  const factory =
    options.factory === undefined ? browserIndexedDb() : options.factory;
  const open = options.openChannel ?? openBrowserChannel;
  try {
    const channel = open(LOCAL_STORE_WIPE_CHANNEL);
    channel.post({ type: 'wipe' });
    channel.close();
  } catch {
    void 0;
  }
  if (factory === null) {
    writeRegistry([]);
    return [];
  }
  const names = await listLocalStores(factory);
  return deleteAll(factory, names);
};

/**
 * Tells every tab to close and forget the stores it names.
 *
 * @param open - Opens the channel the tabs hear it on.
 * @param names - The database names.
 */
const announceDiscard = (open: OpenChannel, names: readonly string[]): void => {
  try {
    const channel = open(LOCAL_STORE_WIPE_CHANNEL);
    channel.post({ type: 'discard', names });
    channel.close();
  } catch {
    return;
  }
};

/**
 * Deletes one person's store databases for every workspace they no longer
 * have, telling each tab first so a tab still showing one drops it from
 * memory. An empty list of workspaces deletes all of that person's databases.
 * Other people's databases are left alone. Never rejects; a database the
 * browser refuses to delete stays in the local index, so a later call tries
 * it again.
 *
 * @param userId - The signed in person.
 * @param workspaceIds - The workspaces they still have, from a read that succeeded.
 * @param options - The factory and channel to use instead of the browser's.
 * @returns The names deleted.
 */
export const discardLostWorkspaces = async (
  userId: string,
  workspaceIds: readonly string[],
  options: WipeOptions = {}
): Promise<string[]> => {
  const factory =
    options.factory === undefined ? browserIndexedDb() : options.factory;
  if (factory === null) return [];
  const names = (await listLocalStores(factory)).filter((name) => {
    const parts = parseLocalStoreName(name);
    return (
      parts !== null &&
      parts.userId === userId &&
      !workspaceIds.includes(parts.workspaceId)
    );
  });
  if (names.length === 0) return [];
  announceDiscard(options.openChannel ?? openBrowserChannel, names);
  return deleteAll(factory, names);
};

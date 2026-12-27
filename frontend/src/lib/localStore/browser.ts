/**
 * Builds the local store against the browser: its IndexedDB, its Web Locks,
 * its BroadcastChannel, the Standupless sync routes, and the realtime socket
 * and page visibility that ask the leader to pull the change feed. This module and
 * everything it imports load only when the `local_store` flag is on, so none
 * of it reaches the initial bundle.
 */

import {
  getSyncIssuePage,
  getSyncReference,
  pullSyncChanges,
} from '../../api/sync';
import {
  isRealtimeHealthy,
  subscribeRealtimeHealth,
  subscribeRealtimeNotices,
} from '../realtime';
import { openBrowserChannel } from './channel';
import { browserLocks } from './leader';
import type { PullTriggers } from './puller';
import { LocalStore, type SyncSource } from './store';
import { browserIndexedDb } from './wipe';

/**
 * The sync routes of one workspace as a store's source.
 *
 * @param workspaceId - The workspace read.
 * @returns The source.
 */
export const apiSyncSource = (workspaceId: string): SyncSource => ({
  reference: (signal) => getSyncReference(workspaceId, signal),
  issuePage: (teamId, phase, cursor, signal) =>
    getSyncIssuePage(workspaceId, teamId, phase, cursor, signal),
  changes: (request, signal) => pullSyncChanges(workspaceId, request, signal),
});

/**
 * The open page's realtime socket and visibility as the leader's pull triggers.
 * The socket is the one the workspace already holds; no second one opens.
 *
 * @returns The triggers.
 */
export const browserPullTriggers = (): PullTriggers => ({
  subscribeNotices: (listener) =>
    subscribeRealtimeNotices(() => {
      listener();
    }),
  subscribeHealth: subscribeRealtimeHealth,
  isHealthy: isRealtimeHealthy,
  subscribeVisibility: (listener) => {
    if (typeof document === 'undefined') return () => undefined;
    const onChange = (): void => {
      listener(document.visibilityState === 'visible');
    };
    document.addEventListener('visibilitychange', onChange);
    return () => {
      document.removeEventListener('visibilitychange', onChange);
    };
  },
});

/**
 * Asks the browser to keep the store through storage pressure.
 *
 * @returns Whether the browser agreed; false where it cannot be asked.
 */
const persistStorage = async (): Promise<boolean> => {
  const navigator = globalThis.navigator;
  if (
    !('storage' in navigator) ||
    typeof navigator.storage.persist !== 'function'
  ) {
    return false;
  }
  return navigator.storage.persist();
};

/**
 * Builds and opens the store for one person and workspace.
 *
 * @param userId - The signed in person.
 * @param workspaceId - The workspace copied.
 * @returns The open store, or null where the browser has no IndexedDB.
 * @throws DOMException when the browser refuses to open the database.
 */
export const startBrowserLocalStore = async (
  userId: string,
  workspaceId: string
): Promise<LocalStore | null> => {
  const factory = browserIndexedDb();
  if (factory === null) return null;
  const store = new LocalStore({
    userId,
    workspaceId,
    factory,
    locks: browserLocks(),
    openChannel: openBrowserChannel,
    source: apiSyncSource(workspaceId),
    persist: persistStorage,
    triggers: browserPullTriggers(),
  });
  await store.start();
  return store;
};

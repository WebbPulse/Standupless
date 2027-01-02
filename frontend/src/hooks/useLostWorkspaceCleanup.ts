/**
 * Deletes what this browser saved for a workspace once the signed in person
 * no longer has it, in the saved query cache and in the local store.
 */

import { useEffect, useRef } from 'react';
import type { WorkspaceRead } from '../types/Api';
import { isLocalStoreEnabled } from '../lib/localStore/flag';
import { discardLostNamespaces } from '../lib/queryPersistence';

/** When this page loaded, which every list painted from the device predates. */
const loadedAt = Date.now();

/**
 * Deletes one person's saved data for every workspace not listed, and all of
 * any earlier person's. With the `local_store` flag off, all local store
 * databases go; edits still being sent are held in memory, not in a database,
 * so they finish or say they failed as usual. Never rejects.
 *
 * @param userId - The signed in person.
 * @param workspaceIds - The workspaces they still have, from a read that succeeded.
 */
export const discardLostWorkspaceData = async (
  userId: string,
  workspaceIds: readonly string[]
): Promise<void> => {
  await Promise.allSettled([
    discardLostNamespaces(userId, workspaceIds),
    import('../lib/localStore/wipe').then(async (wipe) => {
      const factory = wipe.browserIndexedDb();
      await Promise.allSettled([
        wipe.discardLostWorkspaces(
          userId,
          isLocalStoreEnabled() ? workspaceIds : []
        ),
        factory === null ? [] : wipe.discardOtherUsers(factory, userId),
      ]);
    }),
  ]);
};

/**
 * Runs the cleanup whenever a live workspace list names a different set of
 * workspaces than the last one did, when the person or the `local_store` flag
 * has changed since, and once for the first live list after a load, which
 * covers access that ended while this device was offline. A list painted from
 * the device, or a read that failed, deletes nothing.
 *
 * @param userId - The signed in person, or undefined before the session is known.
 * @param workspaces - The workspace list held, or null before one is.
 * @param lastUpdatedAt - When that list was last read, in epoch milliseconds.
 */
export const useLostWorkspaceCleanup = (
  userId: string | undefined,
  workspaces: readonly WorkspaceRead[] | null,
  lastUpdatedAt: number | null
): void => {
  const cleaned = useRef('');

  useEffect(() => {
    if (userId === undefined || userId === '' || workspaces === null) return;
    if (lastUpdatedAt === null || lastUpdatedAt < loadedAt) return;
    const ids = workspaces.map((workspace) => workspace.id);
    const signature = JSON.stringify([
      userId,
      isLocalStoreEnabled(),
      ...[...ids].sort(),
    ]);
    if (cleaned.current === signature) return;
    cleaned.current = signature;
    void discardLostWorkspaceData(userId, ids);
  }, [userId, workspaces, lastUpdatedAt]);
};

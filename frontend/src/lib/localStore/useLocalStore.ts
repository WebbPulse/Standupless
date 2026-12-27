/**
 * Opens the local store for the signed in person and the open workspace while
 * the `local_store` flag is on, and closes it when either changes or the
 * workspace unmounts. With the flag off it does nothing at all: the store's
 * code is loaded only through a dynamic import behind the flag.
 */

import { useEffect, useState } from 'react';
import { clearCurrentLocalStore, setCurrentLocalStore } from './current';
import { isLocalStoreEnabled } from './flag';
import type { LocalStore } from './store';

/**
 * Keeps the local store open for one person and workspace.
 *
 * @param userId - The signed in person, or undefined before the session is known.
 * @param workspaceId - The open workspace, or empty before it resolves.
 * @param enabled - Whether the flag is on, read from local storage unless given.
 * @returns The open store, or null while the flag is off or the store is opening.
 */
export const useLocalStore = (
  userId: string | undefined,
  workspaceId: string,
  enabled: boolean = isLocalStoreEnabled()
): LocalStore | null => {
  const [store, setStore] = useState<LocalStore | null>(null);

  useEffect(() => {
    if (!enabled || userId === undefined || userId === '') return;
    if (workspaceId === '') return;
    let cancelled = false;
    let opened: LocalStore | null = null;
    import('./browser')
      .then(({ startBrowserLocalStore }) =>
        startBrowserLocalStore(userId, workspaceId)
      )
      .then((started) => {
        if (started === null) return;
        if (cancelled) {
          started.close();
          return;
        }
        opened = started;
        setCurrentLocalStore(started, workspaceId);
        setStore(started);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
      if (opened !== null) clearCurrentLocalStore(opened);
      opened?.close();
      setStore(null);
    };
  }, [enabled, userId, workspaceId]);

  return store;
};

/**
 * The local store the open workspace runs, so a list can read from it without
 * the workspace layout threading it down. At most one store is current: the
 * layout opens one per person and workspace and clears it on the way out.
 */

import { useSyncExternalStore } from 'react';
import type { LocalStore } from './store';

let current: LocalStore | null = null;
let currentWorkspaceId = '';
const listeners = new Set<() => void>();

/**
 * Makes a store current, or clears it.
 *
 * @param store - The open store, or null.
 * @param workspaceId - The workspace it holds, or '' when cleared.
 */
export const setCurrentLocalStore = (
  store: LocalStore | null,
  workspaceId: string
): void => {
  current = store;
  currentWorkspaceId = store === null ? '' : workspaceId;
  for (const listener of [...listeners]) listener();
};

/**
 * Clears the current store only when it is still the one given, so a store
 * closing late never clears the one that replaced it.
 *
 * @param store - The store closing.
 */
export const clearCurrentLocalStore = (store: LocalStore): void => {
  if (current === store) setCurrentLocalStore(null, '');
};

/**
 * Subscribes to the current store changing.
 *
 * @param listener - Called after each change.
 * @returns Unsubscribes.
 */
const subscribe = (listener: () => void): (() => void) => {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
};

/**
 * The store current for a workspace.
 *
 * @param workspaceId - The workspace.
 * @returns The current store, or null when none is open for it.
 */
export const currentLocalStore = (workspaceId: string): LocalStore | null =>
  workspaceId !== '' && currentWorkspaceId === workspaceId ? current : null;

/**
 * The store current for a workspace, re-rendering when it opens or closes.
 *
 * @param workspaceId - The workspace.
 * @returns The current store, or null when none is open for it.
 */
export const useCurrentLocalStore = (workspaceId: string): LocalStore | null =>
  useSyncExternalStore(subscribe, () => currentLocalStore(workspaceId));

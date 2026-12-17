/**
 * The gate that reads with nothing to show on a page's first paint wait
 * behind, such as the shell's badges and an issue view's customers and
 * releases. The API answers over HTTP/1.1, so a browser opens at most six
 * connections to it, and every read started beside the first issues page
 * queues that page or shares its bandwidth.
 *
 * An issue view claims the gate when it mounts and opens it once its first
 * page has settled. The workspace shell opens an unclaimed gate shortly after
 * the workspace is known, and a claimed one after a cap, so a page without
 * issues, or a first page that never settles, does not hold the badges back
 * for long. Once open, the gate stays open for the rest of the page load.
 */

import { useEffect, useLayoutEffect, useSyncExternalStore } from 'react';

/** How long the shell waits for an issue view to claim the gate. */
export const SECONDARY_READS_UNCLAIMED_MS = 300;

/** The longest the shell holds its reads for a claimed first page. */
export const SECONDARY_READS_CAP_MS = 4000;

/** Whether the gate is open, and whether an issue view will open it. */
interface GateState {
  open: boolean;
  claimed: boolean;
}

/** The gate as it stands for this page load. */
let gate: GateState = { open: false, claimed: false };

/** The components waiting to hear the gate open. */
const listeners = new Set<() => void>();

/** Tells every listener the gate changed. */
const announce = (): void => {
  for (const listener of listeners) listener();
};

/**
 * Listens for the gate to change.
 *
 * @param listener - Called on every change.
 * @returns Stops listening.
 */
const subscribe = (listener: () => void): (() => void) => {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
};

/**
 * Whether the gate is open.
 *
 * @returns True once the secondary reads may start.
 */
const snapshot = (): boolean => gate.open;

/** Opens the gate, starting every read waiting behind it. */
export const openSecondaryReads = (): void => {
  if (gate.open) return;
  gate = { open: true, claimed: gate.claimed };
  announce();
};

/**
 * Marks that an issue view will open the gate once its first page settles,
 * so the shell holds its reads until then or until the cap.
 */
export const claimSecondaryReads = (): void => {
  if (gate.open || gate.claimed) return;
  gate = { open: false, claimed: true };
};

/** Closes the gate and drops its claim, as a new page load starts. */
export const resetSecondaryReads = (): void => {
  gate = { open: false, claimed: false };
  announce();
};

/**
 * Whether the secondary reads may start, rendering again when the gate opens.
 *
 * @returns True once the gate is open.
 */
export const useSecondaryReadsOpen = (): boolean =>
  useSyncExternalStore(subscribe, snapshot, snapshot);

/**
 * Opens the gate for the shell: soon after `ready` when no issue view has
 * claimed it, and at the cap when one has.
 *
 * @param ready - Whether the workspace is known, so its reads could start.
 * @returns True once the gate is open.
 */
export const useSecondaryReadsFallback = (ready: boolean): boolean => {
  const open = useSecondaryReadsOpen();
  useEffect(() => {
    if (!ready || open) return undefined;
    const unclaimed = setTimeout(() => {
      if (!gate.claimed) openSecondaryReads();
    }, SECONDARY_READS_UNCLAIMED_MS);
    const cap = setTimeout(openSecondaryReads, SECONDARY_READS_CAP_MS);
    return () => {
      clearTimeout(unclaimed);
      clearTimeout(cap);
    };
  }, [ready, open]);
  return open;
};

/**
 * Claims the gate for an issue view and opens it once the view's first page
 * has settled, after the commit that painted its rows.
 *
 * @param settled - Whether the first issues page has answered.
 * @returns True once the gate is open.
 */
export const useFirstPageGate = (settled: boolean): boolean => {
  const open = useSecondaryReadsOpen();
  useLayoutEffect(() => {
    claimSecondaryReads();
  }, []);
  useEffect(() => {
    if (settled) openSecondaryReads();
  }, [settled]);
  return open;
};

/**
 * Elects one tab to own the store through the Web Locks API. The tab that
 * holds the lock is the leader: the only one that writes IndexedDB and calls
 * the sync routes. The lock is held until the tab stops leading or closes,
 * and the browser then grants it to the next tab waiting.
 */

/** The Web Locks API, narrowed to the one call the election makes. */
export interface LockManagerLike {
  /**
   * Waits for the named lock and holds it until the callback's promise settles.
   *
   * @param name - The lock name.
   * @param options - A signal that gives up waiting.
   * @param callback - Runs while the lock is held.
   * @returns Settles when the lock is released, or rejects when the wait is aborted.
   */
  request(
    name: string,
    options: { signal: AbortSignal },
    callback: () => Promise<void>
  ): Promise<unknown>;
}

/** One tab's place in an election. */
export interface Leadership {
  /** True while this tab holds the lock. */
  readonly leading: boolean;
  /** Stops waiting for the lock, or gives it up when held. */
  stop(): void;
}

/**
 * The browser's lock manager, or null where it has none.
 *
 * @returns The lock manager.
 */
export const browserLocks = (): LockManagerLike | null =>
  typeof globalThis.navigator === 'undefined' ||
  typeof globalThis.navigator.locks === 'undefined'
    ? null
    : globalThis.navigator.locks;

/**
 * Joins the election for a lock. Without a lock manager the tab leads at
 * once, which is right for a browser with one tab of the app and harmless
 * otherwise, since every write is idempotent.
 *
 * @param locks - The lock manager, or null where there is none.
 * @param name - The lock to hold.
 * @param onLead - Called once, when this tab takes the lock, with a signal aborted when it stops leading.
 * @returns The tab's place in the election.
 */
export const electLeader = (
  locks: LockManagerLike | null,
  name: string,
  onLead: (signal: AbortSignal) => void
): Leadership => {
  const controller = new AbortController();
  let leading = false;
  let release: () => void = () => undefined;
  const held = new Promise<void>((resolve) => {
    release = resolve;
  });

  if (locks === null) {
    leading = true;
    onLead(controller.signal);
  } else {
    locks
      .request(name, { signal: controller.signal }, async () => {
        if (controller.signal.aborted) return;
        leading = true;
        onLead(controller.signal);
        await held;
        leading = false;
      })
      .catch(() => undefined);
  }

  return {
    get leading() {
      return leading;
    },
    stop() {
      controller.abort();
      leading = false;
      release();
    },
  };
};

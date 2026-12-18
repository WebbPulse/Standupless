/**
 * A stand-in for the browser's IntersectionObserver, so a test can bring a
 * list end into reach on demand instead of jsdom, which has no observer.
 */

import { vi } from 'vitest';

/** What an observer callback reads of each entry. */
type Watcher = (
  entries: readonly Pick<IntersectionObserverEntry, 'isIntersecting'>[]
) => void;

/** The live observers' callbacks, in the order they were made. */
const watchers = new Set<Watcher>();

/** Records each callback while it observes, and forgets it on disconnect. */
class FakeObserver {
  private readonly callback: Watcher;

  /**
   * Keeps the callback until the observer starts watching.
   *
   * @param callback - Told when the target crosses the reach.
   */
  constructor(callback: Watcher) {
    this.callback = callback;
  }

  /** Starts watching: the callback can now be reached. */
  observe(): void {
    watchers.add(this.callback);
  }

  /** Stops watching. */
  disconnect(): void {
    watchers.delete(this.callback);
  }
}

/** Replaces the global observer with the fake and forgets earlier callbacks. */
export const installFakeIntersectionObserver = (): void => {
  watchers.clear();
  vi.stubGlobal('IntersectionObserver', FakeObserver);
};

/** Brings every watched target into reach. */
export const scrollListEndIntoReach = (): void => {
  for (const watch of [...watchers]) {
    watch([{ isIntersecting: true }]);
  }
};

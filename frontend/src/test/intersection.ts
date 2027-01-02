/**
 * A stand-in for the browser's IntersectionObserver, so a test can bring a
 * list end into reach on demand instead of jsdom, which has no observer.
 */

import { act } from '@testing-library/react';
import { waitForListEndTrigger } from '@webbpulse/api-client/testing';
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

/** Takes every watched target out of reach, the way scrolling back up does. */
export const scrollListEndOutOfReach = (): void => {
  for (const watch of [...watchers]) {
    watch([{ isIntersecting: false }]);
  }
};

/** Brings every watched target into reach. */
export const scrollListEndIntoReach = (): void => {
  for (const watch of [...watchers]) {
    watch([{ isIntersecting: true }]);
  }
};

/**
 * Waits until a list end is being watched, then brings it into reach.
 *
 * A page renders its rows before React runs the effect that starts the
 * observer, so firing straight after the rows appear can find nothing to
 * reach.
 *
 * @returns Once the watched list ends have been reached.
 */
export const reachListEnd = async (): Promise<void> => {
  await waitForListEndTrigger();
  act(() => {
    scrollListEndIntoReach();
  });
};

/**
 * When the leader pulls the change feed: a burst of notices is one pull, a
 * reconnect pulls at once, a return after a minute hidden pulls, the fallback
 * timer runs faster while the socket is down, and pulls never overlap.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { FakeTriggers } from '../../test/localStore';
import {
  ChangePuller,
  PULL_DEBOUNCE_MS,
  PULL_FALLBACK_DOWN_MS,
  PULL_FALLBACK_UP_MS,
  PULL_HIDDEN_MS,
} from './puller';

let triggers: FakeTriggers;
let pulls: number;
let puller: ChangePuller;

/**
 * Builds and starts a puller whose pull only counts, and lets its catch-up pull settle.
 *
 * @param healthy - Whether the socket starts open.
 * @param pull - The pull to run instead of the counting one.
 */
const startPuller = async (
  healthy = true,
  pull?: () => Promise<void>
): Promise<void> => {
  triggers = new FakeTriggers(healthy);
  puller = new ChangePuller(
    pull ??
      (() => {
        pulls += 1;
        return Promise.resolve();
      }),
    triggers
  );
  puller.start();
  await puller.whenSettled();
};

beforeEach(() => {
  vi.useFakeTimers();
  pulls = 0;
});

afterEach(() => {
  puller.stop();
  vi.useRealTimers();
});

describe('ChangePuller', () => {
  it('pulls once on start to catch up', async () => {
    await startPuller();

    expect(pulls).toBe(1);
  });

  it('gathers a burst of notices into one pull after the debounce', async () => {
    await startPuller();
    triggers.notice();
    triggers.notice();
    triggers.notice();
    await vi.advanceTimersByTimeAsync(PULL_DEBOUNCE_MS - 1);
    expect(pulls).toBe(1);

    await vi.advanceTimersByTimeAsync(1);

    expect(pulls).toBe(2);
  });

  it('pulls at once when the socket reconnects', async () => {
    await startPuller(false);
    triggers.setHealthy(true);
    await puller.whenSettled();

    expect(pulls).toBe(2);
  });

  it('falls back to a pull every 30 seconds while the socket is down', async () => {
    await startPuller(false);
    await vi.advanceTimersByTimeAsync(PULL_FALLBACK_DOWN_MS);
    expect(pulls).toBe(2);
    await vi.advanceTimersByTimeAsync(PULL_FALLBACK_DOWN_MS);

    expect(pulls).toBe(3);
  });

  it('falls back only every 5 minutes while the socket is up', async () => {
    await startPuller(true);
    await vi.advanceTimersByTimeAsync(PULL_FALLBACK_DOWN_MS);
    expect(pulls).toBe(1);

    await vi.advanceTimersByTimeAsync(
      PULL_FALLBACK_UP_MS - PULL_FALLBACK_DOWN_MS
    );

    expect(pulls).toBe(2);
  });

  it('moves to the short fallback when the socket drops', async () => {
    await startPuller(true);
    triggers.setHealthy(false);
    await vi.advanceTimersByTimeAsync(PULL_FALLBACK_DOWN_MS);

    expect(pulls).toBe(2);
  });

  it('pulls when the page is shown after a minute hidden, and not sooner', async () => {
    await startPuller();
    triggers.setVisible(false);
    await vi.advanceTimersByTimeAsync(10 * 1000);
    triggers.setVisible(true);
    await puller.whenSettled();
    expect(pulls).toBe(1);

    triggers.setVisible(false);
    await vi.advanceTimersByTimeAsync(PULL_HIDDEN_MS);
    triggers.setVisible(true);
    await puller.whenSettled();

    expect(pulls).toBe(2);
  });

  it('runs one pull at a time and serves requests made meanwhile with one more', async () => {
    let running = 0;
    let most = 0;
    const releases: (() => void)[] = [];
    triggers = new FakeTriggers();
    puller = new ChangePuller(() => {
      pulls += 1;
      running += 1;
      most = Math.max(most, running);
      return new Promise<void>((resolve) => {
        releases.push(() => {
          running -= 1;
          resolve();
        });
      });
    }, triggers);
    puller.start();
    puller.request();
    puller.request();
    puller.request();
    releases.shift()?.();
    await vi.advanceTimersByTimeAsync(0);
    releases.shift()?.();
    await puller.whenSettled();

    expect(pulls).toBe(2);
    expect(most).toBe(1);
  });

  it('keeps pulling after a pull fails', async () => {
    let fail = true;
    await startPuller(false, () => {
      pulls += 1;
      if (fail) {
        fail = false;
        return Promise.reject(new Error('offline'));
      }
      return Promise.resolve();
    });
    await vi.advanceTimersByTimeAsync(PULL_FALLBACK_DOWN_MS);

    expect(pulls).toBe(2);
  });

  it('stops listening and cancels its timers on stop', async () => {
    await startPuller(false);
    puller.stop();
    triggers.notice();
    triggers.setHealthy(true);
    await vi.advanceTimersByTimeAsync(PULL_FALLBACK_UP_MS);

    expect(pulls).toBe(1);
    expect(triggers.listenerCount).toBe(0);
  });
});

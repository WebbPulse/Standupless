/**
 * Pages loaded on demand: one fetch however often a page is asked for, a
 * failed fetch asked for again, and idle prefetching that fetches one page per
 * idle moment, in order, skipping failures and stopping when cancelled.
 */

import { afterEach, describe, expect, it, vi } from 'vitest';
import { lazyPage, prefetchOnIdle, type PageModule } from './lazyPage';

/** A module holding a page that draws nothing. */
const pageModule = (): PageModule => ({ default: () => null });

/** Idle callbacks queued by the stubbed `requestIdleCallback`, by handle. */
const idleQueue = new Map<number, () => void>();

/** Replaces `requestIdleCallback` with a queue the test drains by hand. */
const stubIdleCallbacks = (): void => {
  idleQueue.clear();
  let lastHandle = 0;
  vi.stubGlobal('requestIdleCallback', (run: () => void): number => {
    lastHandle += 1;
    idleQueue.set(lastHandle, run);
    return lastHandle;
  });
  vi.stubGlobal('cancelIdleCallback', (handle: number): void => {
    idleQueue.delete(handle);
  });
};

/** Runs the oldest queued idle callback, then lets its fetch settle. */
const runIdle = async (): Promise<void> => {
  const [entry] = idleQueue;
  if (entry !== undefined) {
    const [handle, run] = entry;
    idleQueue.delete(handle);
    run();
  }
  await new Promise((resolve) => setTimeout(resolve, 0));
};

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe('lazyPage', () => {
  it('fetches a page once however often it is asked for', async () => {
    const load = vi.fn(() => Promise.resolve(pageModule()));
    const page = lazyPage(load);

    await Promise.all([page.preload(), page.preload()]);
    await page.preload();

    expect(load).toHaveBeenCalledTimes(1);
  });

  it('asks again after a failed fetch', async () => {
    const module = pageModule();
    const load = vi
      .fn<() => Promise<PageModule>>()
      .mockRejectedValueOnce(new Error('chunk gone'))
      .mockResolvedValueOnce(module);
    const page = lazyPage(load);

    await expect(page.preload()).rejects.toThrow('chunk gone');
    await expect(page.preload()).resolves.toBe(module);
    expect(load).toHaveBeenCalledTimes(2);
  });
});

describe('prefetchOnIdle', () => {
  it('fetches one page per idle moment, most likely first', async () => {
    stubIdleCallbacks();
    const first = vi.fn(() => Promise.resolve(pageModule()));
    const second = vi.fn(() => Promise.resolve(pageModule()));

    prefetchOnIdle([lazyPage(first), lazyPage(second)]);

    expect(first).not.toHaveBeenCalled();
    await runIdle();
    expect(first).toHaveBeenCalledTimes(1);
    expect(second).not.toHaveBeenCalled();
    await runIdle();
    expect(second).toHaveBeenCalledTimes(1);
    expect(idleQueue.size).toBe(0);
  });

  it('skips a page whose fetch fails and goes on to the next', async () => {
    stubIdleCallbacks();
    const failing = vi.fn(() => Promise.reject(new Error('offline')));
    const next = vi.fn(() => Promise.resolve(pageModule()));

    prefetchOnIdle([lazyPage(failing), lazyPage(next)]);

    await runIdle();
    await runIdle();
    expect(failing).toHaveBeenCalledTimes(1);
    expect(next).toHaveBeenCalledTimes(1);
  });

  it('fetches nothing more once cancelled', async () => {
    stubIdleCallbacks();
    const first = vi.fn(() => Promise.resolve(pageModule()));
    const second = vi.fn(() => Promise.resolve(pageModule()));

    const cancel = prefetchOnIdle([lazyPage(first), lazyPage(second)]);
    await runIdle();
    cancel();
    await runIdle();

    expect(first).toHaveBeenCalledTimes(1);
    expect(second).not.toHaveBeenCalled();
  });

  it('falls back to a timer where idle callbacks are not supported', async () => {
    vi.stubGlobal('requestIdleCallback', undefined);
    Reflect.deleteProperty(globalThis, 'requestIdleCallback');
    vi.useFakeTimers();
    const load = vi.fn(() => Promise.resolve(pageModule()));

    prefetchOnIdle([lazyPage(load)]);

    expect(load).not.toHaveBeenCalled();
    await vi.runAllTimersAsync();
    expect(load).toHaveBeenCalledTimes(1);
  });
});

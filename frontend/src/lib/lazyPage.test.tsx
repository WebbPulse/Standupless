/**
 * Route-level code splitting: a lazy page shows the page spinner until its
 * chunk loads, shares one load between render and preload, retries after a
 * failed load, and the idle prefetch warms pages in order only after the
 * document has loaded and the delay has passed.
 */

import { act, render, screen } from '@testing-library/react';
import type React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { lazyPage, prefetchWhenIdle, type PageModule } from './lazyPage';

/** A page module whose load the test settles by hand. */
const deferredModule = (
  text: string
): {
  load: () => Promise<PageModule>;
  settle: () => void;
  fail: (error: Error) => void;
  calls: () => number;
} => {
  let calls = 0;
  let resolve: (module: PageModule) => void = () => undefined;
  let reject: (error: Error) => void = () => undefined;
  const Page: React.FC = () => <p>{text}</p>;
  return {
    load: () => {
      calls += 1;
      return new Promise<PageModule>((onResolve, onReject) => {
        resolve = onResolve;
        reject = onReject;
      });
    },
    settle: () => {
      resolve({ default: Page });
    },
    fail: (error) => {
      reject(error);
    },
    calls: () => calls,
  };
};

describe('lazyPage', () => {
  it('shows the page spinner until the chunk loads, then the page', async () => {
    const module = deferredModule('Projects page');
    const Projects = lazyPage(module.load);

    render(<Projects />);

    expect(screen.getByRole('status')).toBeInTheDocument();
    expect(screen.queryByText('Projects page')).not.toBeInTheDocument();
    await act(async () => {
      module.settle();
      await Promise.resolve();
    });
    expect(await screen.findByText('Projects page')).toBeInTheDocument();
  });

  it('shares one load between preload and render', async () => {
    const module = deferredModule('Inbox page');
    const Inbox = lazyPage(module.load);

    const first = Inbox.preload();
    const second = Inbox.preload();
    module.settle();
    await first;
    render(<Inbox />);

    expect(await screen.findByText('Inbox page')).toBeInTheDocument();
    expect(second).toBe(first);
    expect(module.calls()).toBe(1);
  });

  it('forgets a failed load so the next preload tries again', async () => {
    const module = deferredModule('Views page');
    const Views = lazyPage(module.load);

    const failed = Views.preload();
    module.fail(new Error('chunk missing'));
    await expect(failed).rejects.toThrow('chunk missing');
    const retried = Views.preload();
    module.settle();

    await expect(retried).resolves.toHaveProperty('default');
    expect(module.calls()).toBe(2);
  });
});

describe('prefetchWhenIdle', () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  /** A page whose preload records its order and resolves at once. */
  const recordingPage = (name: string, order: string[]) =>
    lazyPage(() => {
      order.push(name);
      return Promise.resolve({ default: () => null });
    });

  it('preloads nothing before the delay, then each page in order', async () => {
    const order: string[] = [];
    const pages = [
      recordingPage('inbox', order),
      recordingPage('views', order),
    ];

    prefetchWhenIdle(pages, 1000);
    await vi.advanceTimersByTimeAsync(999);
    expect(order).toEqual([]);
    await vi.advanceTimersByTimeAsync(5000);

    expect(order).toEqual(['inbox', 'views']);
  });

  it('preloads nothing once cancelled', async () => {
    const order: string[] = [];
    const cancel = prefetchWhenIdle([recordingPage('inbox', order)], 1000);

    cancel();
    await vi.advanceTimersByTimeAsync(10000);

    expect(order).toEqual([]);
  });

  it('stops at the first failed preload', async () => {
    const order: string[] = [];
    const broken = lazyPage(() => {
      order.push('broken');
      return Promise.reject(new Error('chunk missing'));
    });

    prefetchWhenIdle([broken, recordingPage('views', order)], 0);
    await vi.advanceTimersByTimeAsync(5000);

    expect(order).toEqual(['broken']);
  });

  it('preloads nothing when the visitor saves data', async () => {
    const order: string[] = [];
    vi.stubGlobal('navigator', {
      ...navigator,
      connection: { saveData: true },
    });

    prefetchWhenIdle([recordingPage('inbox', order)], 0);
    await vi.advanceTimersByTimeAsync(5000);
    vi.unstubAllGlobals();

    expect(order).toEqual([]);
  });
});

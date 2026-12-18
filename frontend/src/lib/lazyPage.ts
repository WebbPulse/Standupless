/**
 * Pages the router loads on demand. Each page outside the issue views is its
 * own chunk, so the entry the browser must parse before the first render holds
 * only the shell and the pages most visits open. A page can be fetched ahead of
 * a navigation, while the browser is idle, so the chunk is usually in memory by
 * the time someone opens it.
 */

import { lazy, type ComponentType, type LazyExoticComponent } from 'react';

/** A module whose default export is a page that takes no props. */
export interface PageModule {
  default: ComponentType;
}

/** A page loaded on demand, and the call that fetches it ahead of time. */
export interface LazyPage {
  /** The page, suspending its first render until its chunk has loaded. */
  readonly Page: LazyExoticComponent<ComponentType>;
  /** Fetches the page's chunk; every call shares one request. */
  readonly preload: () => Promise<PageModule>;
}

/** The longest wait for an idle moment before the next page is fetched anyway. */
export const PREFETCH_IDLE_TIMEOUT_MS = 2000;

/**
 * Declares a page the router loads on demand. A failed fetch is forgotten, so
 * the next render or preload asks again rather than replaying the failure.
 *
 * @param load - Imports the page's module.
 * @returns The page and its preload call.
 */
export const lazyPage = (load: () => Promise<PageModule>): LazyPage => {
  let pending: Promise<PageModule> | undefined;
  const preload = (): Promise<PageModule> => {
    pending ??= load().catch((error: unknown) => {
      pending = undefined;
      throw error;
    });
    return pending;
  };
  return { Page: lazy(preload), preload };
};

/**
 * Runs a callback when the browser is next idle, or after a short timeout
 * where idle callbacks are not supported.
 *
 * @param run - What to run.
 * @returns A call that cancels it.
 */
const whenIdle = (run: () => void): (() => void) => {
  if ('requestIdleCallback' in globalThis) {
    const handle = globalThis.requestIdleCallback(run, {
      timeout: PREFETCH_IDLE_TIMEOUT_MS,
    });
    return () => {
      globalThis.cancelIdleCallback(handle);
    };
  }
  const handle = globalThis.setTimeout(run, 1);
  return () => {
    globalThis.clearTimeout(handle);
  };
};

/**
 * Fetches pages one per idle moment, in order, so prefetching never competes
 * with the page being drawn. A page whose fetch fails is skipped; it is asked
 * for again when someone opens it.
 *
 * @param pages - The pages to fetch, most likely first.
 * @returns A call that stops the pages not fetched yet.
 */
export const prefetchOnIdle = (pages: readonly LazyPage[]): (() => void) => {
  let cancel: (() => void) | undefined;
  let stopped = false;
  const next = (index: number): void => {
    const page = pages[index];
    if (stopped || page === undefined) return;
    cancel = whenIdle(() => {
      cancel = undefined;
      void page
        .preload()
        .catch(() => undefined)
        .then(() => {
          next(index + 1);
        });
    });
  };
  next(0);
  return () => {
    stopped = true;
    cancel?.();
  };
};

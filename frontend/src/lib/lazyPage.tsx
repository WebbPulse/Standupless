/**
 * Route-level code splitting. A page built with `lazyPage` lives in a chunk of
 * its own, so the entry chunk every visit parses holds only the shell and the
 * pages a first load lands on. A page has no loading boundary of its own: it
 * suspends to the nearest stable one above it, the workspace layout's content
 * area or the app's root, so the frame around it stays mounted and a
 * navigation, which the router runs as a transition, keeps the current page
 * on screen until the next one can draw. `preload` fetches the chunk ahead of
 * a visit.
 *
 * `preloadMatchedPages` starts the chunks of the page a path opens, for a route
 * whose guard holds back its render.
 *
 * `prefetchWhenIdle` warms the chunks a person is likely to open next, one at
 * a time, only after the page has loaded and a quiet delay has passed, so the
 * prefetch never competes with the first view's own reads on a slow link.
 */

import { isValidElement, lazy, type ComponentType } from 'react';
import type React from 'react';
import { matchRoutes, type RouteObject } from 'react-router-dom';

/** A module whose default export is a page that takes no props. */
export interface PageModule {
  default: ComponentType;
}

/** A page that loads its chunk on first render, or earlier with `preload`. */
export type LazyPage = React.FC & {
  /** Starts loading the page's chunk and resolves once it is loaded. */
  preload: () => Promise<PageModule>;
};

/**
 * Builds a page that loads on demand. Until its chunk is in, rendering it
 * suspends to the nearest Suspense boundary above. A load that fails is
 * forgotten, so the next render or preload tries again instead of repeating
 * the failure.
 *
 * @param load - Imports the page's module, as `() => import('./Page')`.
 * @returns The page, with a `preload` that shares the same load.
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
  const Loaded = lazy(preload);
  const Page: React.FC = () => <Loaded />;
  return Object.assign(Page, { preload });
};

/**
 * Whether a route element's type is a page built with {@link lazyPage}.
 *
 * @param type - The element's component or tag name.
 * @returns True when the page has a chunk to preload.
 */
const isLazyPage = (type: unknown): type is LazyPage =>
  typeof type === 'function' && 'preload' in type;

/**
 * Starts loading every lazy page and layout a path renders, without waiting
 * for a guard above them to let them render. A chunk that fails to load is
 * asked for again by the render that needs it, which reports the failure.
 *
 * @param routes - The route table.
 * @param pathname - The path to match against it.
 */
export const preloadMatchedPages = (
  routes: RouteObject[],
  pathname: string
): void => {
  for (const { route } of matchRoutes(routes, pathname) ?? []) {
    const { element } = route;
    if (isValidElement(element) && isLazyPage(element.type)) {
      element.type.preload().catch(() => undefined);
    }
  }
};

/** How long after the page's load event the prefetch waits before starting. */
export const PREFETCH_DELAY_MS = 5000;

/** The longest wait for an idle moment before the prefetch starts anyway. */
export const PREFETCH_IDLE_TIMEOUT_MS = 2000;

/**
 * Runs a callback when the browser is next idle, or on the next task where
 * idle callbacks are not supported.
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
  const handle = globalThis.setTimeout(run, 0);
  return () => {
    globalThis.clearTimeout(handle);
  };
};

/**
 * Runs a callback once the document has loaded.
 *
 * @param run - What to run.
 * @returns A call that cancels it if it has not run yet.
 */
const whenLoaded = (run: () => void): (() => void) => {
  if (document.readyState === 'complete') {
    run();
    return () => undefined;
  }
  window.addEventListener('load', run, { once: true });
  return () => {
    window.removeEventListener('load', run);
  };
};

/**
 * Whether the visitor asked the browser to save data, in which case nothing
 * is fetched ahead of need.
 *
 * @returns True when the connection reports save-data.
 */
const savesData = (): boolean => {
  const connection: unknown = Reflect.get(navigator, 'connection');
  return (
    typeof connection === 'object' &&
    connection !== null &&
    Reflect.get(connection, 'saveData') === true
  );
};

/**
 * Preloads pages one after another once the document has loaded, the delay
 * has passed and the browser is idle. A failed preload stops the run, so a
 * build pruned by a deploy is not fetched chunk by chunk.
 *
 * @param pages - The pages to warm, most likely first.
 * @param delayMs - How long to wait after the load event.
 * @returns A call that cancels whatever has not started yet.
 */
export const prefetchWhenIdle = (
  pages: readonly LazyPage[],
  delayMs: number = PREFETCH_DELAY_MS
): (() => void) => {
  if (savesData()) return () => undefined;
  let cancelled = false;
  let cancelStep: () => void = () => undefined;
  const run = async (): Promise<void> => {
    for (const page of pages) {
      if (cancelled) return;
      try {
        await page.preload();
      } catch {
        return;
      }
    }
  };
  const cancelLoad = whenLoaded(() => {
    const timer = globalThis.setTimeout(() => {
      cancelStep = whenIdle(() => {
        if (!cancelled) void run();
      });
    }, delayMs);
    cancelStep = () => {
      globalThis.clearTimeout(timer);
    };
  });
  return () => {
    cancelled = true;
    cancelLoad();
    cancelStep();
  };
};

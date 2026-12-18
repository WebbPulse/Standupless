/**
 * The route element for a page loaded on demand. Until the page's chunk has
 * loaded, a route outside the workspace shows the cold start screen, so the
 * guard's splash runs straight on into the page, and a route inside the shell
 * shows a spinner in the page's own pane, so the sidebar and top bar stay put.
 */

import type React from 'react';
import { Suspense, useEffect } from 'react';
import { Outlet } from 'react-router-dom';
import { prefetchOnIdle, type LazyPage } from '../../lib/lazyPage';
import BootSplash from '../layout/BootSplash';
import Spinner from '../ui/spinner';

/** What a lazy route shows while its page loads. */
export type LazyRouteFallback = 'splash' | 'spinner';

/** What assistive technology announces while a page loads. */
export const PAGE_LOADING_LABEL = 'Loading page';

/** Props for LazyRoute. */
export interface LazyRouteProps {
  /** The page to render. */
  page: LazyPage;
  /** The cold start screen outside the shell, a spinner inside it. */
  fallback?: LazyRouteFallback;
}

/**
 * Renders a page loaded on demand, showing a loading state until it arrives.
 *
 * @param props - The page and the loading state to show meanwhile.
 * @returns The page, suspended until its chunk loads.
 */
const LazyRoute: React.FC<LazyRouteProps> = ({
  page,
  fallback = 'spinner',
}) => (
  <Suspense
    fallback={
      fallback === 'splash' ? (
        <BootSplash label={PAGE_LOADING_LABEL} />
      ) : (
        <Spinner label={PAGE_LOADING_LABEL} />
      )
    }
  >
    <page.Page />
  </Suspense>
);

/** Props for IdlePrefetch. */
export interface IdlePrefetchProps {
  /** The pages to fetch ahead of a navigation, most likely first. */
  pages: readonly LazyPage[];
}

/**
 * A layout route that renders its child routes and, once it mounts, fetches
 * the pages someone is likely to open next while the browser is idle. It
 * stays mounted while its children change, so the pages are fetched once.
 *
 * @param props - The pages to fetch.
 * @returns The matched child route.
 */
export const IdlePrefetch: React.FC<IdlePrefetchProps> = ({ pages }) => {
  useEffect(() => prefetchOnIdle(pages), [pages]);
  return <Outlet />;
};

export default LazyRoute;

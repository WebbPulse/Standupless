/**
 * The error boundary every route renders inside. Without one, a page that
 * throws while rendering, or a lazy chunk that fails to load, unmounts the
 * whole React root and leaves an empty screen that never recovers.
 *
 * A chunk that fails to load is almost always a tab holding a build that a
 * deploy has since pruned, so the boundary reloads once to pick up the current
 * one, and shows the cold start screen while it does. Any other error, and a
 * chunk that still fails after that reload, shows an error state with a way to
 * try again. Moving to another address clears the error, so the sidebar and
 * the back button still lead somewhere that works.
 */

import { isChunkLoadError } from '@webbpulse/app-shell';
import { RouteErrorBoundary as SharedRouteErrorBoundary } from '@webbpulse/app-shell/react-router';
import type React from 'react';
import type { ReactNode } from 'react';
import { useLocation } from 'react-router-dom';
import BootSplash from '../layout/BootSplash';
import Button from '../ui/button';

/** What a fallback is handed: the error and how to recover from it. */
export interface RouteErrorFallbackProps {
  error: unknown;
  /** Renders the page again, or reloads when the failure was a chunk. */
  retry: () => void;
}

/** Props for RouteErrorBoundary: the page and an optional fallback. */
export interface RouteErrorBoundaryProps {
  children: ReactNode;
  /** Draws the error state. Defaults to {@link RouteErrorState}. */
  fallback?: React.ComponentType<RouteErrorFallbackProps>;
  /** Started for a chunk error. Defaults to joining or starting a reload. */
  reloadForChunk?: () => boolean;
}

/** The message and actions shown in place of a page that failed. */
export const RouteErrorState: React.FC<RouteErrorFallbackProps> = ({
  error,
  retry,
}) => (
  <div
    role="alert"
    className="mx-auto flex max-w-md flex-col items-start gap-3 px-4 py-16"
  >
    <h1 className="text-lg font-semibold text-text">
      This page could not be shown
    </h1>
    <p className="text-sm text-text-muted">
      {isChunkLoadError(error)
        ? 'Standupless was updated while this tab was open. Reload to get the latest version.'
        : 'Something went wrong while showing this page. Try again, or reload if it keeps happening.'}
    </p>
    {!isChunkLoadError(error) && error instanceof Error && (
      <p className="break-words font-mono text-xs text-text-muted">
        {error.message}
      </p>
    )}
    <div className="flex items-center gap-2">
      <Button size="sm" variant="primary" onClick={retry}>
        {isChunkLoadError(error) ? 'Reload' : 'Try again'}
      </Button>
      {!isChunkLoadError(error) && (
        <Button
          size="sm"
          variant="secondary"
          onClick={() => {
            globalThis.location.reload();
          }}
        >
          Reload page
        </Button>
      )}
    </div>
  </div>
);

/** The cold start screen drawn while a chunk reload is on its way. */
const ReloadingScreen: React.FC = () => (
  <BootSplash label="Loading the latest version" />
);

/**
 * Styles the shared route error boundary for Standupless: the cold start
 * screen while a chunk reload is on its way, the given fallback otherwise,
 * and a reset whenever the address changes.
 *
 * @param props - The page, an optional fallback and an optional chunk reload.
 * @returns The page, the reload screen or the fallback.
 */
export const RouteErrorBoundary: React.FC<RouteErrorBoundaryProps> = ({
  children,
  fallback: Fallback = RouteErrorState,
  reloadForChunk,
}) => {
  const { pathname } = useLocation();
  return (
    <SharedRouteErrorBoundary
      resetKey={pathname}
      reloadingFallback={<ReloadingScreen />}
      {...(reloadForChunk === undefined
        ? {}
        : { recoverChunk: reloadForChunk })}
      fallback={({ error, retry }) => <Fallback error={error} retry={retry} />}
    >
      {children}
    </SharedRouteErrorBoundary>
  );
};

export default RouteErrorBoundary;

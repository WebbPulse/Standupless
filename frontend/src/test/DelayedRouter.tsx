/**
 * A router whose location reaches the page late, the way a browser router's
 * does when React holds its transition back behind other work.
 */

import type React from 'react';
import { useLayoutEffect, useState } from 'react';
import { Router, UNSAFE_createMemoryHistory } from 'react-router-dom';

/** Props for DelayedRouter: the entries it starts on and how late it runs. */
export interface DelayedRouterProps {
  initialEntries: string[];
  /** How long after a navigation the page sees the new location, in milliseconds. */
  delayMs: number;
  children: React.ReactNode;
}

/** Keeps history at once and hands each new location to the page after a delay. */
export const DelayedRouter: React.FC<DelayedRouterProps> = ({
  initialEntries,
  delayMs,
  children,
}) => {
  const [history] = useState(() =>
    UNSAFE_createMemoryHistory({ initialEntries, v5Compat: true })
  );
  const [shown, setShown] = useState(() => ({
    location: history.location,
    action: history.action,
  }));

  useLayoutEffect(() => {
    const timers = new Set<ReturnType<typeof setTimeout>>();
    const stop = history.listen(({ location, action }) => {
      const timer = setTimeout(() => {
        timers.delete(timer);
        setShown({ location, action });
      }, delayMs);
      timers.add(timer);
    });
    return () => {
      stop();
      timers.forEach((timer) => {
        clearTimeout(timer);
      });
    };
  }, [history, delayMs]);

  return (
    <Router
      location={shown.location}
      navigationType={shown.action}
      navigator={history}
    >
      {children}
    </Router>
  );
};

export default DelayedRouter;

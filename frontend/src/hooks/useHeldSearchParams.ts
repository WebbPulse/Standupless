/**
 * Search params a page can type into. The router hands a new address to the
 * page in a transition, so a text box that reads its value from the address is
 * redrawn with older text when that transition lands late, and the keys typed
 * in between are lost.
 *
 * Here the page holds the params itself and the address follows them. Each
 * write is marked with the page that made it, so the page ignores its own
 * writes as they land and takes up any other address: back, forward, or a link
 * to the same page.
 */

import { useCallback, useId, useMemo, useState } from 'react';
import {
  NavigationType,
  useLocation,
  useNavigate,
  useNavigationType,
} from 'react-router-dom';

/** Names the page that wrote an address, in that history entry's state. */
const WRITTEN_BY = 'searchParamsWrittenBy';

/** Whether an address's history state says `owner` wrote it. */
const writtenBy = (state: unknown, owner: string): boolean =>
  typeof state === 'object' &&
  state !== null &&
  WRITTEN_BY in state &&
  state[WRITTEN_BY] === owner;

/** Writes the params, given as they should be or as a change to the held ones. */
export type SetHeldSearchParams = (
  next: URLSearchParams | ((current: URLSearchParams) => URLSearchParams),
  options: { replace: boolean }
) => void;

/**
 * Holds the address's search params in the page, with the address following.
 *
 * @returns The params as last written or navigated to, and how to write them.
 */
export const useHeldSearchParams = (): [
  URLSearchParams,
  SetHeldSearchParams,
] => {
  const location = useLocation();
  const navigationType = useNavigationType();
  const navigate = useNavigate();
  const owner = useId();
  const [held, setHeld] = useState({
    key: location.key,
    search: location.search,
  });

  if (held.key !== location.key) {
    const own =
      navigationType !== NavigationType.Pop && writtenBy(location.state, owner);
    setHeld({
      key: location.key,
      search: own ? held.search : location.search,
    });
  }

  const params = useMemo(() => new URLSearchParams(held.search), [held.search]);

  const setParams = useCallback<SetHeldSearchParams>(
    (next, { replace }) => {
      const written =
        typeof next === 'function' ? next(new URLSearchParams(params)) : next;
      const search = `?${written.toString()}`;
      setHeld((current) => ({ ...current, search }));
      void navigate(search, { replace, state: { [WRITTEN_BY]: owner } });
    },
    [navigate, owner, params]
  );

  return [params, setParams];
};

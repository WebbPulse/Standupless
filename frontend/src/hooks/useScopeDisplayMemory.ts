/**
 * Keeps one team preset's display options across visits. Opening a preset
 * whose URL sets no display option of its own lays in the display the viewer
 * last left it in, and every later change to the URL is remembered for the
 * next visit, so each preset reopens the way it was left. Until the
 * remembered display has been laid in, the hook reports the URL unsettled,
 * so the page holds back whatever would read for the URL as it stands.
 */

import { useEffect, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import {
  readScopeDisplay,
  withScopeDisplay,
  writeScopeDisplay,
} from '../lib/teamIssueScope';

/**
 * Restores and remembers the display under `storageKey`. Without a key, as
 * while the page is still loading, nothing is read or written.
 *
 * @param storageKey - Where the preset's display is remembered, or undefined
 *   while the page cannot name it yet.
 * @returns False while a remembered display is still to be laid into the URL
 *   for this key, true once the URL holds the display the page opens with.
 */
export const useScopeDisplayMemory = (
  storageKey: string | undefined
): boolean => {
  const [params, setParams] = useSearchParams();
  const restoredFor = useRef<string | undefined>(undefined);
  const [settledFor, setSettledFor] = useState<string | undefined>(undefined);
  const settled =
    storageKey === undefined ||
    settledFor === storageKey ||
    withScopeDisplay(params, readScopeDisplay(storageKey)) === null;
  if (settled && storageKey !== undefined && settledFor !== storageKey) {
    setSettledFor(storageKey);
  }
  useEffect(() => {
    if (storageKey === undefined) return;
    if (restoredFor.current !== storageKey) {
      restoredFor.current = storageKey;
      const next = withScopeDisplay(params, readScopeDisplay(storageKey));
      if (next !== null) {
        setParams(next, { replace: true });
        return;
      }
    }
    writeScopeDisplay(storageKey, params);
  }, [storageKey, params, setParams]);
  return settled;
};

export default useScopeDisplayMemory;

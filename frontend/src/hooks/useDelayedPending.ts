/**
 * Holds a pending flag back for a short delay, so a read that lands quickly
 * never flashes a placeholder. Built locally until the shared unstyled
 * delayed-pending primitive ships in `@webbpulse/*` (PLAT-ts), then swapped.
 */

import { useEffect, useState } from 'react';

/** How long a read must stay pending before its placeholder shows. */
export const PENDING_DELAY_MS = 150;

/**
 * Whether a placeholder should show: true once `pending` has held for
 * `delayMs`, and false again the moment it clears.
 *
 * @param pending - Whether the read is still pending.
 * @param delayMs - How long to wait before showing the placeholder.
 * @returns True once the read has been pending for the delay.
 */
export const useDelayedPending = (
  pending: boolean,
  delayMs: number = PENDING_DELAY_MS
): boolean => {
  const [elapsed, setElapsed] = useState(false);

  useEffect(() => {
    if (!pending) return undefined;
    const timer = setTimeout(() => {
      setElapsed(true);
    }, delayMs);
    return () => {
      clearTimeout(timer);
      setElapsed(false);
    };
  }, [pending, delayMs]);

  return pending && elapsed;
};

export default useDelayedPending;

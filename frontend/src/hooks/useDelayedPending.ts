/**
 * Holds a pending flag back for a short delay, so a read that lands quickly
 * never flashes a placeholder. The delay itself is the shared `useLoadState`
 * from `@webbpulse/api-client`; this hook keeps the boolean shape the
 * Standupless placeholders read.
 */

import {
  DEFAULT_LOAD_STATE_DELAY_MS,
  useLoadState,
} from '@webbpulse/api-client/react';

/** How long a read must stay pending before its placeholder shows. */
export const PENDING_DELAY_MS = DEFAULT_LOAD_STATE_DELAY_MS;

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
): boolean =>
  useLoadState({ isPending: pending, isError: false, data: true }, { delayMs })
    .status === 'loading';

export default useDelayedPending;

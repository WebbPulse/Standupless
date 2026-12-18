/**
 * Turns a polled read into a {@link ReadState} and reports each failure of it
 * once, rather than once a render or once a retry with the same cause.
 */

import { useEffect, useMemo, useRef } from 'react';
import {
  describeReadFailure,
  readStatusOf,
  reportReadFailure,
  type ReadState,
} from '../lib/readState';

/** What a polled read hands the hook. */
export interface ReadSource {
  /** Whether the read holds data. */
  hasData: boolean;
  /** The last failure, or null. */
  error: unknown;
  /** Reads again now. */
  refetch: () => Promise<void> | void;
}

/**
 * The read's state, reporting a failure when it starts and again only when
 * its cause changes, until a success clears it.
 *
 * @param read - The read's name in the report, such as `teams-config`.
 * @param source - The polled read.
 * @returns The read's state.
 */
export const useReadState = (read: string, source: ReadSource): ReadState => {
  const { hasData, error, refetch } = source;
  const reported = useRef<string | null>(null);
  const failed = error !== null && error !== undefined;

  useEffect(() => {
    if (!failed) {
      reported.current = null;
      return;
    }
    const failure = describeReadFailure(read, error);
    const signature = `${String(failure.status)}:${failure.message}`;
    if (reported.current === signature) return;
    reported.current = signature;
    reportReadFailure(read, error);
  }, [read, error, failed]);

  const status = readStatusOf({ hasData, error });
  return useMemo(
    () => ({
      status,
      error: failed ? error : null,
      retry: () => {
        void refetch();
      },
    }),
    [status, failed, error, refetch]
  );
};

export default useReadState;

/**
 * The three states a required read is in, kept apart so a surface never
 * mistakes "still loading" or "failed" for "loaded and empty", and the one
 * place a failed required read is reported.
 *
 * The frontend has no error sink of its own yet, so a failure is written to
 * the console as one structured line, which the browser traces the e2e and
 * page-budget runs keep pick up, and announced as a `standupless:read-failure`
 * event on `globalThis` for a sink to subscribe to once one ships.
 */

/** Where a required read stands. */
export type ReadStatus = 'pending' | 'error' | 'ready';

/** A required read's state, and how to run it again. */
export interface ReadState {
  status: ReadStatus;
  /** The last failure, or null. Set beside `ready` when a poll failed over held data. */
  error: unknown;
  /** Reads again now. */
  retry: () => void;
}

/** What a polled read reports, as far as its state is concerned. */
export interface ReadSnapshot {
  hasData: boolean;
  error: unknown;
}

/** The event name a read failure is announced under. */
export const READ_FAILURE_EVENT = 'standupless:read-failure';

/** What a read failure report carries. */
export interface ReadFailure {
  /** Which read failed, such as `teams-config`. */
  read: string;
  /** The failure's message. */
  message: string;
  /** The HTTP status, when the failure carried one. */
  status: number | null;
}

/**
 * Where a read stands: ready once it holds data, even if a later poll failed;
 * an error when it failed with nothing held; pending otherwise.
 *
 * @param snapshot - Whether the read holds data, and its last failure.
 * @returns The read's status.
 */
export const readStatusOf = ({ hasData, error }: ReadSnapshot): ReadStatus => {
  if (hasData) return 'ready';
  if (error !== null && error !== undefined) return 'error';
  return 'pending';
};

/**
 * The HTTP status a failure carries, when it carries one.
 *
 * @param error - The failure.
 * @returns The status, or null.
 */
const statusOf = (error: unknown): number | null => {
  if (typeof error !== 'object' || error === null) return null;
  const status: unknown = Reflect.get(error, 'status');
  return typeof status === 'number' ? status : null;
};

/**
 * Describes a failure for the report.
 *
 * @param read - Which read failed.
 * @param error - The failure.
 * @returns The report.
 */
export const describeReadFailure = (
  read: string,
  error: unknown
): ReadFailure => ({
  read,
  message: error instanceof Error ? error.message : String(error),
  status: statusOf(error),
});

/**
 * Reports a failed required read to the console and to any subscribed sink.
 *
 * @param read - Which read failed, such as `teams-config`.
 * @param error - The failure.
 * @returns The report that was sent.
 */
export const reportReadFailure = (
  read: string,
  error: unknown
): ReadFailure => {
  const failure = describeReadFailure(read, error);
  console.error('[standupless] required read failed', failure);
  globalThis.dispatchEvent(
    new CustomEvent<ReadFailure>(READ_FAILURE_EVENT, { detail: failure })
  );
  return failure;
};

/**
 * Whether a value is a read failure report.
 *
 * @param value - The value to check.
 * @returns True when it carries a read, a message and a status.
 */
export const isReadFailure = (value: unknown): value is ReadFailure => {
  if (typeof value !== 'object' || value === null) return false;
  const status: unknown = Reflect.get(value, 'status');
  return (
    typeof Reflect.get(value, 'read') === 'string' &&
    typeof Reflect.get(value, 'message') === 'string' &&
    (status === null || typeof status === 'number')
  );
};

/**
 * Calls the listener with every read failure reported from now on, for an
 * error sink to forward them.
 *
 * @param listener - Called with each report.
 * @returns Stops the listener.
 */
export const subscribeToReadFailures = (
  listener: (failure: ReadFailure) => void
): (() => void) => {
  const handle = (event: Event): void => {
    if (event instanceof CustomEvent && isReadFailure(event.detail)) {
      listener(event.detail);
    }
  };
  globalThis.addEventListener(READ_FAILURE_EVENT, handle);
  return () => {
    globalThis.removeEventListener(READ_FAILURE_EVENT, handle);
  };
};

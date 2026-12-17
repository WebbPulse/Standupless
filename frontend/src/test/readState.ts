import type { ReadState } from '../lib/readState';

/** A read that has settled with data, for stubs of hooks that expose one. */
export const READY_READ: ReadState = {
  status: 'ready',
  error: null,
  retry: () => undefined,
};

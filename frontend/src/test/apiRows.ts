/**
 * The fields every stored API row carries, for test fixtures that name only
 * what a test reads. Responses are parsed against the API's schemas, so a
 * fixture spreads these first and still parses as the server's answer.
 */

/** The workspace and timestamps a stored row is written with. */
export const ROW_TIMES = {
  workspace_id: 'ws-1',
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
} as const;

/** {@link ROW_TIMES} plus the author, for rows that name who created them. */
export const ROW_STAMPS = {
  ...ROW_TIMES,
  created_by: 'user-1',
} as const;

/** The rollup counts of a project or cycle with no issues in it. */
export const EMPTY_COUNTS = {
  todo: 0,
  in_progress: 0,
  done: 0,
  cancelled: 0,
  total: 0,
} as const;

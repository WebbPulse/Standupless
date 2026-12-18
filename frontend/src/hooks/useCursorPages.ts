/**
 * Cursor paging on top of the shared polled query. The first page is the polled
 * read, so a filter change or a write re-reads it the way every other list in
 * this application does; the pages a person loaded after it are held beside it
 * and cleared when the key changes, because a cursor taken against the old
 * filters does not describe the new list.
 */

import { useCallback, useEffect, useRef, useState } from 'react';
import { useQueryAuth } from '@webbpulse/auth/react';
import { parseResponse, type ResponseParser } from '@webbpulse/api-client';
import { z } from 'zod';
import {
  serializeQueryKey,
  usePolledQuery,
  type QueryKey,
} from '@webbpulse/api-client/react';
import { useLiveQueryKey } from '../lib/realtime';

/** One cursor page: the rows and the cursor that follows them, or null at the end. */
export interface CursorPage<T> {
  rows: T[];
  nextCursor: string | null;
}

/** Options for {@link useCursorPages}. */
export interface CursorPagesOptions<T> {
  /**
   * Checks one row of the first page as the polled cache hands it back, since
   * the cache holds untyped values another reader of the same key may have put.
   */
  row: ResponseParser<T>;
  /**
   * The key identifying the first page. Carrying the filters in it restarts the
   * read when they change, so the caller does not have to remount.
   */
  queryKey: QueryKey;
  /** False while the ids the read needs are still unknown. */
  enabled: boolean;
  /** Milliseconds between polls of the first page. */
  intervalMs: number;
}

const PAGE_SHAPE = z.object({
  rows: z.array(z.unknown()),
  nextCursor: z.string().nullable(),
});

/**
 * Builds the parser for a whole page from the parser for one of its rows.
 *
 * @param row - Checks one row.
 * @returns A parser that checks the page shape and then every row.
 */
export const cursorPageParser =
  <T>(row: ResponseParser<T>) =>
  (value: unknown): CursorPage<T> => {
    const page = PAGE_SHAPE.parse(value);
    return {
      rows: page.rows.map((item) => parseResponse(row, item)),
      nextCursor: page.nextCursor,
    };
  };

/** What {@link useCursorPages} returns. */
export interface CursorPagesResult<T> {
  /** Every row loaded so far, the first page followed by the ones after it. */
  rows: T[];
  error: unknown;
  isLoading: boolean;
  /** Whether the first page has ever loaded, so a failed read can tell "none" from "unknown". */
  hasData: boolean;
  /** Reads the first page again. */
  refetch: () => Promise<void>;
  /** True while a later page is being fetched, or an empty first page is about to load on. */
  isPaging: boolean;
  /** Whether another page exists to load. */
  hasMore: boolean;
  /** Fetches the next page and appends it. */
  loadMore: () => void;
  /**
   * Why the last later page failed, or null. Cleared when the next attempt
   * starts or the key changes, so a list end can offer a retry instead of
   * reading again on its own.
   */
  pageError: unknown;
}

/** The most reads one Load more makes while the pages it reaches come back empty. */
export const MAX_EMPTY_FOLLOWS = 10;

/**
 * Follows the cursor past empty pages, which a filtered read can return while
 * more rows remain, until a page carries rows, the cursor runs out or `left`
 * reads are spent.
 */
const followEmpty = <T>(
  read: (cursor: string) => Promise<CursorPage<T>>,
  page: CursorPage<T>,
  left: number
): Promise<CursorPage<T>> =>
  page.rows.length > 0 || page.nextCursor === null || left <= 0
    ? Promise.resolve(page)
    : read(page.nextCursor).then((next) => followEmpty(read, next, left - 1));

/** What the hook holds for the pages loaded after the first one. */
interface LaterPages<T> {
  rows: T[];
  nextCursor: string | null;
}

/**
 * Reads the first page on a poll and appends later pages on request.
 *
 * `read` must change identity exactly when the read itself does, which the
 * callers get by wrapping it in `useCallback` over their filters. `merge`
 * decides how a page joins the rows already held, so a caller can drop the
 * overlap a cursor can repeat.
 *
 * The later pages are dropped in the same render that changes the key or lands
 * a new first page, rather than a render later, so a cursor taken against the
 * old filters is never merged into the new list, and a page that lands after
 * the key changed is thrown away.
 *
 * Load more follows the cursor past empty pages, so it either adds rows or
 * reaches the end, and an empty first page that still carries a cursor loads
 * on by itself once, so a list never sits blank above a Load more button.
 */
export const useCursorPages = <T>(
  read: (
    cursor: string | undefined,
    signal?: AbortSignal
  ) => Promise<CursorPage<T>>,
  merge: (held: T[], incoming: T[]) => T[],
  options: CursorPagesOptions<T>
): CursorPagesResult<T> => {
  const auth = useQueryAuth();
  const [later, setLater] = useState<LaterPages<T> | null>(null);
  const [isPaging, setIsPaging] = useState(false);
  const [failure, setFailure] = useState<{
    key: string;
    error: unknown;
  } | null>(null);

  const { data, error, isLoading, refetch } = usePolledQuery(
    ({ signal }) => read(undefined, signal),
    {
      parse: cursorPageParser(options.row),
      intervalMs: options.intervalMs,
      enabled: options.enabled,
      queryKey: options.queryKey,
      auth,
    }
  );
  useLiveQueryKey(options.queryKey, options.enabled);

  const serialisedKey = serializeQueryKey(options.queryKey);
  const anchorRef = useRef<{ key: string; first: CursorPage<T> | null }>({
    key: serialisedKey,
    first: data,
  });
  const anchor = anchorRef.current;
  const isReset = anchor.key !== serialisedKey || anchor.first !== data;

  if (isReset) {
    anchorRef.current = { key: serialisedKey, first: data };
  }

  const held = isReset ? null : later;
  if (isReset && later !== null) setLater(null);

  const first: CursorPage<T> = data ?? { rows: [], nextCursor: null };
  const rows = held === null ? first.rows : merge(first.rows, held.rows);
  const cursor = held === null ? first.nextCursor : held.nextCursor;

  const keyRef = useRef(serialisedKey);
  useEffect(() => {
    keyRef.current = serialisedKey;
  }, [serialisedKey]);

  const loadMore = useCallback(() => {
    if (cursor === null || isPaging) return;
    const startedOn = keyRef.current;
    setIsPaging(true);
    setFailure(null);
    read(cursor)
      .then((page) => followEmpty(read, page, MAX_EMPTY_FOLLOWS - 1))
      .then((page) => {
        if (keyRef.current !== startedOn) return;
        setLater((held) => ({
          rows: held === null ? page.rows : merge(held.rows, page.rows),
          nextCursor: page.nextCursor,
        }));
      })
      .catch((error: unknown) => {
        if (keyRef.current !== startedOn) return;
        setFailure({ key: startedOn, error });
      })
      .finally(() => {
        setIsPaging(false);
      });
  }, [read, merge, cursor, isPaging]);

  const followed = useRef<CursorPage<T> | null>(null);
  const emptyFirst =
    data !== null &&
    data.rows.length === 0 &&
    data.nextCursor !== null &&
    held === null;
  useEffect(() => {
    if (!emptyFirst || isPaging || followed.current === data) return;
    followed.current = data;
    loadMore();
  }, [emptyFirst, isPaging, data, loadMore]);

  return {
    rows,
    error,
    isLoading,
    hasData: data !== null,
    refetch,
    isPaging: isPaging || (emptyFirst && followed.current !== data),
    hasMore: cursor !== null,
    loadMore,
    pageError:
      failure !== null && failure.key === serialisedKey ? failure.error : null,
  };
};

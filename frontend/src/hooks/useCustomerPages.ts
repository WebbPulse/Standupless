/**
 * The workspace's customers read a page at a time, and found by name through
 * the server, so a list or a picker never holds every customer to show one.
 */

import { useCallback, useEffect, useMemo, useState } from 'react';
import { useQueryAuth } from '@webbpulse/auth/react';
import {
  subscribeToRefetch,
  usePagedList,
  usePolledQuery,
  type QueryKey,
} from '@webbpulse/api-client/react';
import { CUSTOMER_PAGE_LIMIT, listCustomerPage } from '../api/customers';
import { customersKey } from '../lib/queryKeys';
import { READ_ON_MOUNT } from '../lib/polling';
import type { CustomerRead } from '../types/Api';

/** How many customers one page of the list reads. */
export const CUSTOMER_PAGE_SIZE = 50;

/** How many customers a picker's search answers. */
export const CUSTOMER_SEARCH_LIMIT = 20;

/** How long a typed search waits for the next key before it reads. */
export const CUSTOMER_SEARCH_DELAY_MS = 200;

/** No customers, held once so its identity is stable. */
const NO_CUSTOMERS: CustomerRead[] = [];

/**
 * The key of the paged customer list, its own so no polled read shares it.
 *
 * @param workspaceId - The workspace listed.
 * @returns The list's key.
 */
export const customerPagesKey = (workspaceId: string): QueryKey => [
  'customers',
  workspaceId,
  'pages',
];

/**
 * Text that settles once typing pauses for {@link CUSTOMER_SEARCH_DELAY_MS}.
 *
 * @param text - The text as typed.
 * @returns The last text that held still, blank until then.
 */
const useSettled = (text: string): string => {
  const [settled, setSettled] = useState('');
  useEffect(() => {
    const timer = setTimeout(() => {
      setSettled(text);
    }, CUSTOMER_SEARCH_DELAY_MS);
    return () => {
      clearTimeout(timer);
    };
  }, [text]);
  return settled;
};

/** What {@link useCustomerSearch} hands back. */
export interface CustomerSearch {
  /** The matches of the latest settled search, empty while the text is blank. */
  customers: CustomerRead[];
  /** Whether the search for the text now typed is still to land. */
  isSearching: boolean;
  error: unknown;
  /** Reads the current search again. */
  refetch: () => void;
}

/**
 * The customers whose name or domain contains the typed text, read through the
 * server once typing pauses.
 *
 * @param workspaceId - The workspace to search; an empty id searches nothing.
 * @param query - The typed text; blank searches nothing.
 * @param options - Whether to search at all and how many matches to answer.
 * @returns The matches, whether a search is pending, and a way to read again.
 */
export const useCustomerSearch = (
  workspaceId: string,
  query: string,
  {
    enabled = true,
    limit = CUSTOMER_SEARCH_LIMIT,
  }: { enabled?: boolean; limit?: number } = {}
): CustomerSearch => {
  const auth = useQueryAuth();
  const needle = enabled && workspaceId !== '' ? query.trim() : '';
  const settled = useSettled(needle);
  const active = needle !== '' && settled !== '';
  const searchKey = useMemo(
    () => ['customer-search', workspaceId, settled, limit] as const,
    [workspaceId, settled, limit]
  );
  const search = usePolledQuery(
    ({ signal }) =>
      listCustomerPage(
        workspaceId,
        { q: settled, limit: Math.min(limit, CUSTOMER_PAGE_LIMIT) },
        signal
      ),
    { ...READ_ON_MOUNT, enabled: active, queryKey: searchKey, auth }
  );
  const { refetch: reread } = search;
  const refetch = useCallback(() => {
    void reread();
  }, [reread]);
  return {
    refetch,
    customers: active ? (search.data?.customers ?? NO_CUSTOMERS) : NO_CUSTOMERS,
    isSearching: needle !== '' && (settled !== needle || search.isLoading),
    error: active ? search.error : null,
  };
};

/** What {@link useCustomerPages} hands back. */
export interface CustomerPages {
  /** The customers loaded so far, or the search's matches while one is typed. */
  customers: CustomerRead[];
  error: unknown;
  isLoading: boolean;
  /** Whether another page can be read; never while a search is typed. */
  hasMore: boolean;
  isFetchingNext: boolean;
  /** Reads the next page. */
  fetchNext: () => void;
  /** The key writes invalidate, which reloads the list from page one. */
  queryKey: QueryKey;
}

/**
 * The workspace's customers a page at a time in the order they were added, or
 * the server's matches for `query` while one is typed. An invalidation of
 * {@link customersKey} reloads the list from page one.
 *
 * @param workspaceId - The workspace to list; an empty id reads nothing.
 * @param enabled - Whether to read at all.
 * @param query - The search text, blank to page the whole list.
 * @returns The rows and the controls to read more.
 */
export const useCustomerPages = (
  workspaceId: string,
  enabled: boolean,
  query = ''
): CustomerPages => {
  const auth = useQueryAuth();
  const live = enabled && workspaceId !== '';
  const queryKey = useMemo(() => customersKey(workspaceId), [workspaceId]);
  const pages = usePagedList<CustomerRead>({
    queryKey: customerPagesKey(workspaceId),
    enabled: live,
    auth,
    getKey: (row) => row.customer_id,
    fetchPage: async (cursor, { signal }) => {
      const page = await listCustomerPage(
        workspaceId,
        {
          limit: CUSTOMER_PAGE_SIZE,
          ...(cursor === undefined ? {} : { cursor }),
        },
        signal
      );
      return { items: page.customers, nextCursor: page.next_cursor };
    },
  });
  const search = useCustomerSearch(workspaceId, query, {
    enabled: live,
    limit: CUSTOMER_PAGE_LIMIT,
  });
  const { refetch: reloadPages } = pages;
  const { refetch: reloadSearch } = search;
  useEffect(() => {
    if (!live) return undefined;
    return subscribeToRefetch(queryKey, () => {
      reloadPages();
      reloadSearch();
    });
  }, [live, queryKey, reloadPages, reloadSearch]);
  const loaded = useMemo(
    () => (pages.items === null ? NO_CUSTOMERS : [...pages.items]),
    [pages.items]
  );
  const searching = query.trim() !== '';
  return {
    customers: searching ? search.customers : loaded,
    error: searching ? search.error : pages.error,
    isLoading: searching ? search.isSearching : pages.isLoading,
    hasMore: !searching && pages.hasMore,
    isFetchingNext: !searching && pages.isFetchingNext,
    fetchNext: pages.fetchNext,
    queryKey,
  };
};

export default useCustomerPages;

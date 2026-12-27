/**
 * Every customer of the workspace, read a page at a time, for a surface that
 * names customers by id, such as a list grouped or filtered by customer. The
 * customers page, the palette and the request picker page and search through
 * `useCustomerPages` instead.
 */

import { useCallback } from 'react';
import { useQueryAuth } from '@webbpulse/auth/react';
import { usePolledQuery, type QueryKey } from '@webbpulse/api-client/react';
import { listCustomers } from '../api/customers';
import { customersKey } from '../lib/queryKeys';
import type { CustomerRead } from '../types/Api';
import { CustomerReadArraySchema } from '../api/derivedSchemas';

/** How often the customers re-read. */
const POLL_MS = 60000;

/** What {@link useCustomers} hands back. */
export interface WorkspaceCustomers {
  customers: CustomerRead[];
  error: unknown;
  isLoading: boolean;
  /** The key the read runs under, for a write to invalidate. */
  queryKey: QueryKey;
}

/** Reads the workspace's customers. */
export const useCustomers = (
  workspaceId: string,
  enabled = true
): WorkspaceCustomers => {
  const auth = useQueryAuth();
  const queryKey = customersKey(workspaceId);

  const read = useCallback(
    ({ signal }: { signal?: AbortSignal }) =>
      listCustomers(workspaceId, signal),
    [workspaceId]
  );

  const { data, error, isLoading } = usePolledQuery(read, {
    parse: CustomerReadArraySchema,
    intervalMs: POLL_MS,
    enabled: enabled && workspaceId !== '',
    queryKey,
    auth,
  });

  return { customers: data ?? [], error, isLoading, queryKey };
};

export default useCustomers;

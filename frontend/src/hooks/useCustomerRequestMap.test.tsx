/**
 * The customer request map's reads. Covers that the map walks the
 * workspace's requests a bounded page at a time, every request carrying a
 * limit and each later one the cursor the last page handed back, and that it
 * places an issue under every customer that asked for it across pages.
 */

import { renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { CustomerRequestRead } from '../types/Api';
import { useCustomerRequestMap } from './useCustomerRequestMap';

/** The query one read sent. */
interface SentQuery {
  limit?: number;
  cursor?: string;
}

const get =
  vi.fn<
    (
      path: string,
      options?: { query?: SentQuery }
    ) => Promise<{ data: unknown }>
  >();

vi.mock('../api/client', () => ({
  default: {
    get: (path: string, options?: { query?: SentQuery }) => get(path, options),
  },
}));

vi.mock('@webbpulse/auth/react', async () => {
  const actual = await vi.importActual<typeof import('@webbpulse/auth/react')>(
    '@webbpulse/auth/react'
  );
  return {
    ...actual,
    useQueryAuth: () => ({ waitForToken: () => Promise.resolve(null) }),
  };
});

/**
 * Builds one issue request in the shape the backend serialises.
 *
 * @param id - The request id.
 * @param customerId - The customer that asked.
 * @param issueId - The issue it names.
 * @returns The request row.
 */
const request = (
  id: string,
  customerId: string,
  issueId: string
): CustomerRequestRead => ({
  request_id: id,
  workspace_id: 'ws-1',
  customer_id: customerId,
  customer_name: customerId,
  target_kind: 'issue',
  target_id: issueId,
  target_key: 'ENG-1',
  target_title: 'Export',
  body: '',
  important: false,
  author_id: 'user-1',
  source: null,
  created_at: `2026-12-0${id.slice(-1)}T00:00:00Z`,
  updated_at: null,
  can_edit: true,
  can_delete: true,
});

describe('useCustomerRequestMap', () => {
  beforeEach(() => {
    get.mockReset();
    get.mockImplementation((_path, options) =>
      Promise.resolve({
        data:
          options?.query?.cursor === undefined
            ? {
                requests: [request('req-1', 'cus-acme', 'iss-1')],
                next_cursor: 'page-2',
              }
            : {
                requests: [request('req-2', 'cus-beta', 'iss-1')],
                next_cursor: null,
              },
      })
    );
  });

  it('reads the requests a bounded page at a time and never unpaged', async () => {
    const { result } = renderHook(() => useCustomerRequestMap('ws-1', true));

    await waitFor(() => {
      expect(result.current.byIssue.get('iss-1')).toEqual([
        'cus-beta',
        'cus-acme',
      ]);
    });

    expect(get).toHaveBeenCalledTimes(2);
    expect(get.mock.calls.map(([path]) => path)).toEqual([
      '/workspaces/ws-1/customers/requests',
      '/workspaces/ws-1/customers/requests',
    ]);
    expect(get.mock.calls.map(([, options]) => options?.query)).toEqual([
      { limit: 100 },
      { limit: 100, cursor: 'page-2' },
    ]);
  });

  it('reads nothing while it is off', () => {
    renderHook(() => useCustomerRequestMap('ws-1', false));

    expect(get).not.toHaveBeenCalled();
  });
});

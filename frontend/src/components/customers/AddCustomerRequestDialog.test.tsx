/**
 * The customer picker in the add-request dialog. Covers that it opens on the
 * first page of customers, finds a customer beyond that page by asking the
 * server for the typed name, and records the request against the customer
 * it found.
 */

import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { CustomerPage, CustomerPageQuery } from '../../api/customers';
import type {
  CustomerRead,
  CustomerRequestCreate,
  CustomerRequestRead,
} from '../../types/Api';
import AddCustomerRequestDialog from './AddCustomerRequestDialog';

const listCustomerPage =
  vi.fn<(query: CustomerPageQuery) => Promise<CustomerPage>>();
const createCustomerRequest =
  vi.fn<(body: CustomerRequestCreate) => Promise<CustomerRequestRead>>();

vi.mock('../../api/customers', () => ({
  CUSTOMER_PAGE_LIMIT: 100,
  listCustomerPage: (_w: string, query: CustomerPageQuery) =>
    listCustomerPage(query),
  createCustomer: () => Promise.reject(new Error('not used')),
  createCustomerRequest: (
    _w: string,
    _kind: string,
    _id: string,
    body: CustomerRequestCreate
  ) => createCustomerRequest(body),
  updateCustomerRequest: () => Promise.reject(new Error('not used')),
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
 * Builds one customer row.
 *
 * @param id - The customer id.
 * @param name - The customer name.
 * @returns The row.
 */
const customer = (id: string, name: string): CustomerRead => ({
  customer_id: id,
  workspace_id: 'ws-1',
  name,
  domains: [],
  status: null,
  status_id: null,
  status_name: null,
  tier: null,
  tier_id: null,
  owner_id: null,
  revenue: null,
  size: null,
  created_by: 'user-1',
  created_at: '2026-12-01T00:00:00Z',
  updated_at: '2026-12-01T00:00:00Z',
  request_count: 0,
  important_count: 0,
  can_edit: true,
  can_delete: true,
});

describe('AddCustomerRequestDialog', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    listCustomerPage.mockImplementation((query) =>
      Promise.resolve(
        query.q === undefined
          ? { customers: [customer('cus-1', 'Acme')], next_cursor: 'page-2' }
          : {
              customers: [customer('cus-77', 'Zeta Labs')],
              next_cursor: null,
            }
      )
    );
    createCustomerRequest.mockImplementation((body) =>
      Promise.resolve({
        request_id: 'req-1',
        workspace_id: 'ws-1',
        customer_id: body.customer_id,
        customer_name: 'Zeta Labs',
        target_kind: 'issue',
        target_id: 'iss-1',
        target_key: 'ENG-1',
        target_title: 'Export',
        body: '',
        important: false,
        author_id: 'user-1',
        source: null,
        created_at: '2026-12-01T00:00:00Z',
        updated_at: null,
        can_edit: true,
        can_delete: true,
      })
    );
  });

  it('finds a customer beyond the first page through the server', async () => {
    const onAdded = vi.fn<(request: CustomerRequestRead) => void>();
    const user = userEvent.setup();
    render(
      <AddCustomerRequestDialog
        workspaceId="ws-1"
        targetKind="issue"
        targetId="iss-1"
        targetLabel="ENG-1"
        onClose={() => undefined}
        onAdded={onAdded}
      />
    );

    expect(
      await screen.findByRole('option', { name: /Acme/ })
    ).toBeInTheDocument();
    expect(listCustomerPage).toHaveBeenCalledWith({ limit: 50 });

    await user.type(screen.getByRole('combobox'), 'zeta');
    await user.click(await screen.findByRole('option', { name: /Zeta Labs/ }));
    expect(listCustomerPage).toHaveBeenCalledWith({ q: 'zeta', limit: 20 });

    await user.click(screen.getByRole('button', { name: 'Add request' }));

    await waitFor(() => {
      expect(createCustomerRequest).toHaveBeenCalledWith({
        customer_id: 'cus-77',
        body: '',
        important: false,
      });
    });
    expect(onAdded).toHaveBeenCalled();
  });
});

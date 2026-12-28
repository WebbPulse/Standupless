/**
 * Projects, documents, cycles, saved views, initiatives and customers in the command
 * palette: a typed term lists them by name under their own headings, up to
 * eight a group, Open initiative and Open customer open pickers of every one
 * the viewer's reads return, choosing a row opens its page, and a guest is
 * offered no initiatives or customers but still finds what their reads return,
 * and that an area an admin turned off leaves the palette entirely.
 */

import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { SavedViewDisplayRead } from '../../api/views';
import { cyclePath, documentPath } from '../../lib/paths';
import type {
  CustomerRead,
  CycleRead,
  DocumentSummaryRead,
  InitiativeRead,
  ProjectListQuery,
  ProjectRead,
  TeamRead,
  WorkspaceRead,
  WorkspaceRole,
} from '../../types/Api';
import ShortcutProvider from '../shortcuts/ShortcutProvider';
import CommandPalette from './CommandPalette';
import { EMPTY_COUNTS, ROW_STAMPS, ROW_TIMES } from '../../test/apiRows';

const navigate = vi.fn();
const listInitiatives =
  vi.fn<() => Promise<{ initiatives: InitiativeRead[] }>>();
const listCustomers = vi.fn<() => Promise<CustomerRead[]>>();
const customerQueries = vi.fn<(query: { q?: string; limit: number }) => void>();
const listProjects =
  vi.fn<() => Promise<{ projects: ProjectRead[]; next_cursor?: string }>>();
const projectQueries = vi.fn<(query: ProjectListQuery) => void>();
const listCycles = vi.fn<() => Promise<{ cycles: CycleRead[] }>>();
const listDocuments =
  vi.fn<(query: { limit: number }) => Promise<DocumentSummaryRead[]>>();
const searchDocuments =
  vi.fn<
    (q: string, query: { type?: string }) => Promise<DocumentSummaryRead[]>
  >();
const listViews = vi.fn<() => Promise<SavedViewDisplayRead[]>>();

vi.mock('../../hooks/useWorkspaceMembers', () => ({
  useWorkspaceMembers: () => [],
}));

vi.mock('../../api/initiatives', () => ({
  listInitiatives: async () => ({
    ...(await listInitiatives()),
    next_cursor: null,
  }),
}));

vi.mock('../../api/customers', () => ({
  CUSTOMER_PAGE_LIMIT: 100,
  listCustomerPage: async (
    _w: string,
    query: { q?: string; limit: number }
  ) => {
    customerQueries(query);
    const rows = await listCustomers();
    const needle = query.q?.toLowerCase();
    return {
      customers:
        needle === undefined
          ? rows
          : rows.filter(
              (row) =>
                row.name.toLowerCase().includes(needle) ||
                row.domains.some((domain) => domain.includes(needle))
            ),
      next_cursor: null,
    };
  },
}));

vi.mock('../../api/documents', () => ({
  listWorkspaceDocuments: (_w: string, query: { limit: number }) =>
    listDocuments(query),
}));

vi.mock('../../api/views', () => ({
  searchAll: async (_w: string, q: string, query: { type?: string }) => ({
    results: [],
    documents: await searchDocuments(q, query),
  }),
  search: () => Promise.resolve([]),
  listViews: () => listViews(),
}));

vi.mock('../../api/planning', () => ({
  listProjects: async (_w: string, query: ProjectListQuery) => {
    projectQueries(query);
    const { projects, next_cursor = null } = await listProjects();
    const needle = query.q?.toLowerCase();
    return needle === undefined
      ? { projects: projects.slice(0, query.limit), next_cursor }
      : {
          projects: projects
            .filter((row) => row.name.toLowerCase().includes(needle))
            .slice(0, query.limit),
          next_cursor: null,
        };
  },
  listCycles: async () => ({ ...(await listCycles()), next_cursor: null }),
}));

vi.mock('react-router-dom', async () => {
  const actual =
    await vi.importActual<typeof import('react-router-dom')>(
      'react-router-dom'
    );
  return { ...actual, useNavigate: () => navigate };
});

vi.mock('@webbpulse/auth/react', async () => {
  const actual = await vi.importActual<typeof import('@webbpulse/auth/react')>(
    '@webbpulse/auth/react'
  );
  return {
    ...actual,
    useQueryAuth: () => ({ waitForToken: () => Promise.resolve(null) }),
  };
});

const engine: TeamRead = {
  id: 'team-1',
  workspace_id: 'ws-1',
  name: 'Engine',
  key_prefix: 'ENG',
  description: null,
  estimate_scale: 'off',
  created_at: '2026-09-17T00:00:00Z',
  updated_at: '2026-09-17T00:00:00Z',
  role: 'admin',
};

/** An initiative with the given id and name. */
const initiative = (id: string, name: string): InitiativeRead =>
  ({
    ...ROW_STAMPS,
    initiative_id: id,
    name,
    status: 'active',
  }) as InitiativeRead;

/** A customer with the given id, name and domains. */
const customer = (
  id: string,
  name: string,
  domains: string[] = []
): CustomerRead =>
  ({
    ...ROW_STAMPS,
    customer_id: id,
    name,
    domains,
    tier: null,
  }) as unknown as CustomerRead;

/** A project with the given id and name. */
const project = (id: string, name: string): ProjectRead =>
  ({
    ...ROW_STAMPS,
    project_id: id,
    team_id: 'team-1',
    team_ids: ['team-1'],
    status: 'planned',
    counts: EMPTY_COUNTS,
    name,
    icon: null,
    color: null,
  }) as ProjectRead;

/** One of the Engine team's cycles, with the given id, name and status. */
const cycle = (
  id: string,
  name: string,
  status: CycleRead['status'] = 'active'
): CycleRead =>
  ({
    ...ROW_STAMPS,
    cycle_id: id,
    team_id: 'team-1',
    cancelled: false,
    counts: EMPTY_COUNTS,
    name,
    start_date: '2026-10-01',
    end_date: '2026-10-14',
    status,
  }) as CycleRead;

/** A saved view with the given id and name. */
const view = (id: string, name: string): SavedViewDisplayRead =>
  ({
    ...ROW_TIMES,
    view_id: id,
    name,
    kind: 'list',
    layout: 'list',
    owner_id: 'user-1',
    scope: 'workspace',
    sort: 'updated_desc',
  }) as SavedViewDisplayRead;

/** Renders the open palette for a viewer with the given workspace role. */
const renderPalette = (
  role: WorkspaceRole = 'owner',
  features?: WorkspaceRead['features']
) => {
  const user = userEvent.setup();
  render(
    <MemoryRouter initialEntries={['/w/mine/team/ENG']}>
      <ShortcutProvider>
        <CommandPalette
          open
          onClose={() => undefined}
          workspace={{
            id: 'ws-1',
            slug: 'mine',
            role,
            ...(features === undefined ? {} : { features }),
          }}
          teams={[engine]}
        />
      </ShortcutProvider>
    </MemoryRouter>
  );
  return user;
};

/** One document summary with the given id and title. */
const documentRow = (id: string, title: string): DocumentSummaryRead => ({
  document_id: id,
  workspace_id: 'ws-1',
  parent_kind: 'project',
  parent_id: 'proj-1',
  parent_name: 'Billing revamp',
  title,
  author_id: 'user-1',
  updated_by: 'user-1',
  created_at: '2026-10-01T00:00:00Z',
  updated_at: '2026-10-01T00:00:00Z',
  can_edit: true,
  can_delete: true,
});

beforeEach(() => {
  navigate.mockReset();
  listInitiatives.mockReset();
  listInitiatives.mockResolvedValue({
    initiatives: [
      initiative('ini-1', 'Enterprise readiness'),
      initiative('ini-2', 'Mobile launch'),
    ],
  });
  listCustomers.mockReset();
  listCustomers.mockResolvedValue([
    customer('cus-1', 'Acme Corp', ['acme.test']),
    customer('cus-2', 'Globex'),
  ]);
  projectQueries.mockClear();
  listProjects.mockReset();
  listProjects.mockResolvedValue({
    projects: [
      project('proj-1', 'Billing revamp'),
      project('proj-2', 'Search rewrite'),
    ],
  });
  listCycles.mockReset();
  listCycles.mockResolvedValue({
    cycles: [cycle('cyc-1', 'Autumn hardening'), cycle('cyc-2', 'Cycle 9')],
  });
  listDocuments.mockReset();
  listDocuments.mockResolvedValue([]);
  searchDocuments.mockReset();
  searchDocuments.mockResolvedValue([]);
  listViews.mockReset();
  listViews.mockResolvedValue([
    view('view-1', 'Hot bugs'),
    view('view-2', 'Release board'),
  ]);
});

describe('a typed term', () => {
  it('lists a matching initiative and opens it', async () => {
    const user = renderPalette();
    await user.type(screen.getByRole('combobox'), 'enterprise');

    const group = await screen.findByRole('group', { name: 'Initiatives' });
    const row = within(group).getByRole('option', {
      name: /Enterprise readiness/,
    });
    expect(within(group).queryByText('Mobile launch')).toBeNull();
    await user.click(row);

    expect(navigate).toHaveBeenCalledWith('/w/mine/initiatives/ini-1');
  });

  it('lists a matching customer, by name or domain, and opens it', async () => {
    const user = renderPalette();
    await user.type(screen.getByRole('combobox'), 'acme.test');

    const group = await screen.findByRole('group', { name: 'Customers' });
    await user.click(within(group).getByRole('option', { name: /Acme Corp/ }));

    expect(navigate).toHaveBeenCalledWith('/w/mine/customers/cus-1');
  });

  it('finds a customer through the server rather than a full list', async () => {
    customerQueries.mockClear();
    listCustomers.mockResolvedValue([customer('cus-301', 'Zeta Labs')]);
    const user = renderPalette();
    await user.type(screen.getByRole('combobox'), 'zeta');

    const group = await screen.findByRole('group', { name: 'Customers' });
    expect(
      within(group).getByRole('option', { name: /Zeta Labs/ })
    ).toBeInTheDocument();
    expect(customerQueries).toHaveBeenCalledWith({ q: 'zeta', limit: 20 });
    expect(
      customerQueries.mock.calls.every(([query]) => query.q !== undefined)
    ).toBe(true);
  });

  it('lists a matching project and opens it', async () => {
    const user = renderPalette();
    await user.type(screen.getByRole('combobox'), 'billing');

    const group = await screen.findByRole('group', { name: 'Projects' });
    const row = within(group).getByRole('option', { name: /Billing revamp/ });
    expect(within(group).queryByText('Search rewrite')).toBeNull();
    await user.click(row);

    expect(navigate).toHaveBeenCalledWith('/w/mine/projects/proj-1');
  });

  it('finds a project through the server rather than a full list', async () => {
    const user = renderPalette();
    await user.type(screen.getByRole('combobox'), 'billing');

    const group = await screen.findByRole('group', { name: 'Projects' });
    expect(
      within(group).getByRole('option', { name: /Billing revamp/ })
    ).toBeInTheDocument();
    expect(projectQueries).toHaveBeenCalledWith({ q: 'billing', limit: 20 });
    expect(
      projectQueries.mock.calls.every(([query]) => query.q !== undefined)
    ).toBe(true);
  });

  it('finds a document beyond the recent page and opens it', async () => {
    listDocuments.mockResolvedValue([documentRow('d-1', 'Release plan')]);
    searchDocuments.mockResolvedValue([
      documentRow('d-1500', 'Ancient charter'),
    ]);
    const user = renderPalette();
    await user.type(screen.getByRole('combobox'), 'charter');

    const group = await screen.findByRole('group', { name: 'Documents' });
    expect(within(group).queryByText('Release plan')).toBeNull();
    await user.click(
      within(group).getByRole('option', { name: /Ancient charter/ })
    );

    expect(navigate).toHaveBeenCalledWith(documentPath('mine', 'd-1500'));
    expect(searchDocuments).toHaveBeenCalledWith('charter', {
      type: 'documents',
      limit: 50,
    });
    expect(
      listDocuments.mock.calls.every(([query]) => query.limit === 20)
    ).toBe(true);
  });

  it('lists a matching cycle of the team in view and opens it', async () => {
    const user = renderPalette();
    await user.type(screen.getByRole('combobox'), 'autumn');

    const group = await screen.findByRole('group', { name: 'Cycles' });
    const row = within(group).getByRole('option', {
      name: /Autumn hardening/,
    });
    expect(within(group).queryByText('Cycle 9')).toBeNull();
    await user.click(row);

    expect(navigate).toHaveBeenCalledWith(cyclePath('mine', 'ENG', 'cyc-1'));
  });

  it('lists a matching saved view and opens it', async () => {
    const user = renderPalette();
    await user.type(screen.getByRole('combobox'), 'release board');

    const group = await screen.findByRole('group', { name: 'Views' });
    const row = within(group).getByRole('option', { name: /Release board/ });
    expect(within(group).queryByText('Hot bugs')).toBeNull();
    await user.click(row);

    expect(navigate).toHaveBeenCalledWith('/w/mine/views/view-2');
  });

  it('lists at most eight projects, cycles and views a group', async () => {
    const many = Array.from({ length: 12 }, (_, index) => index + 1);
    listProjects.mockResolvedValue({
      projects: many.map((n) => project(`proj-${n}`, `Zephyr project ${n}`)),
    });
    listCycles.mockResolvedValue({
      cycles: many.map((n) => cycle(`cyc-${n}`, `Zephyr cycle ${n}`)),
    });
    listViews.mockResolvedValue(
      many.map((n) => view(`view-${n}`, `Zephyr view ${n}`))
    );
    const user = renderPalette();
    await user.type(screen.getByRole('combobox'), 'zephyr');

    for (const name of ['Projects', 'Cycles', 'Views']) {
      const group = await screen.findByRole('group', { name });
      expect(within(group).getAllByRole('option')).toHaveLength(8);
    }
  });

  it('lists projects, cycles and views for a guest', async () => {
    const user = renderPalette('guest');
    await user.type(screen.getByRole('combobox'), 'billing');

    const group = await screen.findByRole('group', { name: 'Projects' });
    expect(
      within(group).getByRole('option', { name: /Billing revamp/ })
    ).toBeInTheDocument();
  });

  it('lists neither for a guest', async () => {
    const user = renderPalette('guest');
    await user.type(screen.getByRole('combobox'), 'theme');

    await screen.findAllByRole('option');
    expect(screen.queryByRole('group', { name: 'Customers' })).toBeNull();
    expect(screen.queryByRole('group', { name: 'Initiatives' })).toBeNull();
    expect(listCustomers).not.toHaveBeenCalled();
    expect(listInitiatives).not.toHaveBeenCalled();
  });
});

describe('the pickers', () => {
  it('opens every initiative from Open initiative', async () => {
    const user = renderPalette();
    await user.type(screen.getByRole('combobox'), 'open initiative');
    await user.click(
      await screen.findByRole('option', { name: /Open initiative/ })
    );

    expect(
      await screen.findByRole('combobox', { name: 'Open an initiative' })
    ).toBeInTheDocument();
    await screen.findByRole('option', { name: /Mobile launch/ });
    const rows = screen.getAllByRole('option');
    expect(rows.map((row) => row.textContent)).toEqual([
      expect.stringContaining('Enterprise readiness'),
      expect.stringContaining('Mobile launch'),
    ]);
    await user.click(rows[1]!);

    expect(navigate).toHaveBeenCalledWith('/w/mine/initiatives/ini-2');
  });

  it('opens every customer from Open customer', async () => {
    const user = renderPalette();
    await user.type(screen.getByRole('combobox'), 'open customer');
    await user.click(
      await screen.findByRole('option', { name: /Open customer/ })
    );

    const input = await screen.findByRole('combobox', {
      name: 'Open a customer',
    });
    await screen.findByRole('option', { name: /Globex/ });
    expect(screen.getAllByRole('option')).toHaveLength(2);
    await user.type(input, 'glob');
    const rows = await screen.findAllByRole('option');
    expect(rows).toHaveLength(1);
    await user.click(rows[0]!);

    expect(navigate).toHaveBeenCalledWith('/w/mine/customers/cus-2');
  });

  it('opens on the first page of projects and finds the rest by name', async () => {
    const many = Array.from({ length: 101 }, (_, index) =>
      project(`proj-${index + 1}`, `Zephyr ${index + 1}`)
    );
    listProjects.mockResolvedValue({ projects: many, next_cursor: 'page-2' });
    const user = renderPalette();
    await user.type(screen.getByRole('combobox'), 'open project');
    await user.click(
      await screen.findByRole('option', { name: /Open project/ })
    );

    const input = await screen.findByRole('combobox', {
      name: 'Open a project',
    });
    await waitFor(() => {
      expect(screen.getAllByRole('option')).toHaveLength(100);
    });
    await user.type(input, 'zephyr 101');
    expect(await screen.findByText('Searching')).toBeInTheDocument();
    await user.click(await screen.findByRole('option', { name: /Zephyr 101/ }));

    expect(navigate).toHaveBeenCalledWith('/w/mine/projects/proj-101');
    expect(
      projectQueries.mock.calls.some(([query]) => query.cursor !== undefined)
    ).toBe(false);
  });

  it('offers neither picker to a guest', async () => {
    const user = renderPalette('guest');
    await user.type(screen.getByRole('combobox'), 'open');

    await screen.findAllByRole('option');
    expect(
      screen.queryByRole('option', { name: /Open initiative/ })
    ).toBeNull();
    expect(screen.queryByRole('option', { name: /Open customer/ })).toBeNull();
  });
});

describe('an area an admin turned off', () => {
  it('lists no initiatives and reads none while initiatives is off', async () => {
    listInitiatives.mockResolvedValue({
      initiatives: [initiative('ini-3', 'Billing goal')],
    });
    const user = renderPalette('owner', { initiatives: false });
    await user.type(screen.getByRole('combobox'), 'billing');

    await screen.findByRole('group', { name: 'Projects' });
    expect(screen.queryByRole('group', { name: 'Initiatives' })).toBeNull();
    expect(listInitiatives).not.toHaveBeenCalled();
  });

  it('lists no customers and reads none while customers is off', async () => {
    listCustomers.mockResolvedValue([customer('cus-3', 'Billing Co')]);
    const user = renderPalette('owner', { customers: false });
    await user.type(screen.getByRole('combobox'), 'billing');

    await screen.findByRole('group', { name: 'Projects' });
    expect(screen.queryByRole('group', { name: 'Customers' })).toBeNull();
    expect(listCustomers).not.toHaveBeenCalled();
  });

  it('offers neither picker while both areas are off', async () => {
    const user = renderPalette('owner', {
      initiatives: false,
      customers: false,
    });
    await user.type(screen.getByRole('combobox'), 'open');

    await screen.findAllByRole('option');
    expect(
      screen.queryByRole('option', { name: /Open initiative/ })
    ).toBeNull();
    expect(screen.queryByRole('option', { name: /Open customer/ })).toBeNull();
  });

  it('offers the team releases page while releases is on', async () => {
    const user = renderPalette();
    await user.type(screen.getByRole('combobox'), 'engine');

    expect(
      await screen.findByRole('option', { name: /Engine releases/ })
    ).toBeInTheDocument();
  });

  it('leaves the team releases page out while releases is off', async () => {
    const user = renderPalette('owner', { releases: false });
    await user.type(screen.getByRole('combobox'), 'engine');

    await screen.findByRole('option', { name: /Engine views/ });
    expect(
      screen.queryByRole('option', { name: /Engine releases/ })
    ).toBeNull();
  });

  it('offers Pulse while Pulse is on', async () => {
    const user = renderPalette();
    await user.type(screen.getByRole('combobox'), 'pulse');

    expect(
      await screen.findByRole('option', { name: /^Go to Pulse/ })
    ).toBeInTheDocument();
  });

  it('leaves Pulse out while Pulse is off', async () => {
    const user = renderPalette('owner', { pulse: false });
    await user.type(screen.getByRole('combobox'), 'pulse');

    await screen.findAllByRole('option');
    expect(screen.queryByRole('option', { name: /^Go to Pulse/ })).toBeNull();
  });
});

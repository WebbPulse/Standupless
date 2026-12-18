/**
 * An issue view's secondary reads, the customers, their statuses and tiers,
 * the release index and the views menu, wait until the first issues page has
 * answered, so that page is the only read competing for the connections
 * until its rows paint.
 */

import { act, render, screen, waitFor } from '@testing-library/react';
import { clearPolledQueryCache } from '@webbpulse/api-client/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { OrderedIssueRead } from '../../api/issues';
import type { SavedViewDisplayRead } from '../../api/views';
import ShortcutProvider from '../../components/shortcuts/ShortcutProvider';
import { PeekProvider } from '../../components/workspace/PeekPane';
import type { WorkspaceContextType } from '../../contexts/WorkspaceContextDefinition';
import {
  CreateIssueContext,
  type CreateIssueState,
} from '../../hooks/useCreateIssue';
import type {
  CustomerFieldRead,
  CustomerRead,
  IssueListRead,
  ReleaseIndexRead,
  StatusRead,
  TeamRead,
  WorkspaceRead,
} from '../../types/Api';
import IssueDetail from './IssueDetail';
import { resetSecondaryReads } from '../../lib/secondaryReads';
import { teamConfigsFrom } from '../../test/teamConfigs';

const listIssues =
  vi.fn<(query: Record<string, unknown>) => Promise<IssueListRead>>();
const listTeams = vi.fn<() => Promise<TeamRead[]>>();
const listStatuses = vi.fn<(teamId: string) => Promise<StatusRead[]>>();
const listViews = vi.fn<() => Promise<SavedViewDisplayRead[]>>();
const listCustomers = vi.fn<() => Promise<CustomerRead[]>>();
const listCustomerFields = vi.fn<() => Promise<CustomerFieldRead[]>>();
const listReleaseIndex = vi.fn<() => Promise<ReleaseIndexRead>>();

vi.mock('../../components/issues/IssueView', () => ({
  default: ({ issueRef }: { issueRef: string }) => (
    <p>Issue page for {issueRef}</p>
  ),
}));

vi.mock('../../hooks/useAuth', () => ({
  useAuth: () => ({
    isAuthenticated: true,
    user: { id: 'user-1', email: 'me@example.com' },
    isLoading: false,
    isBusy: false,
    login: vi.fn(),
    logout: vi.fn(),
    checkAuthStatus: vi.fn(),
  }),
}));

vi.mock('../../api/issues', async () => {
  const actual =
    await vi.importActual<typeof import('../../api/issues')>(
      '../../api/issues'
    );
  return {
    ...actual,
    listIssues: (_w: string, query: Record<string, unknown>) =>
      listIssues(query),
  };
});

vi.mock('../../api/teams', () => ({
  listTeamConfigs: () =>
    listTeams().then((all) =>
      teamConfigsFrom(
        all.map((team) => team.id),
        { statuses: (teamId) => listStatuses(teamId) }
      )
    ),
  listTeams: () => listTeams(),
  listStatuses: (_w: string, teamId: string) => listStatuses(teamId),
  listLabels: () => Promise.resolve([]),
  listTeamMembers: () => Promise.resolve([]),
  createLabel: vi.fn(),
}));

vi.mock('../../api/planning', () => ({
  listProjects: () => Promise.resolve({ projects: [], next_cursor: null }),
  listCycles: () => Promise.resolve({ cycles: [], next_cursor: null }),
}));

vi.mock('../../api/views', async () => {
  const actual =
    await vi.importActual<typeof import('../../api/views')>('../../api/views');
  return {
    ...actual,
    listViews: () => listViews(),
  };
});

vi.mock('../../api/customers', async () => {
  const actual = await vi.importActual<typeof import('../../api/customers')>(
    '../../api/customers'
  );
  return {
    ...actual,
    listCustomers: () => listCustomers(),
    listCustomerFields: () => listCustomerFields(),
  };
});

vi.mock('../../api/releases', async () => {
  const actual =
    await vi.importActual<typeof import('../../api/releases')>(
      '../../api/releases'
    );
  return {
    ...actual,
    listReleaseIndex: () => listReleaseIndex(),
  };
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

const useWorkspaceMock = vi.fn<() => WorkspaceContextType>();

vi.mock('../../hooks/useWorkspace', () => ({
  useWorkspace: () => useWorkspaceMock(),
}));

/** A team with the given name and prefix. */
const teamOf = (id: string, name: string, prefix: string): TeamRead => ({
  id,
  workspace_id: 'ws-1',
  name,
  key_prefix: prefix,
  description: null,
  estimate_scale: 'off',
  created_at: '2026-09-17T00:00:00Z',
  updated_at: '2026-09-17T00:00:00Z',
  role: 'member',
});

const teams = [
  teamOf('team-1', 'Engine', 'ENG'),
  teamOf('team-2', 'Web', 'WEB'),
];

/** The same statuses in each team, told apart by id. */
const statusesFor = (teamId: string): StatusRead[] => [
  { id: `${teamId}-todo`, name: 'Todo', category: 'unstarted', position: 0 },
  { id: `${teamId}-done`, name: 'Done', category: 'completed', position: 1 },
];

/** An issue with the given fields. */
const issue = (fields: Partial<OrderedIssueRead>): OrderedIssueRead => ({
  id: 'iss-1',
  workspace_id: 'ws-1',
  team_id: 'team-1',
  key: 'ENG-1',
  number: 1,
  title: 'Cache the token',
  body: null,
  status_id: 'team-1-todo',
  priority: 'low',
  assignee_id: null,
  label_ids: [],
  estimate: null,
  start_date: null,
  due_date: null,
  parent_id: null,
  cycle_id: null,
  project_id: null,
  progress: { total: 0, completed: 0 },
  created_by: 'user-1',
  created_at: '2026-09-17T00:00:00Z',
  updated_at: '2026-09-17T00:00:00Z',
  sort_order: 'a0',
  ...fields,
});

const issues = [
  issue({}),
  issue({
    id: 'iss-2',
    team_id: 'team-2',
    key: 'WEB-4',
    number: 4,
    title: 'Ship the pricing page',
    status_id: 'team-2-done',
    priority: 'urgent',
    sort_order: 'a1',
  }),
  issue({
    id: 'iss-3',
    key: 'ENG-3',
    number: 3,
    title: 'Retire the old cache',
    priority: 'high',
    sort_order: 'a2',
  }),
];

/** A resolved workspace context, since the shell renders only once it is. */
const resolved = (): WorkspaceContextType => {
  const workspace: WorkspaceRead = {
    id: 'ws-1',
    name: 'Mine',
    slug: 'mine',
    plan: 'free',
    created_at: '2026-09-17T00:00:00Z',
    role: 'member',
  };
  return {
    workspace,
    isLoading: false,
    notFound: false,
    error: null,
    refresh: vi.fn(() => Promise.resolve()),
  };
};

const creator: CreateIssueState = {
  open: vi.fn(),
  close: vi.fn(),
  isOpen: false,
  canCreate: true,
  request: null,
};

/** Mounts the issue route at the given address inside the shell's providers. */
const renderAt = (path: string) =>
  render(
    <MemoryRouter initialEntries={[path]}>
      <ShortcutProvider>
        <PeekProvider>
          <CreateIssueContext.Provider value={creator}>
            <Routes>
              <Route path="/w/:slug/issues/:key" element={<IssueDetail />} />
            </Routes>
          </CreateIssueContext.Provider>
        </PeekProvider>
      </ShortcutProvider>
    </MemoryRouter>
  );

/** A read the test settles by hand. */
interface Pending<T> {
  promise: Promise<T>;
  resolve: (value: T) => void;
}

/**
 * A promise with its resolver held outside.
 *
 * @returns The promise and the function that settles it.
 */
const pending = <T,>(): Pending<T> => {
  let resolve: (value: T) => void = () => undefined;
  const promise = new Promise<T>((settle) => {
    resolve = settle;
  });
  return { promise, resolve };
};

/** The secondary reads an issue view makes, by name. */
const secondaryReads = (): Record<string, number> => ({
  customers: listCustomers.mock.calls.length,
  customerFields: listCustomerFields.mock.calls.length,
  releases: listReleaseIndex.mock.calls.length,
});

beforeEach(() => {
  clearPolledQueryCache();
  resetSecondaryReads();
  listIssues.mockReset();
  listTeams.mockReset();
  listStatuses.mockReset();
  listViews.mockReset();
  listCustomers.mockReset();
  listCustomerFields.mockReset();
  listReleaseIndex.mockReset();
  useWorkspaceMock.mockReset();
  useWorkspaceMock.mockReturnValue(resolved());
  listTeams.mockResolvedValue(teams);
  listStatuses.mockImplementation((teamId) =>
    Promise.resolve(statusesFor(teamId))
  );
  listIssues.mockResolvedValue({ issues, next_cursor: null });
  listViews.mockResolvedValue([]);
  listCustomers.mockResolvedValue([]);
  listCustomerFields.mockResolvedValue([]);
  listReleaseIndex.mockResolvedValue({ releases: [] });
});

afterEach(() => {
  clearPolledQueryCache();
  resetSecondaryReads();
});

describe('the secondary reads of an issue view', () => {
  it('start only after the first issues page has answered', async () => {
    const page = pending<IssueListRead>();
    listIssues.mockReturnValue(page.promise);
    renderAt('/w/mine/issues/ENG-3,WEB-4,ENG-1');

    await waitFor(() => {
      expect(listIssues).toHaveBeenCalledTimes(1);
    });
    expect(secondaryReads()).toEqual({
      customers: 0,
      customerFields: 0,
      releases: 0,
    });

    await act(async () => {
      page.resolve({ issues, next_cursor: null });
      await page.promise;
    });

    expect(await screen.findByText('Retire the old cache')).toBeInTheDocument();
    await waitFor(() => {
      expect(listCustomers).toHaveBeenCalled();
    });
    expect(listCustomerFields).toHaveBeenCalled();
    expect(listReleaseIndex).toHaveBeenCalled();
  });

  it('paint the rows while the customers are still being read', async () => {
    listCustomers.mockReturnValue(new Promise<CustomerRead[]>(() => undefined));
    listCustomerFields.mockReturnValue(
      new Promise<CustomerFieldRead[]>(() => undefined)
    );
    renderAt('/w/mine/issues/ENG-3,WEB-4,ENG-1');

    expect(await screen.findByText('Retire the old cache')).toBeInTheDocument();
    expect(screen.getByText('Ship the pricing page')).toBeInTheDocument();
  });
});

/**
 * The team page. Covers resolving the key prefix, the grouped list it opens
 * on, filters and display carried in the URL, the keyboard walk and bulk
 * edit, peeking, creating from the page, saving what is on screen as a
 * view, and the team default display an admin keeps for everyone. The
 * settings sections have their own route and tests.
 */

import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { OrderedIssueRead } from '../../api/issues';
import type { TeamDisplayDefaultsRead } from '../../api/teams';
import ShortcutProvider from '../../components/shortcuts/ShortcutProvider';
import { PeekPane, PeekProvider } from '../../components/workspace/PeekPane';
import type { WorkspaceContextType } from '../../contexts/WorkspaceContextDefinition';
import {
  CreateIssueContext,
  type CreateIssueState,
} from '../../hooks/useCreateIssue';
import type {
  IssueListRead,
  LabelRead,
  StatusRead,
  TeamMemberRead,
  TeamRead,
  WorkspaceRead,
  WorkspaceRole,
} from '../../types/Api';
import BoundKeys from '../../test/BoundKeys';
import { keysBound } from '../../test/shortcuts';
import Team from './Team';
import TeamArchive from './TeamArchive';
import { teamConfigsFrom } from '../../test/teamConfigs';
import {
  FILTER_ROW_HEIGHT,
  TOOLBAR_ROW_HEIGHT,
} from '../../components/ui/skeleton';

const listTeams = vi.fn<() => Promise<TeamRead[]>>();
const listStatuses = vi.fn<() => Promise<StatusRead[]>>();
const listLabels = vi.fn<() => Promise<LabelRead[]>>();
const listTeamMembers = vi.fn<() => Promise<TeamMemberRead[]>>();
const listIssues =
  vi.fn<(query: Record<string, unknown>) => Promise<IssueListRead>>();
const updateIssue =
  vi.fn<(id: string, body: unknown) => Promise<OrderedIssueRead>>();
const bulkUpdateIssues =
  vi.fn<
    (body: {
      issue_ids: string[];
      patch: unknown;
    }) => Promise<{ issues: OrderedIssueRead[] }>
  >();
const createView = vi.fn<(body: Record<string, unknown>) => Promise<unknown>>();
const getDisplayDefaults = vi.fn<() => Promise<TeamDisplayDefaultsRead>>();
const updateDisplayDefaults =
  vi.fn<(body: Record<string, unknown>) => Promise<TeamDisplayDefaultsRead>>();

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
    updateIssue: (_w: string, id: string, body: unknown) =>
      updateIssue(id, body),
    bulkUpdateIssues: (
      _w: string,
      body: { issue_ids: string[]; patch: unknown }
    ) => bulkUpdateIssues(body),
  };
});

/** What the workspace team config read waits on before it answers. */
let configGate: Promise<void> = Promise.resolve();

vi.mock('../../api/teams', () => ({
  listTeamConfigs: () =>
    configGate.then(() =>
      teamConfigsFrom(['team-1'], {
        statuses: () => listStatuses(),
        labels: () => listLabels(),
        members: () => listTeamMembers(),
      })
    ),
  listTeams: () => listTeams(),
  listStatuses: () => listStatuses(),
  listLabels: () => listLabels(),
  listTeamMembers: () => listTeamMembers(),
  createLabel: vi.fn(),
  getDisplayDefaults: () => getDisplayDefaults(),
  updateDisplayDefaults: (
    _w: string,
    _t: string,
    body: Record<string, unknown>
  ) => updateDisplayDefaults(body),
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
    listViews: () => Promise.resolve([]),
    createView: (_w: string, body: Record<string, unknown>) => createView(body),
  };
});

vi.mock('../../components/issues/IssuePeek', () => ({
  default: ({ issueId }: { issueId: string }) => (
    <aside aria-label={`Peek ${issueId}`} />
  ),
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

const useWorkspaceMock = vi.fn<() => WorkspaceContextType>();

vi.mock('../../hooks/useWorkspace', () => ({
  useWorkspace: () => useWorkspaceMock(),
}));

const team: TeamRead = {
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

const statuses: StatusRead[] = [
  { id: 'st-todo', name: 'Todo', category: 'unstarted', position: 0 },
  { id: 'st-doing', name: 'Doing', category: 'started', position: 1 },
  { id: 'st-done', name: 'Done', category: 'completed', position: 2 },
];

/** An issue in the team with the given fields. */
const issue = (fields: Partial<OrderedIssueRead>): OrderedIssueRead => ({
  id: 'iss-1',
  workspace_id: 'ws-1',
  team_id: 'team-1',
  key: 'ENG-1',
  number: 1,
  title: 'Cache the token',
  body: null,
  status_id: 'st-todo',
  priority: 'high',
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
  ...fields,
});

const issues = [
  issue({ id: 'iss-1', key: 'ENG-1', number: 1, title: 'Cache the token' }),
  issue({
    id: 'iss-2',
    key: 'ENG-2',
    number: 2,
    title: 'Rotate keys',
    status_id: 'st-doing',
  }),
  issue({
    id: 'iss-3',
    key: 'ENG-3',
    number: 3,
    title: 'Write docs',
    priority: 'low',
  }),
];

const resolved = (role: WorkspaceRole): WorkspaceContextType => {
  const workspace: WorkspaceRead = {
    id: 'ws-1',
    name: 'Mine',
    slug: 'mine',
    plan: 'free',
    created_at: '2026-09-17T00:00:00Z',
    role,
  };
  return {
    workspace,
    isLoading: false,
    notFound: false,
    error: null,
    refresh: vi.fn(() => Promise.resolve()),
  };
};

const openCreate = vi.fn();

/** A team that never set a default display. */
const noDefaults: TeamDisplayDefaultsRead = {
  team_id: 'team-1',
  list_display: null,
  board_display: null,
  updated_by: null,
  updated_at: null,
};

/** A create dialog state that records what the page asked for. */
const creator: CreateIssueState = {
  open: openCreate,
  close: vi.fn(),
  isOpen: false,
  canCreate: true,
  request: null,
};

/** Mounts the team route inside the shell's providers. */
const renderPage = (path = '/w/mine/team/ENG', extra?: ReactNode) =>
  render(
    <MemoryRouter initialEntries={[path]}>
      <ShortcutProvider>
        <BoundKeys />
        <PeekProvider>
          <CreateIssueContext.Provider value={creator}>
            <Routes>
              <Route path="/w/:slug/team/:keyPrefix" element={<Team />} />
              <Route
                path="/w/:slug/team/:keyPrefix/archive"
                element={<TeamArchive />}
              />
              <Route path="/w/:slug/views/:viewId" element={<p>View page</p>} />
              <Route
                path="/w/:slug/issues/:issueKey"
                element={<p>Issue page</p>}
              />
            </Routes>
            <PeekPane />
            {extra}
          </CreateIssueContext.Provider>
        </PeekProvider>
      </ShortcutProvider>
    </MemoryRouter>
  );

/**
 * Waits for the page to show the team's name. The sidebar reads the same
 * cached team list, so the name is looked for outside the sidebar.
 */
const findTeamName = (name: string): Promise<HTMLElement> =>
  waitFor(() => {
    const onPage = screen
      .getAllByText(name)
      .find(
        (element) => element.closest('[data-testid="sidebar-frame"]') === null
      );
    expect(onPage).toBeDefined();
    return onPage as HTMLElement;
  });

/** Presses a key on the document, as the shortcut layer hears it. */
const press = (key: string, init: KeyboardEventInit = {}) => {
  act(() => {
    document.body.dispatchEvent(
      new KeyboardEvent('keydown', { key, bubbles: true, ...init })
    );
  });
};

/**
 * Waits until the list can take keys. The rows sit under their status groups
 * only once the team's statuses are read as well as its issues, and the row
 * keys are bound in an effect that runs after the rows commit, so a key
 * pressed as soon as a row's text shows can reach a registry without them and
 * be dropped.
 */
const listReady = async (): Promise<void> => {
  const todo = await screen.findByRole('region', { name: 'Todo' });
  expect(within(todo).getByText('Cache the token')).toBeInTheDocument();
  await keysBound('j');
};

/** The row element of an issue. */
const row = (id: string): HTMLElement => {
  const found = document.querySelector<HTMLElement>(`[data-row-id="${id}"]`);
  if (found === null) throw new Error(`no row for ${id}`);
  return found;
};

beforeEach(() => {
  for (const spy of [
    listTeams,
    listStatuses,
    listLabels,
    listTeamMembers,
    listIssues,
    updateIssue,
    bulkUpdateIssues,
    createView,
    openCreate,
    getDisplayDefaults,
    updateDisplayDefaults,
  ]) {
    spy.mockReset();
  }
  configGate = Promise.resolve();
  getDisplayDefaults.mockResolvedValue(noDefaults);
  updateDisplayDefaults.mockResolvedValue(noDefaults);
  useWorkspaceMock.mockReset();
  useWorkspaceMock.mockReturnValue(resolved('owner'));
  listTeams.mockResolvedValue([team]);
  listStatuses.mockResolvedValue(statuses);
  listLabels.mockResolvedValue([]);
  listTeamMembers.mockResolvedValue([]);
  listIssues.mockResolvedValue({ issues, next_cursor: null });
  updateIssue.mockImplementation((id, body) =>
    Promise.resolve({
      ...issues.find((item) => item.id === id),
      ...(body as object),
    } as OrderedIssueRead)
  );
  bulkUpdateIssues.mockImplementation(({ issue_ids, patch }) =>
    Promise.resolve({
      issues: issues
        .filter((item) => issue_ids.includes(item.id))
        .map((item) => ({ ...item, ...(patch as object) })),
    })
  );
});

describe('resolving the team', () => {
  it('shows the team the key prefix names', async () => {
    renderPage();

    expect(await findTeamName('Engine')).toBeInTheDocument();
  });

  it('says so when no team in the workspace uses that key', async () => {
    renderPage('/w/mine/team/NOPE');

    expect(await screen.findByText('Team not found')).toBeInTheDocument();
  });

  it('surfaces a failed read', async () => {
    listTeams.mockRejectedValue(new Error('boom'));
    renderPage();

    expect(
      await screen.findByText('Could not load this team.')
    ).toBeInTheDocument();
  });
});

describe('the toolbar', () => {
  it('holds its final height while the team display is still loading', async () => {
    let release: (value: TeamDisplayDefaultsRead) => void = () => undefined;
    getDisplayDefaults.mockReturnValue(
      new Promise((resolve) => {
        release = resolve;
      })
    );
    renderPage();

    const placeholder = await screen.findByRole('status', {
      name: 'Loading toolbar',
    });
    expect(placeholder.closest('header')).not.toBeNull();
    expect(placeholder).toHaveAttribute('data-toolbar-row');
    expect(placeholder).toHaveClass(...TOOLBAR_ROW_HEIGHT.split(' '));
    expect(listIssues).not.toHaveBeenCalled();

    release(noDefaults);

    const filter = await screen.findByRole('button', { name: /Filter/ });
    const toolbarRow = filter.closest('[data-toolbar-row]');
    expect(toolbarRow).not.toBeNull();
    expect(toolbarRow?.closest('header')).not.toBeNull();
    expect(toolbarRow).toHaveClass(...TOOLBAR_ROW_HEIGHT.split(' '));
    expect(
      screen.queryByRole('status', { name: 'Loading toolbar' })
    ).not.toBeInTheDocument();
  });

  it('holds a row for the filters in the URL before it can draw them', async () => {
    let release: (value: TeamDisplayDefaultsRead) => void = () => undefined;
    getDisplayDefaults.mockReturnValue(
      new Promise((resolve) => {
        release = resolve;
      })
    );
    renderPage('/w/mine/team/ENG?f=priority:high');

    await screen.findByRole('status', { name: 'Loading team' });
    const held = document.querySelector('header [data-filter-row]');
    expect(held).toHaveClass(...FILTER_ROW_HEIGHT.split(' '));

    release(noDefaults);

    await screen.findByRole('button', { name: /^Filter/ });
    const drawn = document.querySelector('header [data-filter-row]');
    expect(drawn).not.toBe(held);
    expect(drawn).toHaveClass(...FILTER_ROW_HEIGHT.split(' '));
  });

  it('holds no filter row when the URL has no filters', async () => {
    getDisplayDefaults.mockReturnValue(new Promise(() => undefined));
    renderPage();

    await screen.findByRole('status', { name: 'Loading team' });
    expect(document.querySelector('[data-filter-row]')).toBeNull();
  });

  it('keeps its controls on one line, so a late one cannot wrap it', async () => {
    renderPage();

    const filter = await screen.findByRole('button', { name: /Filter/ });
    expect(filter.closest('[data-toolbar-row]')).toHaveClass('sm:flex-nowrap');
  });
});

describe('the list', () => {
  it('reads this team only and groups rows by status with counts', async () => {
    renderPage();

    const todo = await screen.findByRole('region', { name: 'Todo' });
    expect(within(todo).getByText('Cache the token')).toBeInTheDocument();
    expect(within(todo).getByText('Write docs')).toBeInTheDocument();
    expect(
      within(todo).getByRole('button', { name: /Todo\s*2/ })
    ).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Doing' })).toBeInTheDocument();
    expect(listIssues).toHaveBeenCalledWith(
      expect.objectContaining({ team_id: 'team-1', sort: 'priority_desc' })
    );
  });

  it('collapses a group from its header', async () => {
    const user = userEvent.setup();
    renderPage();

    const todo = await screen.findByRole('region', { name: 'Todo' });
    await user.click(within(todo).getByRole('button', { name: /^Todo/ }));

    expect(within(todo).queryByText('Cache the token')).not.toBeInTheDocument();
  });

  it('runs the filters and grouping the URL carries', async () => {
    renderPage('/w/mine/team/ENG?f=priority.not:low&group=priority');

    expect(
      await screen.findByRole('region', { name: 'High' })
    ).toBeInTheDocument();
    await waitFor(() => {
      expect(listIssues).toHaveBeenCalledWith(
        expect.objectContaining({ team_id: 'team-1', priority_not: ['low'] })
      );
    });
    expect(
      screen.getByRole('button', { name: /Priority is not, switch/ })
    ).toBeInTheDocument();
  });

  it('offers the first issue when the team has none', async () => {
    listIssues.mockResolvedValue({ issues: [], next_cursor: null });
    renderPage();

    expect(
      await screen.findByText(
        'No issues in this team yet. Create the first one to get started.'
      )
    ).toBeInTheDocument();
    const empty = screen
      .getByText(
        'No issues in this team yet. Create the first one to get started.'
      )
      .closest('div');
    if (empty === null) throw new Error('no empty state');
    expect(within(empty).getByText('C')).toBeInTheDocument();
    fireEvent.click(
      within(empty).getByRole('button', { name: 'Create issue' })
    );
    expect(openCreate).toHaveBeenCalledWith(
      expect.objectContaining({ teamId: 'team-1' })
    );
  });
});

describe('the first page', () => {
  /** A labelled, assigned issue whose names only the team config holds. */
  const owned = issue({
    id: 'iss-9',
    key: 'ENG-9',
    number: 9,
    title: 'Trim the boot path',
    assignee_id: 'user-2',
    label_ids: ['lab-1'],
  });

  beforeEach(() => {
    listLabels.mockResolvedValue([
      { id: 'lab-1', name: 'Perf', color: '#ff0000' },
    ]);
    listTeamMembers.mockResolvedValue([
      {
        user_id: 'user-2',
        email: 'ada@example.com',
        display_name: 'Ada',
        role: 'member',
        added_at: '2026-09-17T00:00:00Z',
      },
    ]);
    listIssues.mockImplementation((query) => {
      if (query['cursor'] !== undefined) return new Promise(() => undefined);
      return Promise.resolve({
        issues: query['status_id'] === 'st-todo' ? [owned] : [],
        next_cursor: query['status_id'] === 'st-todo' ? 'page-2' : null,
      });
    });
  });

  it('draws its rows before later pages or the team config answer', async () => {
    let release: () => void = () => undefined;
    configGate = new Promise<void>((resolve) => {
      release = resolve;
    });
    renderPage();

    const todo = await screen.findByRole('region', { name: 'Todo' });
    expect(within(todo).getByText('Trim the boot path')).toBeInTheDocument();
    expect(screen.queryByLabelText('Loading issues')).not.toBeInTheDocument();
    expect(
      within(todo).getByRole('button', { name: 'Assignee: Loading assignee' })
    ).toBeDisabled();
    expect(within(todo).queryByText('Perf')).not.toBeInTheDocument();
    const drawn = row('iss-9');

    await act(async () => {
      release();
      await configGate;
    });

    expect(await within(todo).findByText('Perf')).toBeInTheDocument();
    expect(
      within(todo).getByRole('button', { name: 'Assignee: Ada' })
    ).toBeEnabled();
    expect(row('iss-9')).toBe(drawn);
  });

  it('keeps its rows under an error when the team config fails', async () => {
    const consoleError = vi
      .spyOn(console, 'error')
      .mockImplementation(() => undefined);
    configGate = Promise.reject(new Error('boom'));
    configGate.catch(() => undefined);
    renderPage();

    expect(await screen.findByRole('alert')).toHaveTextContent(
      "Couldn't load the statuses, labels and members of these teams."
    );
    expect(await screen.findByText('Trim the boot path')).toBeInTheDocument();
    consoleError.mockRestore();
  });

  it('waits for the team config when rows are also grouped by assignee', async () => {
    configGate = new Promise<void>(() => undefined);
    renderPage('/w/mine/team/ENG?sub=assignee');

    await waitFor(() => {
      expect(listIssues).toHaveBeenCalled();
    });
    await act(async () => {
      await Promise.resolve();
    });
    expect(screen.getByLabelText('Loading issues')).toBeInTheDocument();
    expect(screen.queryByText('Trim the boot path')).not.toBeInTheDocument();
  });
});

describe('the keyboard', () => {
  it('walks rows, selects them and edits them together', async () => {
    renderPage();
    await listReady();

    press('j');
    expect(row('iss-1')).toHaveClass('before:bg-accent');
    press('x');
    press('j');
    press('x');

    expect(
      screen.getByRole('toolbar', { name: 'Selected issues' })
    ).toHaveTextContent('2 selected');

    press('p');
    const dialog = await screen.findByRole('dialog');
    fireEvent.click(within(dialog).getByRole('option', { name: /Urgent/ }));

    await waitFor(() => {
      expect(bulkUpdateIssues).toHaveBeenCalledWith({
        issue_ids: expect.arrayContaining(['iss-1', 'iss-3']) as string[],
        patch: { priority: 'urgent' },
      });
    });
  });

  it('changes the focused row alone with a single patch', async () => {
    renderPage();
    await listReady();

    press('j');
    press('s');
    const dialog = await screen.findByRole('dialog');
    fireEvent.click(within(dialog).getByRole('option', { name: /Done/ }));

    await waitFor(() => {
      expect(updateIssue).toHaveBeenCalledWith('iss-1', {
        status_id: 'st-done',
      });
    });
  });

  it('peeks the focused row with Space and opens it with Enter', async () => {
    renderPage();
    await listReady();

    press('j');
    press(' ');
    expect(
      await screen.findAllByRole('complementary', { name: 'Peek iss-1' })
    ).not.toHaveLength(0);

    press('Enter');
    expect(await screen.findByText('Issue page')).toBeInTheDocument();
  });

  it('clears the selection with Escape', async () => {
    renderPage();
    await listReady();

    press('j');
    press('x');
    expect(
      screen.getByRole('toolbar', { name: 'Selected issues' })
    ).toBeInTheDocument();

    press('Escape');
    expect(
      screen.queryByRole('toolbar', { name: 'Selected issues' })
    ).not.toBeInTheDocument();
  });
});

describe('archiving', () => {
  it('archives the selection with one bulk patch and hides it', async () => {
    renderPage();
    await listReady();

    press('j');
    press('x');
    press('j');
    press('x');
    press('#', { shiftKey: true });

    await waitFor(() => {
      expect(bulkUpdateIssues).toHaveBeenCalledWith({
        issue_ids: expect.arrayContaining(['iss-1', 'iss-3']) as string[],
        patch: { archived: true },
      });
    });
    await waitFor(() => {
      expect(screen.queryByText('Cache the token')).not.toBeInTheDocument();
    });
  });

  it('lists only archived issues on the team archive', async () => {
    listIssues.mockResolvedValue({
      issues: [
        issue({
          id: 'iss-9',
          key: 'ENG-9',
          number: 9,
          title: 'Old spike',
          archived_at: '2026-09-20T00:00:00Z',
        }),
      ],
      next_cursor: null,
    });
    renderPage('/w/mine/team/ENG/archive');

    expect(await screen.findByText('Old spike')).toBeInTheDocument();
    expect(screen.getByText('Engine archived issues')).toBeInTheDocument();
    expect(listIssues).toHaveBeenCalledWith(
      expect.objectContaining({ team_id: 'team-1', archived_only: true })
    );
  });
});

describe('creating and saving', () => {
  it('opens the create dialog on this team', async () => {
    const user = userEvent.setup();
    renderPage();

    await user.click(await screen.findByRole('button', { name: 'New issue' }));

    expect(openCreate).toHaveBeenCalledWith(
      expect.objectContaining({ teamId: 'team-1' })
    );
  });

  it('hides creating from a guest', async () => {
    useWorkspaceMock.mockReturnValue(resolved('guest'));
    const { role: _role, ...guestTeam } = team;
    listTeams.mockResolvedValue([guestTeam]);
    renderPage();

    await findTeamName('Engine');
    expect(
      screen.queryByRole('button', { name: 'New issue' })
    ).not.toBeInTheDocument();
  });

  it('saves the list as a view shared with the team', async () => {
    const user = userEvent.setup();
    createView.mockResolvedValue({ view_id: 'view-9', name: 'Urgent work' });
    renderPage('/w/mine/team/ENG?group=priority');

    await user.click(
      await screen.findByRole('button', { name: 'Save as view' })
    );
    const dialog = await screen.findByRole('dialog');
    await user.type(within(dialog).getByLabelText('View name'), 'Urgent work');
    expect(within(dialog).getByLabelText('Location')).toHaveValue('team-1');
    await user.selectOptions(
      within(dialog).getByLabelText('Visibility'),
      'shared'
    );
    await user.click(within(dialog).getByRole('button', { name: 'Save view' }));

    await waitFor(() => {
      expect(createView).toHaveBeenCalledWith(
        expect.objectContaining({
          name: 'Urgent work',
          kind: 'list',
          team_id: 'team-1',
          group_by: 'priority',
          filter: { team_id: 'team-1' },
          icon: 'layers',
        })
      );
    });
    expect(await screen.findByText('View page')).toBeInTheDocument();
  });

  it('offers to save as a view even before anything changed', async () => {
    renderPage();

    await screen.findByText('Cache the token');
    expect(
      screen.getByRole('button', { name: 'Save as view' })
    ).toBeInTheDocument();
  });
});

describe('the team default display', () => {
  it('opens over the grouping the team saved', async () => {
    getDisplayDefaults.mockResolvedValue({
      ...noDefaults,
      list_display: { group_by: 'priority' },
    });
    renderPage();

    expect(
      await screen.findByRole('region', { name: 'High' })
    ).toBeInTheDocument();
    expect(
      screen.queryByRole('region', { name: 'Todo' })
    ).not.toBeInTheDocument();
  });

  it('lets an admin keep the display on screen as the team default', async () => {
    const user = userEvent.setup();
    renderPage('/w/mine/team/ENG?group=priority&done=week');

    await screen.findByRole('region', { name: 'High' });
    await user.click(screen.getByRole('button', { name: 'Display' }));
    await user.click(
      await screen.findByRole('button', { name: 'Save as team default' })
    );

    await waitFor(() => {
      expect(updateDisplayDefaults).toHaveBeenCalledWith({
        list_display: expect.objectContaining({
          group_by: 'priority',
          sub_group_by: 'none',
          completed_window: 'past_week',
        }) as unknown,
      });
    });
  });

  it('offers a member only the way back to the team default', async () => {
    const user = userEvent.setup();
    useWorkspaceMock.mockReturnValue(resolved('member'));
    listTeams.mockResolvedValue([{ ...team, role: 'member' }]);
    getDisplayDefaults.mockResolvedValue({
      ...noDefaults,
      list_display: { group_by: 'priority' },
    });
    renderPage('/w/mine/team/ENG?group=status');

    await screen.findByRole('region', { name: 'Todo' });
    await user.click(screen.getByRole('button', { name: 'Display' }));
    await user.click(
      await screen.findByRole('button', { name: 'Reset to default' })
    );

    expect(
      await screen.findByRole('region', { name: 'High' })
    ).toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Save as team default' })
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Clear team default' })
    ).not.toBeInTheDocument();
  });
});

describe('the presets', () => {
  it('reads only the unstarted and started groups for the active preset', async () => {
    renderPage('/w/mine/team/ENG?scope=active');

    await waitFor(() => {
      expect(
        new Set(listIssues.mock.calls.map(([query]) => query['status_id']))
      ).toEqual(new Set(['st-todo', 'st-doing']));
    });
    expect(screen.getByRole('link', { name: 'Active' })).toHaveAttribute(
      'aria-current',
      'page'
    );
  });

  it('reads no group for the backlog preset when the team has no backlog status', async () => {
    renderPage('/w/mine/team/ENG?scope=backlog');

    await waitFor(() => {
      expect(screen.getByRole('link', { name: 'Backlog' })).toHaveAttribute(
        'aria-current',
        'page'
      );
    });
    expect(listIssues).not.toHaveBeenCalled();
  });

  it('reopens a preset in the display the viewer last left it in', async () => {
    localStorage.setItem(
      'standupless-team-scope-display:team-1:list:active',
      'group=priority'
    );
    renderPage('/w/mine/team/ENG?scope=active');

    expect(
      await screen.findByRole('region', { name: 'High' })
    ).toBeInTheDocument();
  });
});

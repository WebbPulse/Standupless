/**
 * The triage inbox keys: with an issue selected, 3 and M then M both open the
 * duplicate picker, as Linear binds them, and the help sheet lists both on one
 * row. The requester filter reaches the server-paged list, and grouping
 * puts each requester's rows under a heading with no requester last. A
 * selection in the address starts the peek's issue and team reads while the
 * list read is still in flight.
 */

import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import ShortcutProvider from '../../components/shortcuts/ShortcutProvider';
import type { WorkspaceContextType } from '../../contexts/WorkspaceContextDefinition';
import type { IssueRead, TeamRead } from '../../types/Api';
import BoundKeys from '../../test/BoundKeys';
import { keysBound } from '../../test/shortcuts';
import { getIssue } from '../../api/issues';
import { listCycles, listProjects } from '../../api/planning';
import { listLabels } from '../../api/teams';
import { listTriage } from '../../api/triage';
import TeamTriage from './TeamTriage';
import type { StatusRead } from '../../types/Api';
import { teamConfigsFrom } from '../../test/teamConfigs';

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

const waiting: IssueRead = {
  id: 'iss-1',
  workspace_id: 'ws-1',
  team_id: 'team-1',
  key: 'ENG-1',
  number: 1,
  title: 'Login fails on Safari',
  body: null,
  status_id: 'st-todo',
  priority: 'none',
  assignee_id: null,
  label_ids: [],
  estimate: null,
  start_date: null,
  due_date: null,
  parent_id: null,
  cycle_id: null,
  project_id: null,
  progress: { total: 0, completed: 0 },
  created_by: 'user-2',
  created_at: '2026-09-17T00:00:00Z',
  updated_at: '2026-09-17T00:00:00Z',
};

vi.mock('@webbpulse/auth/react', async () => {
  const actual = await vi.importActual<typeof import('@webbpulse/auth/react')>(
    '@webbpulse/auth/react'
  );
  return {
    ...actual,
    useQueryAuth: () => ({ waitForToken: () => Promise.resolve(null) }),
  };
});

vi.mock('../../hooks/useTeam', () => ({
  useTeam: () => ({
    team,
    teams: [team],
    workspaceId: 'ws-1',
    isLoading: false,
    notFound: false,
    error: null,
    refetch: vi.fn(),
  }),
}));

const workspace: WorkspaceContextType = {
  workspace: {
    id: 'ws-1',
    name: 'Mine',
    slug: 'mine',
    plan: 'free',
    created_at: '2026-09-17T00:00:00Z',
    role: 'admin',
  },
  isLoading: false,
  notFound: false,
  error: null,
  refresh: vi.fn(() => Promise.resolve()),
};

vi.mock('../../hooks/useWorkspace', () => ({
  useWorkspace: () => workspace,
}));

vi.mock('../../api/triage', () => ({
  listTriage: vi.fn(() =>
    Promise.resolve({ issues: [waiting], next_cursor: null })
  ),
  getTriageSettings: () =>
    Promise.resolve({
      team_id: 'team-1',
      enabled: true,
      responsible_user_ids: [],
      responsibility_action: 'none',
      require_priority: false,
      updated_at: null,
    }),
  acceptTriage: vi.fn(),
  declineTriage: vi.fn(),
  duplicateTriage: vi.fn(),
  snoozeTriage: vi.fn(),
}));

const triageStatuses: StatusRead[] = [
  { id: 'st-todo', name: 'Todo', category: 'unstarted', position: 0 },
];

vi.mock('../../api/teams', () => ({
  listTeamConfigs: () =>
    teamConfigsFrom(['team-1'], {
      statuses: () => Promise.resolve(triageStatuses),
    }),
  listTeamMembers: () => Promise.resolve([]),
  listLabels: vi.fn(() => Promise.resolve([])),
  createTeamLabel: vi.fn(),
  listStatuses: () => Promise.resolve(triageStatuses),
}));

vi.mock('../../api/issues', async () => {
  const actual =
    await vi.importActual<typeof import('../../api/issues')>(
      '../../api/issues'
    );
  return {
    ...actual,
    listIssues: () => Promise.resolve({ issues: [], next_cursor: null }),
    getIssue: vi.fn(() => Promise.resolve(waiting)),
  };
});

vi.mock('../../api/planning', () => ({
  listCycles: vi.fn(() => Promise.resolve({ cycles: [] })),
  listProjects: vi.fn(() =>
    Promise.resolve({ projects: [], next_cursor: null })
  ),
}));

vi.mock('../../components/issues/IssuePeek', () => ({
  default: ({ issueId }: { issueId: string }) => (
    <aside aria-label={`Peek ${issueId}`} />
  ),
}));

vi.mock('../../components/workspace/WorkspaceShell', () => ({
  default: ({
    children,
    actions,
  }: {
    children: ReactNode;
    actions?: ReactNode;
  }) => (
    <main>
      {actions}
      {children}
    </main>
  ),
}));

vi.mock('../../components/workspace/TeamTabs', () => ({
  default: () => null,
}));

vi.mock('../../components/workspace/TeamTitle', () => ({
  default: () => null,
}));

/** Mounts the triage route with the waiting issue selected. */
const renderPage = () =>
  render(
    <MemoryRouter initialEntries={['/w/mine/team/ENG/triage?i=iss-1']}>
      <ShortcutProvider>
        <BoundKeys />
        <Routes>
          <Route
            path="/w/:slug/team/:keyPrefix/triage"
            element={<TeamTriage />}
          />
        </Routes>
      </ShortcutProvider>
    </MemoryRouter>
  );

/** Presses a key on the document, as the shortcut layer hears it. */
const press = (key: string) => {
  act(() => {
    document.body.dispatchEvent(
      new KeyboardEvent('keydown', { key, bubbles: true })
    );
  });
};

beforeEach(() => {
  window.history.replaceState(null, '', '/');
  vi.mocked(listTriage).mockImplementation(() =>
    Promise.resolve({ issues: [waiting], next_cursor: null })
  );
});

describe('TeamTriage duplicate keys', () => {
  it('opens the duplicate picker on M then M', async () => {
    renderPage();
    await screen.findByLabelText('Peek iss-1');
    await keysBound('m m', '3');

    press('m');
    press('m');

    expect(
      await screen.findByRole('dialog', { name: 'Mark as duplicate' })
    ).toBeInTheDocument();
  });

  it('opens the duplicate picker on 3', async () => {
    renderPage();
    await screen.findByLabelText('Peek iss-1');
    await keysBound('m m', '3');

    press('3');

    expect(
      await screen.findByRole('dialog', { name: 'Mark as duplicate' })
    ).toBeInTheDocument();
  });
});

describe('TeamTriage requesters', () => {
  it('sends the requester filter to the server-paged list', async () => {
    const user = userEvent.setup();
    renderPage();
    await screen.findByLabelText('Peek iss-1');

    await user.click(screen.getByRole('button', { name: 'Requester filter' }));
    await user.click(await screen.findByRole('option', { name: /From Slack/ }));

    await waitFor(() => {
      expect(
        vi
          .mocked(listTriage)
          .mock.calls.some(
            ([workspaceId, query]) =>
              workspaceId === 'ws-1' &&
              query.team_id === 'team-1' &&
              query.requester_source === 'slack'
          )
      ).toBe(true);
    });
    expect(
      screen.getByRole('button', { name: 'Requester filter: From Slack' })
    ).toBeInTheDocument();
  });

  it('groups rows by requester with no requester last', async () => {
    vi.mocked(listTriage).mockImplementation(() =>
      Promise.resolve({
        issues: [
          waiting,
          {
            ...waiting,
            id: 'iss-2',
            key: 'ENG-2',
            title: 'Export is slow',
            requester: { source: 'slack', name: 'Sam', external_id: 'U2' },
          },
        ],
        next_cursor: null,
      })
    );
    const user = userEvent.setup();
    renderPage();
    await screen.findByText('Export is slow');

    await user.click(
      screen.getByRole('button', { name: 'Group by requester' })
    );

    const headings = screen.getAllByTestId('triage-requester-group');
    expect(headings.map((heading) => heading.textContent)).toEqual([
      'Sam1',
      'No requester1',
    ]);
    const list = screen.getByRole('region', { name: 'Triage' });
    const keys = within(list)
      .getAllByText(/^ENG-\d$/)
      .map((node) => node.textContent);
    expect(keys).toEqual(['ENG-2', 'ENG-1']);
  });
});

describe('TeamTriage loading', () => {
  it('reads the selected peek while the triage list is still in flight', async () => {
    vi.clearAllMocks();
    vi.mocked(listTriage).mockImplementation(
      () => new Promise(() => undefined)
    );
    renderPage();

    await waitFor(() => {
      expect(listProjects).toHaveBeenCalled();
    });
    expect(screen.queryByLabelText('Peek iss-1')).not.toBeInTheDocument();
    expect(vi.mocked(getIssue).mock.calls[0]?.slice(0, 2)).toEqual([
      'ws-1',
      'iss-1',
    ]);
    expect(vi.mocked(listLabels).mock.calls[0]?.slice(0, 2)).toEqual([
      'ws-1',
      'team-1',
    ]);
    expect(vi.mocked(listCycles).mock.calls[0]?.slice(0, 2)).toEqual([
      'ws-1',
      { team_id: 'team-1' },
    ]);
    expect(vi.mocked(listProjects).mock.calls[0]?.slice(0, 2)).toEqual([
      'ws-1',
      { team_id: 'team-1' },
    ]);
  });
});

/**
 * The issue detail page. Covers resolving the key through the by-key read, the
 * inline pickers each sending their own PATCH and showing the change before it
 * lands, the rollback when a write fails, the rail sections for the parent,
 * sub-issues, relations and links, the issue menu that adds them, the unified
 * timeline, following issue links within and across teams, and the
 * capability gate that hides every control, the phone layout that folds
 * the properties behind a toggle, and the phone bar that keeps the key on one
 * line by moving the rarer actions into the issue menu. The team's lists
 * start beside the by-key read, from the key's prefix, and an issue opened by
 * id reads its links and sub-issues beside its own read.
 */

import type { Editor } from '@tiptap/core';
import type React from 'react';
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {
  MemoryRouter,
  Route,
  Routes,
  useLocation,
  useNavigate,
} from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AuthContextType } from '../../contexts/AuthContextDefinition';
import type { WorkspaceContextType } from '../../contexts/WorkspaceContextDefinition';
import type {
  ActivityListRead,
  IssueListRead,
  IssueRead,
  LabelRead,
  LinkRead,
  TeamMemberRead,
  TeamRead,
  StatusRead,
  WorkspaceRead,
  WorkspaceRole,
} from '../../types/Api';
import { clearToasts } from '../../lib/toast';
import {
  DETAILS_PANEL_STORAGE_KEY,
  resetDetailsPanel,
} from '../../hooks/useDetailsPanel';
import {
  createShortcutRegistry,
  ShortcutRegistryContext,
} from '../../hooks/useShortcuts';
import IssuePane from '../../components/issues/IssuePane';
import IssueDetail from './IssueDetail';
import { teamConfigsFrom } from '../../test/teamConfigs';
import { findPlaceholderText } from '@webbpulse/vitest-config/pending';

const getIssueByKey = vi.fn<(key?: string) => Promise<IssueRead>>();
const updateIssue = vi.fn<(id: string, body: unknown) => Promise<IssueRead>>();
const listIssues = vi.fn<(query: unknown) => Promise<IssueListRead>>();
const listChildren = vi.fn<() => Promise<IssueListRead>>();
const listLinks = vi.fn<() => Promise<LinkRead[]>>();
const createLink = vi.fn<(body: unknown) => Promise<LinkRead>>();
const deleteLink = vi.fn<(linkId: string) => Promise<void>>();
const listActivity = vi.fn<() => Promise<ActivityListRead>>();
const archiveIssue = vi.fn<(id: string) => Promise<IssueRead>>();
const unarchiveIssue = vi.fn<(id: string) => Promise<IssueRead>>();
const moveIssue = vi.fn<(id: string, teamId: string) => Promise<IssueRead>>();

const listTeams = vi.fn<() => Promise<TeamRead[]>>();
const listStatuses = vi.fn<() => Promise<StatusRead[]>>();
const listLabels = vi.fn<() => Promise<LabelRead[]>>();
const listTeamMembers = vi.fn<() => Promise<TeamMemberRead[]>>();

vi.mock('../../api/drafts', () => ({
  listIssueDrafts: () => Promise.resolve([]),
  saveDraft: () => Promise.resolve({}),
  deleteDraft: () => Promise.resolve(),
}));

vi.mock('../../api/customers', () => ({
  listCustomers: () => Promise.resolve([]),
  listTargetRequests: () => Promise.resolve([]),
  createCustomer: vi.fn(),
  createCustomerRequest: vi.fn(),
  deleteCustomerRequest: vi.fn(),
}));

vi.mock('../../api/documents', () => ({
  listDocuments: () => Promise.resolve([]),
  listIssueDocuments: () => Promise.resolve([]),
  createDocument: vi.fn(),
  updateDocument: vi.fn(),
  deleteDocument: vi.fn(),
}));

vi.mock('../../api/issues', async () => {
  const actual =
    await vi.importActual<typeof import('../../api/issues')>(
      '../../api/issues'
    );
  return {
    ...actual,
    getIssueByKey: (_w: string, key: string) => getIssueByKey(key),
    getIssue: (_w: string, id: string) => getIssueByKey(id),
    updateIssue: (_w: string, id: string, body: unknown) =>
      updateIssue(id, body),
    listIssues: (_w: string, query: unknown) => listIssues(query),
    listChildren: () => listChildren(),
    listLinks: () => listLinks(),
    createLink: (_w: string, _i: string, body: unknown) => createLink(body),
    deleteLink: (_w: string, _i: string, linkId: string) => deleteLink(linkId),
    listActivity: () => listActivity(),
    archiveIssue: (_w: string, id: string) => archiveIssue(id),
    unarchiveIssue: (_w: string, id: string) => unarchiveIssue(id),
    moveIssue: (_w: string, id: string, teamId: string) =>
      moveIssue(id, teamId),
  };
});

const createLabel = vi.fn<(body: unknown) => Promise<LabelRead>>();

vi.mock('../../api/teams', () => ({
  listTeamConfigs: () =>
    teamConfigsFrom(['proj-1', 'proj-2'], {
      statuses: () => listStatuses(),
      labels: () => listLabels(),
      members: () => listTeamMembers(),
    }),
  listTeams: () => listTeams(),
  listStatuses: () => listStatuses(),
  listLabels: () => listLabels(),
  listTeamMembers: () => listTeamMembers(),
  createLabel: (_w: string, _t: string, body: unknown) => createLabel(body),
}));

vi.mock('../../api/releases', () => ({
  listIssueReleases: () => Promise.resolve({ releases: [] }),
}));

vi.mock('../../api/planning', () => ({
  listCycles: () => Promise.resolve({ cycles: [], next_cursor: null }),
  listProjects: () => Promise.resolve({ projects: [], next_cursor: null }),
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

const useAuthMock = vi.fn<() => AuthContextType>();

vi.mock('../../hooks/useAuth', () => ({
  useAuth: () => useAuthMock(),
}));

vi.mock('../../api/discussion', async () => {
  const actual = await vi.importActual<typeof import('../../api/discussion')>(
    '../../api/discussion'
  );
  return {
    ...actual,
    listComments: () => Promise.resolve({ comments: [], next_cursor: null }),
    listAttachments: () =>
      Promise.resolve({ attachments: [], next_cursor: null }),
    listReactions: () => Promise.resolve([]),
  };
});

/** A settled signed in session, which is the only state this page renders in. */
const session = (): AuthContextType => ({
  isAuthenticated: true,
  isLoading: false,
  isBusy: false,
  user: {
    id: 'user-1',
    email: 'someone@example.com',
    display_name: 'Someone',
    email_verified: true,
  },
  login: vi.fn(),
  logout: vi.fn(() => Promise.resolve()),
  checkAuthStatus: vi.fn(() => Promise.resolve()),
});

/** The team the issue belongs to, on the fibonacci scale so estimates show. */
const team: TeamRead = {
  id: 'proj-1',
  workspace_id: 'ws-1',
  name: 'Engine',
  key_prefix: 'ENG',
  description: null,
  estimate_scale: 'fibonacci',
  estimate_extended: true,
  created_at: '2026-09-17T00:00:00Z',
  updated_at: '2026-09-17T00:00:00Z',
  role: 'member',
};

/** Two statuses, so the status select has something to change to. */
const statuses: StatusRead[] = [
  { id: 'st-1', name: 'Todo', category: 'unstarted', position: 0 },
  { id: 'st-2', name: 'Doing', category: 'started', position: 1 },
];

/** One label, so the label checkboxes render. */
const label: LabelRead = { id: 'lb-1', name: 'bug', color: '#ef4444' };

/** One team member, so the assignee select has a person on it. */
const member: TeamMemberRead = {
  user_id: 'user-2',
  email: 'other@example.com',
  display_name: 'Other',
  role: 'member',
  added_at: '2026-09-17T00:00:00Z',
};

/** The issue the route resolves to, with two children done out of four. */
const issue: IssueRead = {
  id: 'iss-1',
  workspace_id: 'ws-1',
  team_id: 'proj-1',
  key: 'ENG-1',
  number: 1,
  title: 'Cache the token',
  body: 'Some **markdown** body',
  status_id: 'st-1',
  priority: 'high',
  assignee_id: null,
  label_ids: [],
  estimate: null,
  start_date: null,
  due_date: null,
  parent_id: null,
  cycle_id: null,
  project_id: null,
  progress: { total: 4, completed: 2 },
  created_by: 'user-1',
  created_at: '2026-09-17T00:00:00Z',
  updated_at: '2026-09-17T00:00:00Z',
};

/** A resolved workspace context with the caller holding `role`. */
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

/** Mounts the key route, which is the address this page answers. */
const renderPage = (key = 'ENG-1') =>
  render(
    <MemoryRouter initialEntries={[`/w/mine/issues/${key}`]}>
      <Routes>
        <Route path="/w/:slug/issues/:key" element={<IssueDetail />} />
      </Routes>
    </MemoryRouter>
  );

/** Shows the current path and steps back through history, like the browser. */
const HistoryProbe: React.FC = () => {
  const location = useLocation();
  const navigate = useNavigate();
  return (
    <>
      <output aria-label="Path">{location.pathname}</output>
      <button
        type="button"
        onClick={() => {
          void navigate(-1);
        }}
      >
        Back
      </button>
    </>
  );
};

/** Mounts the key route beside a probe that reads and rewinds the history. */
const renderWithHistory = (key = 'ENG-1') =>
  render(
    <MemoryRouter initialEntries={[`/w/mine/issues/${key}`]}>
      <HistoryProbe />
      <Routes>
        <Route path="/w/:slug/issues/:key" element={<IssueDetail />} />
      </Routes>
    </MemoryRouter>
  );

beforeEach(() => {
  for (const spy of [
    getIssueByKey,
    updateIssue,
    listIssues,
    listChildren,
    listLinks,
    createLink,
    deleteLink,
    listActivity,
    archiveIssue,
    unarchiveIssue,
    moveIssue,
    listTeams,
    listStatuses,
    listLabels,
    listTeamMembers,
    createLabel,
  ]) {
    spy.mockReset();
  }
  clearToasts();
  resetDetailsPanel();
  useWorkspaceMock.mockReset();
  useWorkspaceMock.mockReturnValue(resolved('member'));
  useAuthMock.mockReset();
  useAuthMock.mockReturnValue(session());
  getIssueByKey.mockResolvedValue(issue);
  updateIssue.mockResolvedValue(issue);
  listIssues.mockResolvedValue({ issues: [], next_cursor: null });
  listChildren.mockResolvedValue({ issues: [], next_cursor: null });
  listLinks.mockResolvedValue([]);
  listActivity.mockResolvedValue({ activity: [], next_cursor: null });
  listTeams.mockResolvedValue([team]);
  listStatuses.mockResolvedValue(statuses);
  listLabels.mockResolvedValue([label]);
  listTeamMembers.mockResolvedValue([member]);
});

describe('resolving the issue', () => {
  it('reads the issue by the key in the route', async () => {
    renderPage();

    expect(await screen.findByText('Cache the token')).toBeInTheDocument();
    expect(getIssueByKey).toHaveBeenCalled();
  });

  it('links back to the team the issue belongs to', async () => {
    renderPage();

    expect(await screen.findByRole('link', { name: 'Engine' })).toHaveAttribute(
      'href',
      '/w/mine/team/ENG'
    );
  });

  it('names the source key of an imported issue', async () => {
    getIssueByKey.mockResolvedValue({ ...issue, external_ref: 'PROJ-12' });
    renderPage();

    expect(
      await screen.findByText('Imported from PROJ-12')
    ).toBeInTheDocument();
  });

  it('says nothing about a source for an issue made here', async () => {
    renderPage();

    expect(await screen.findByText('Cache the token')).toBeInTheDocument();
    expect(screen.queryByText(/Imported from/)).not.toBeInTheDocument();
  });

  it('keeps showing a held issue without an error when a refresh fails', async () => {
    renderPage();
    expect(
      await screen.findByRole('textbox', { name: 'Issue title' })
    ).toBeInTheDocument();
    getIssueByKey.mockClear();
    getIssueByKey.mockRejectedValue(new Error('Load failed'));
    const stale = vi
      .spyOn(Date, 'now')
      .mockReturnValue(Date.now() + 60 * 60 * 1000);

    await waitFor(
      () => {
        fireEvent.focus(window);
        expect(getIssueByKey).toHaveBeenCalled();
      },
      { timeout: 5_000 }
    );

    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 50));
    });
    stale.mockRestore();
    expect(
      screen.queryByText('Could not load this issue.')
    ).not.toBeInTheDocument();
    expect(
      screen.getByRole('textbox', { name: 'Issue title' })
    ).toBeInTheDocument();
  });

  it('reads the team lists while the by-key read is still in flight', async () => {
    getIssueByKey.mockReturnValue(new Promise(() => undefined));
    renderPage();

    await waitFor(() => {
      expect(listStatuses).toHaveBeenCalled();
    });
    expect(listLabels).toHaveBeenCalled();
    expect(listTeamMembers).toHaveBeenCalled();
    expect(listIssues).toHaveBeenCalledWith(
      expect.objectContaining({ team_id: 'proj-1' })
    );
    expect(screen.queryByText('Cache the token')).not.toBeInTheDocument();
  });

  it('reads the links and sub-issues of an issue opened by id while its read is in flight', async () => {
    getIssueByKey.mockReturnValue(new Promise(() => undefined));
    render(
      <MemoryRouter initialEntries={['/w/mine/inbox']}>
        <Routes>
          <Route
            path="/w/:slug/inbox"
            element={<IssuePane issueId="iss-1" onClose={vi.fn()} />}
          />
        </Routes>
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(listLinks).toHaveBeenCalled();
    });
    expect(listChildren).toHaveBeenCalled();
    expect(screen.queryByText('Cache the token')).not.toBeInTheDocument();
  });

  it('surfaces a failed read', async () => {
    getIssueByKey.mockRejectedValue(new Error('boom'));
    renderPage();

    expect(
      await screen.findByText('Could not load this issue.')
    ).toBeInTheDocument();
  });
});

describe('editing the title and description', () => {
  /** The description surface once the lazily loaded editor has arrived. */
  const findDescription = (): Promise<HTMLElement> =>
    screen.findByRole('textbox', { name: 'Description' }, { timeout: 10_000 });

  it('saves a new title as its own patch on Enter', async () => {
    const user = userEvent.setup();
    renderPage();

    const field = await screen.findByRole('textbox', { name: 'Issue title' });
    await user.clear(field);
    await user.type(field, 'Cache the refresh token{Enter}');

    await waitFor(() => {
      expect(updateIssue).toHaveBeenCalledWith('iss-1', {
        title: 'Cache the refresh token',
      });
    });
  });

  it('refuses to save a title past the contract limit', async () => {
    const user = userEvent.setup();
    renderPage();

    const field = await screen.findByRole('textbox', { name: 'Issue title' });
    await user.clear(field);
    await user.paste('x'.repeat(201));
    await user.keyboard('{Enter}');

    expect(await screen.findAllByRole('alert')).not.toHaveLength(0);
    expect(updateIssue).not.toHaveBeenCalled();
  });

  it('renders the description as formatted text that is edited in place', async () => {
    renderPage();

    const surface = await findDescription();

    expect(surface).toHaveAttribute('contenteditable', 'true');
    expect(surface.querySelector('strong')).toHaveTextContent('markdown');
    expect(
      screen.queryByRole('button', { name: 'Edit description' })
    ).not.toBeInTheDocument();
    expect(screen.queryByText('Preview')).not.toBeInTheDocument();
  });

  it('clears the description to null rather than an empty string', async () => {
    renderPage();

    const surface = await findDescription();
    const editor = (surface as HTMLElement & { editor: Editor }).editor;
    act(() => {
      surface.focus();
      editor.commands.clearContent(true);
    });
    act(() => {
      fireEvent.keyDown(surface, { key: 'Enter', ctrlKey: true });
    });

    await waitFor(() => {
      expect(updateIssue).toHaveBeenCalledWith('iss-1', { body: null });
    });
  });
});

describe('editing the fields', () => {
  /** Opens a rail picker once the lists it offers have loaded. */
  const openPicker = async (
    user: ReturnType<typeof userEvent.setup>,
    name: RegExp | string
  ) => {
    const trigger = await screen.findByRole('button', { name });
    await user.click(trigger);
    return trigger;
  };

  /** Adds a property the panel hides while empty, which opens its picker. */
  const revealPicker = async (
    user: ReturnType<typeof userEvent.setup>,
    item: string
  ) => {
    await user.click(
      await screen.findByRole('button', { name: 'Add property' })
    );
    await user.click(await screen.findByRole('menuitem', { name: item }));
  };

  it('saves a status change on its own and shows it at once', async () => {
    let finish: (value: IssueRead) => void = () => undefined;
    updateIssue.mockImplementation(
      () =>
        new Promise<IssueRead>((resolve) => {
          finish = resolve;
        })
    );
    const user = userEvent.setup();
    renderPage();

    await openPicker(user, 'Status: Todo');
    await user.click(await screen.findByRole('option', { name: /Doing/ }));

    expect(
      screen.getByRole('button', { name: 'Status: Doing' })
    ).toBeInTheDocument();
    expect(updateIssue).toHaveBeenCalledWith('iss-1', { status_id: 'st-2' });
    finish({ ...issue, status_id: 'st-2', updated_at: '2026-09-18T00:00:00Z' });
    expect(
      await screen.findByRole('button', { name: 'Status: Doing' })
    ).toBeInTheDocument();
  });

  it('takes the change back and says so when the write fails', async () => {
    updateIssue.mockRejectedValue(new Error('boom'));
    const user = userEvent.setup();
    renderPage();

    await openPicker(user, 'Status: Todo');
    await user.click(await screen.findByRole('option', { name: /Doing/ }));

    expect(
      await screen.findAllByRole('alert', undefined, { timeout: 3000 })
    ).not.toHaveLength(0);
    expect(
      await screen.findByRole(
        'button',
        { name: 'Status: Todo' },
        { timeout: 3000 }
      )
    ).toBeInTheDocument();
  });

  it('saves a priority change from its number key', async () => {
    const user = userEvent.setup();
    renderPage();

    await openPicker(user, 'Priority: High');
    await user.keyboard('4');

    await waitFor(() => {
      expect(updateIssue).toHaveBeenCalledWith('iss-1', { priority: 'low' });
    });
  });

  it('clears the assignee to null rather than an empty string', async () => {
    getIssueByKey.mockResolvedValue({ ...issue, assignee_id: 'user-2' });
    const user = userEvent.setup();
    renderPage();

    await openPicker(user, 'Assignee: Other');
    await user.click(screen.getByRole('option', { name: /No assignee/ }));

    await waitFor(() => {
      expect(updateIssue).toHaveBeenCalledWith('iss-1', { assignee_id: null });
    });
  });

  it('offers the estimates the team scale allows', async () => {
    const user = userEvent.setup();
    renderPage();

    await revealPicker(user, 'Estimate');
    const values = within(
      await screen.findByRole('listbox', { name: 'Estimate' })
    )
      .getAllByRole('option')
      .map((option) => option.textContent);
    expect(values).toHaveLength(8);
    expect(values[values.length - 1]).toContain('21');
  });

  it('flags an estimate the team scale no longer offers', async () => {
    listTeams.mockResolvedValue([
      { ...team, estimate_scale: 'tshirt', estimate_extended: false },
    ]);
    getIssueByKey.mockResolvedValue({ ...issue, estimate: '13' });
    const user = userEvent.setup();
    renderPage();

    await openPicker(user, /^Estimate: 13 \(not on this team's scale\)/);
    const flagged = within(
      screen.getByRole('listbox', { name: 'Estimate' })
    ).getByRole('option', { name: /13/ });
    expect(flagged).toHaveTextContent("Not on this team's scale");
    expect(updateIssue).not.toHaveBeenCalled();
  });

  it('leaves the estimate out when the team turned the scale off', async () => {
    listTeams.mockResolvedValue([{ ...team, estimate_scale: 'off' }]);
    renderPage();

    await screen.findByRole('button', { name: 'Status: Todo' });
    expect(
      screen.queryByRole('button', { name: /^Estimate:/ })
    ).not.toBeInTheDocument();
    await userEvent
      .setup()
      .click(screen.getByRole('button', { name: 'Add property' }));
    expect(
      screen.queryByRole('menuitem', { name: 'Estimate' })
    ).not.toBeInTheDocument();
  });

  it('adds a label by sending the whole list, which is how the contract sets it', async () => {
    const user = userEvent.setup();
    renderPage();

    await openPicker(user, /^Labels:/);
    await user.click(await screen.findByRole('option', { name: /bug/ }));

    await waitFor(() => {
      expect(updateIssue).toHaveBeenCalledWith('iss-1', {
        label_ids: ['lb-1'],
      });
    });
  });

  it('offers a member no label creation, since that is a team admin action', async () => {
    const user = userEvent.setup();
    renderPage();

    await openPicker(user, /^Labels:/);
    await user.keyboard('infra');
    expect(
      screen.queryByRole('option', { name: /Create label/ })
    ).not.toBeInTheDocument();
  });

  it('saves a due date typed into the custom field', async () => {
    const user = userEvent.setup();
    renderPage();

    await revealPicker(user, 'Due date');
    await user.type(
      await screen.findByLabelText('Custom date'),
      '2026-10-01{Enter}'
    );

    await waitFor(() => {
      expect(updateIssue).toHaveBeenCalledWith('iss-1', {
        due_date: '2026-10-01',
      });
    });
  });

  it('refuses a due date that falls before the start date', async () => {
    getIssueByKey.mockResolvedValue({ ...issue, start_date: '2026-10-05' });
    const user = userEvent.setup();
    renderPage();

    await revealPicker(user, 'Due date');
    await user.type(
      await screen.findByLabelText('Custom date'),
      '2026-10-01{Enter}'
    );

    expect(
      await screen.findByText(/due date cannot fall before/i)
    ).toBeInTheDocument();
    expect(updateIssue).not.toHaveBeenCalled();
  });

  it('offers a parent from the same team, never the issue itself', async () => {
    listIssues.mockResolvedValue({
      issues: [
        issue,
        { ...issue, id: 'iss-9', key: 'ENG-9', title: 'The epic' },
      ],
      next_cursor: null,
    });
    const user = userEvent.setup();
    renderPage();

    await waitFor(() => {
      expect(listIssues).toHaveBeenCalled();
    });
    await revealPicker(user, 'Parent');
    const rows = (await screen.findAllByRole('option')).map(
      (option) => option.textContent ?? ''
    );
    expect(rows.some((row) => row.includes('ENG-9'))).toBe(true);
    expect(rows.some((row) => row.includes('ENG-1'))).toBe(false);
  });
});

/** One relation row as the links read returns it. */
const relation = (
  type: LinkRead['type'],
  targetKey: string,
  targetTitle: string
): LinkRead => ({
  link_id: `ln-${targetKey}`,
  issue_id: 'iss-1',
  type,
  target_issue_id: `id-${targetKey}`,
  target_key: targetKey,
  target_title: targetTitle,
  created_by: 'user-1',
  created_at: '2026-09-17T00:00:00Z',
});

/** The main column section with the given name, once it has rendered. */
const railSection = async (name: string): Promise<HTMLElement> =>
  screen.findByRole('region', { name });

describe('the sub-issues', () => {
  it('offers Add sub-issues under the description when there are none', async () => {
    getIssueByKey.mockResolvedValue({
      ...issue,
      progress: { total: 0, completed: 0 },
    });
    const user = userEvent.setup();
    renderPage();

    const add = await screen.findByRole('button', { name: 'Add sub-issues' });
    expect(
      screen.queryByRole('region', { name: 'Sub-issues' })
    ).not.toBeInTheDocument();
    await user.click(add);

    const section = await railSection('Sub-issues');
    expect(
      within(section).getByRole('textbox', { name: 'New sub-issue title' })
    ).toHaveFocus();
    expect(
      screen.queryByRole('button', { name: 'Add sub-issues' })
    ).not.toBeInTheDocument();
  });

  it('hides Add sub-issues once the issue has sub-issues', async () => {
    renderPage();

    await railSection('Sub-issues');
    expect(
      screen.queryByRole('button', { name: 'Add sub-issues' })
    ).not.toBeInTheDocument();
  });

  it('counts done over total from the rollup, not from the rows', async () => {
    renderPage();

    const section = await railSection('Sub-issues');
    expect(within(section).getByText('2/4')).toBeInTheDocument();
  });

  it('lists the children it loaded, each linking to its issue', async () => {
    listChildren.mockResolvedValue({
      issues: [{ ...issue, id: 'iss-2', key: 'ENG-2', title: 'A child' }],
      next_cursor: null,
    });
    renderPage();

    const child = await screen.findByText('A child');
    expect(child.closest('a')).toHaveAttribute('href', '/w/mine/issues/ENG-2');
  });

  it('folds the section away from its header', async () => {
    listChildren.mockResolvedValue({
      issues: [{ ...issue, id: 'iss-2', key: 'ENG-2', title: 'A child' }],
      next_cursor: null,
    });
    const user = userEvent.setup();
    renderPage();

    await screen.findByText('A child');
    const section = await railSection('Sub-issues');
    const toggle = within(section).getByRole('button', { name: /Sub-issues/ });
    await user.click(toggle);

    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByText('A child')).not.toBeVisible();
  });
});

describe('the parent', () => {
  it('shows the parent above the title and in the rail, linked', async () => {
    const epic = { ...issue, id: 'iss-9', key: 'ENG-9', title: 'The epic' };
    getIssueByKey.mockResolvedValue({ ...issue, parent_id: 'iss-9' });
    listIssues.mockResolvedValue({ issues: [epic], next_cursor: null });
    renderPage();

    const links = await screen.findAllByRole('link', {
      name: 'Sub-issue of ENG-9 The epic',
    });
    expect(links).toHaveLength(2);
    for (const link of links) {
      expect(link).toHaveAttribute('href', '/w/mine/issues/ENG-9');
    }
  });

  it('shows no parent line for an issue without a parent', async () => {
    renderPage();

    await railSection('Sub-issues');
    expect(
      screen.queryByRole('link', { name: /^Sub-issue of / })
    ).not.toBeInTheDocument();
  });
});

describe('following issue links', () => {
  const ops: TeamRead = {
    ...team,
    id: 'proj-2',
    name: 'Operations',
    key_prefix: 'OPS',
  };
  const other: IssueRead = {
    ...issue,
    id: 'id-OPS-7',
    team_id: 'proj-2',
    key: 'OPS-7',
    title: 'Over in operations',
  };

  it('opens a related issue in another team and comes back', async () => {
    listTeams.mockResolvedValue([team, ops]);
    getIssueByKey.mockImplementation((key) =>
      Promise.resolve(key === 'OPS-7' ? other : issue)
    );
    listLinks.mockResolvedValue([
      relation('relates_to', 'OPS-7', 'Over in operations'),
    ]);
    const user = userEvent.setup();
    renderWithHistory();

    const related = await screen.findByRole('list', { name: 'Related' });
    await user.click(within(related).getByRole('link', { name: /OPS-7/ }));

    expect(
      await screen.findByRole('textbox', { name: 'Issue title' })
    ).toHaveValue('Over in operations');
    await waitFor(() => {
      expect(screen.getByRole('status', { name: 'Path' })).toHaveTextContent(
        '/w/mine/issues/OPS-7'
      );
    });

    await user.click(screen.getByRole('button', { name: 'Back' }));

    await waitFor(() => {
      expect(screen.getByRole('textbox', { name: 'Issue title' })).toHaveValue(
        'Cache the token'
      );
    });
    expect(screen.getByRole('status', { name: 'Path' })).toHaveTextContent(
      '/w/mine/issues/ENG-1'
    );
  });

  it('opens a related issue in the same team and comes back', async () => {
    const sibling: IssueRead = {
      ...issue,
      id: 'id-ENG-3',
      key: 'ENG-3',
      title: 'Next door',
    };
    getIssueByKey.mockImplementation((key) =>
      Promise.resolve(key === 'ENG-3' ? sibling : issue)
    );
    listLinks.mockResolvedValue([relation('relates_to', 'ENG-3', 'Next door')]);
    const user = userEvent.setup();
    renderWithHistory();

    const related = await screen.findByRole('list', { name: 'Related' });
    await user.click(within(related).getByRole('link', { name: /ENG-3/ }));

    expect(
      await screen.findByRole('textbox', { name: 'Issue title' })
    ).toHaveValue('Next door');
    await waitFor(() => {
      expect(screen.getByRole('status', { name: 'Path' })).toHaveTextContent(
        '/w/mine/issues/ENG-3'
      );
    });

    await user.click(screen.getByRole('button', { name: 'Back' }));

    await waitFor(() => {
      expect(screen.getByRole('textbox', { name: 'Issue title' })).toHaveValue(
        'Cache the token'
      );
    });
    expect(screen.getByRole('status', { name: 'Path' })).toHaveTextContent(
      '/w/mine/issues/ENG-1'
    );
  });

  it('opens a sub-issue without bouncing back to the parent', async () => {
    const child: IssueRead = {
      ...issue,
      id: 'iss-2',
      key: 'ENG-2',
      title: 'A child',
      parent_id: 'iss-1',
    };
    getIssueByKey.mockImplementation((key) =>
      Promise.resolve(key === 'ENG-2' ? child : issue)
    );
    listChildren.mockResolvedValue({ issues: [child], next_cursor: null });
    const user = userEvent.setup();
    renderWithHistory();

    await user.click(await screen.findByText('A child'));

    await waitFor(() => {
      expect(screen.getByRole('textbox', { name: 'Issue title' })).toHaveValue(
        'A child'
      );
    });
    expect(screen.getByRole('status', { name: 'Path' })).toHaveTextContent(
      '/w/mine/issues/ENG-2'
    );
  });
});

describe('the relations', () => {
  it('groups relations by how they relate', async () => {
    listLinks.mockResolvedValue([
      relation('blocks', 'ENG-3', 'Blocked thing'),
      relation('blocked_by', 'ENG-6', 'Upstream'),
    ]);
    renderPage();

    const blocking = await screen.findByRole('list', { name: 'Blocking' });
    expect(within(blocking).getByText('ENG-3')).toBeInTheDocument();
    const blockedBy = screen.getByRole('list', { name: 'Blocked by' });
    expect(within(blockedBy).getByText('Upstream')).toBeInTheDocument();
  });

  it('moves a finished blocker under Related, as Linear does', async () => {
    listLinks.mockResolvedValue([
      {
        ...relation('blocked_by', 'ENG-7', 'Shipped upstream'),
        target_status: { id: 'st-done', name: 'Done', category: 'completed' },
      },
      relation('blocked_by', 'ENG-6', 'Upstream'),
    ]);
    renderPage();

    const related = await screen.findByRole('list', { name: 'Related' });
    expect(within(related).getByText('ENG-7')).toBeInTheDocument();
    const blockedBy = screen.getByRole('list', { name: 'Blocked by' });
    expect(within(blockedBy).queryByText('ENG-7')).toBeNull();
    expect(within(blockedBy).getByText('ENG-6')).toBeInTheDocument();
  });

  it('names the read only inverse the contract returns', async () => {
    listLinks.mockResolvedValue([
      relation('duplicated_by', 'ENG-4', 'The copy'),
    ]);
    renderPage();

    const group = await screen.findByRole('list', { name: 'Duplicates' });
    expect(within(group).getByText('ENG-4')).toBeInTheDocument();
  });

  it('removes a relation', async () => {
    listLinks.mockResolvedValue([relation('blocks', 'ENG-3', 'Blocked thing')]);
    deleteLink.mockResolvedValue(undefined);
    const user = userEvent.setup();
    renderPage();

    await user.click(
      await screen.findByRole('button', { name: 'Remove relation to ENG-3' })
    );

    await waitFor(() => {
      expect(deleteLink).toHaveBeenCalledWith('ln-ENG-3');
    });
  });

  it('adds a relation from the properties add menu through the picker', async () => {
    listIssues.mockResolvedValue({
      issues: [{ ...issue, id: 'iss-5', key: 'ENG-5', title: 'Target' }],
      next_cursor: null,
    });
    createLink.mockResolvedValue(relation('blocks', 'ENG-5', 'Target'));
    const user = userEvent.setup();
    renderPage();

    await user.click(
      await screen.findByRole('button', { name: 'Add property' })
    );
    await user.click(await screen.findByRole('menuitem', { name: 'Relation' }));
    const dialog = await screen.findByRole('dialog', { name: 'Add relation' });
    await user.selectOptions(
      within(dialog).getByLabelText('Relation'),
      'blocks'
    );
    await user.type(within(dialog).getByLabelText('Find an issue'), 'ENG-5');
    await user.click(
      await within(dialog).findByRole('button', { name: /ENG-5/ })
    );

    await waitFor(() => {
      expect(createLink).toHaveBeenCalledWith({
        type: 'blocks',
        target_issue_id: 'iss-5',
      });
    });
  });

  it('marks the issue as blocked by another from the issue menu', async () => {
    listIssues.mockResolvedValue({
      issues: [{ ...issue, id: 'iss-5', key: 'ENG-5', title: 'Target' }],
      next_cursor: null,
    });
    createLink.mockResolvedValue(relation('blocked_by', 'ENG-5', 'Target'));
    const user = userEvent.setup();
    renderPage();

    await user.click(
      await screen.findByRole('button', { name: 'Issue actions' })
    );
    await user.click(
      screen.getByRole('menuitem', { name: /Mark as blocked by/ })
    );
    const dialog = await screen.findByRole('dialog', {
      name: 'Mark as blocked by',
    });
    await user.type(within(dialog).getByLabelText('Find an issue'), 'ENG-5');
    await user.click(
      await within(dialog).findByRole('button', { name: /ENG-5/ })
    );

    await waitFor(() => {
      expect(createLink).toHaveBeenCalledWith({
        type: 'blocked_by',
        target_issue_id: 'iss-5',
      });
    });
  });
});

describe('reporting an issue', () => {
  it('opens the report from the issue menu', async () => {
    const user = userEvent.setup();
    renderPage();

    await user.click(
      await screen.findByRole('button', { name: 'Issue actions' })
    );
    await user.click(screen.getByRole('menuitem', { name: 'Report…' }));

    expect(
      await screen.findByRole('dialog', { name: 'Report issue' })
    ).toBeInTheDocument();
  });
});

describe('archiving', () => {
  const archivedAt = '2026-09-20T10:00:00Z';

  it('archives the issue from the issue menu and shows the archived banner', async () => {
    archiveIssue.mockResolvedValue({ ...issue, archived_at: archivedAt });
    const user = userEvent.setup();
    renderPage();

    await user.click(
      await screen.findByRole('button', { name: 'Issue actions' })
    );
    getIssueByKey.mockResolvedValue({ ...issue, archived_at: archivedAt });
    await user.click(screen.getByRole('menuitem', { name: /Archive issue/ }));

    await waitFor(() => {
      expect(archiveIssue).toHaveBeenCalledWith(issue.id);
    });
    expect(
      await screen.findByText(/It is hidden from lists and boards/)
    ).toBeInTheDocument();
  });

  it('restores an archived issue from its banner', async () => {
    getIssueByKey.mockResolvedValue({ ...issue, archived_at: archivedAt });
    unarchiveIssue.mockResolvedValue({
      ...issue,
      archived_at: null,
      updated_at: '2026-09-26T00:00:00Z',
    });
    const user = userEvent.setup();
    renderPage();

    await screen.findByText(/It is hidden from lists and boards/);
    getIssueByKey.mockResolvedValue({ ...issue, archived_at: null });
    await user.click(screen.getByRole('button', { name: 'Restore' }));

    await waitFor(() => {
      expect(unarchiveIssue).toHaveBeenCalledWith(issue.id);
    });
    await waitFor(() => {
      expect(
        screen.queryByText(/It is hidden from lists and boards/)
      ).not.toBeInTheDocument();
    });
  });
});

describe('moving to another team', () => {
  const ops: TeamRead = {
    ...team,
    id: 'proj-2',
    name: 'Operations',
    key_prefix: 'OPS',
  };
  const moved: IssueRead = { ...issue, team_id: 'proj-2', key: 'OPS-4' };

  it('moves the issue from the rail and follows it to its new key', async () => {
    listTeams.mockResolvedValue([team, ops]);
    moveIssue.mockResolvedValue(moved);
    const user = userEvent.setup();
    renderWithHistory();

    await user.click(
      await screen.findByRole('button', { name: 'Team: Engine' })
    );
    getIssueByKey.mockResolvedValue(moved);
    await user.click(screen.getByRole('option', { name: /Operations/ }));

    await waitFor(() => {
      expect(moveIssue).toHaveBeenCalledWith(issue.id, 'proj-2');
    });
    await waitFor(() => {
      expect(screen.getByRole('status', { name: 'Path' })).toHaveTextContent(
        '/w/mine/issues/OPS-4'
      );
    });
    expect(await screen.findByText('OPS-4')).toBeInTheDocument();
    expect(
      await screen.findByText('Moved ENG-1 to Operations as OPS-4')
    ).toBeInTheDocument();
  });

  it('offers the move in the issue menu', async () => {
    const user = userEvent.setup();
    renderPage();

    await user.click(
      await screen.findByRole('button', { name: 'Issue actions' })
    );
    await user.click(screen.getByRole('menuitem', { name: /Move to team/ }));

    expect(
      await screen.findByRole('dialog', { name: 'Move to team, ENG-1' })
    ).toBeInTheDocument();
  });

  it('replaces an old key in the address with the current one', async () => {
    listTeams.mockResolvedValue([team, ops]);
    getIssueByKey.mockResolvedValue(moved);
    renderPage('ENG-1');

    expect(await screen.findByText('OPS-4')).toBeInTheDocument();
  });
});

describe('deleting', () => {
  it('opens the delete confirmation from the issue menu', async () => {
    const user = userEvent.setup();
    renderPage();

    await user.click(
      await screen.findByRole('button', { name: 'Issue actions' })
    );
    await user.click(screen.getByRole('menuitem', { name: /Delete/ }));

    expect(
      await screen.findByRole('dialog', { name: 'Delete issue?' })
    ).toBeInTheDocument();
  });
});

describe('the links and attachments', () => {
  it('opens the add link dialog from the issue menu', async () => {
    const user = userEvent.setup();
    renderPage();

    await user.click(
      await screen.findByRole('button', { name: 'Issue actions' })
    );
    await user.click(screen.getByRole('menuitem', { name: /Add link/ }));

    expect(
      await screen.findByRole('dialog', { name: 'Add link' })
    ).toBeInTheDocument();
  });
});

describe('the timeline', () => {
  it('says what changed and names the status from and to', async () => {
    listActivity.mockResolvedValue({
      activity: [
        {
          activity_id: 'ac-1',
          issue_id: 'iss-1',
          kind: 'field_changed',
          field: 'status_id',
          from: 'st-1',
          to: 'st-2',
          actor_kind: 'user',
          actor_id: 'user-2',
          created_at: '2026-09-17T01:00:00Z',
        },
      ],
      next_cursor: null,
    });
    renderPage();

    const timeline = await screen.findByRole('list', { name: 'Timeline' });
    await waitFor(() => {
      expect(timeline).toHaveTextContent(
        /Other\s*changed the status from\s*Todo\s*to\s*Doing/
      );
    });
  });

  it('names a non-human actor without looking for a member', async () => {
    listActivity.mockResolvedValue({
      activity: [
        {
          activity_id: 'ac-2',
          issue_id: 'iss-1',
          kind: 'created',
          field: null,
          from: null,
          to: null,
          actor_kind: 'github',
          actor_id: 'gh-1',
          created_at: '2026-09-17T01:00:00Z',
        },
      ],
      next_cursor: null,
    });
    renderPage();

    const timeline = await screen.findByRole('list', { name: 'Timeline' });
    await waitFor(() => {
      expect(timeline).toHaveTextContent(/GitHub\s*created the issue/);
    });
  });

  it('loads older activity at the top on request', async () => {
    listActivity.mockResolvedValueOnce({
      activity: [
        {
          activity_id: 'ac-1',
          issue_id: 'iss-1',
          kind: 'created',
          field: null,
          from: null,
          to: null,
          actor_kind: 'user',
          actor_id: 'user-2',
          created_at: '2026-09-17T01:00:00Z',
        },
      ],
      next_cursor: 'cur-2',
    });
    listActivity.mockResolvedValue({
      activity: [
        {
          activity_id: 'ac-2',
          issue_id: 'iss-1',
          kind: 'link_added',
          field: null,
          from: null,
          to: null,
          actor_kind: 'user',
          actor_id: 'user-2',
          created_at: '2026-09-17T00:30:00Z',
        },
      ],
      next_cursor: null,
    });
    const user = userEvent.setup();
    renderPage();

    await user.click(
      await screen.findByRole('button', { name: 'Show older activity' })
    );

    const timeline = screen.getByRole('list', { name: 'Timeline' });
    await waitFor(() => {
      expect(timeline).toHaveTextContent(/linked this to another issue/);
    });
    const text = timeline.textContent ?? '';
    expect(text.indexOf('linked this to')).toBeLessThan(
      text.indexOf('created the issue')
    );
  });
});

describe('the capability gate', () => {
  it('hides every control from a guest, since the server authorizes anyway', async () => {
    useWorkspaceMock.mockReturnValue(resolved('guest'));
    const { role: _role, ...guestTeam } = team;
    listTeams.mockResolvedValue([guestTeam]);
    renderPage();

    await screen.findByText('Cache the token');
    expect(
      screen.queryByRole('button', { name: 'Edit title' })
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Edit description' })
    ).not.toBeInTheDocument();
    expect(
      await screen.findByRole('button', { name: 'Status: Todo' })
    ).toBeDisabled();
    expect(
      screen.queryByRole('button', { name: 'Add relation' })
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Add property' })
    ).not.toBeInTheDocument();
    await userEvent
      .setup()
      .click(screen.getByRole('button', { name: 'Issue actions' }));
    expect(
      screen.queryByRole('menuitem', { name: /Add link/ })
    ).not.toBeInTheDocument();
    expect(
      screen.getByRole('menuitem', { name: 'Copy link' })
    ).toBeInTheDocument();
  });
});

describe('the details panel', () => {
  it('hides and shows from the bar, and remembers the choice', async () => {
    const user = userEvent.setup();
    const { unmount } = renderPage();

    expect(
      await screen.findByRole('complementary', { name: 'Properties' })
    ).toBeInTheDocument();
    await user.click(
      await screen.findByRole('button', { name: 'Hide details panel' })
    );

    expect(
      screen.queryByRole('complementary', { name: 'Properties' })
    ).not.toBeInTheDocument();
    expect(localStorage.getItem(DETAILS_PANEL_STORAGE_KEY)).toBe('hidden');

    unmount();
    renderPage();
    const show = await screen.findByRole('button', {
      name: 'Show details panel',
    });
    expect(
      screen.queryByRole('complementary', { name: 'Properties' })
    ).not.toBeInTheDocument();

    await user.click(show);
    expect(
      await screen.findByRole('complementary', { name: 'Properties' })
    ).toBeInTheDocument();
    expect(localStorage.getItem(DETAILS_PANEL_STORAGE_KEY)).toBeNull();
  });

  it('toggles on Ctrl+I and keeps the property keys working while hidden', async () => {
    const registry = createShortcutRegistry();
    const press = (key: string, init: KeyboardEventInit = {}): void => {
      act(() => {
        registry.handleKey(
          new KeyboardEvent('keydown', {
            key,
            bubbles: true,
            cancelable: true,
            ...init,
          })
        );
      });
    };
    render(
      <ShortcutRegistryContext.Provider value={registry}>
        <MemoryRouter initialEntries={['/w/mine/issues/ENG-1']}>
          <Routes>
            <Route path="/w/:slug/issues/:key" element={<IssueDetail />} />
          </Routes>
        </MemoryRouter>
      </ShortcutRegistryContext.Provider>
    );

    await screen.findByRole('complementary', { name: 'Properties' });
    await screen.findByRole('button', { name: 'Hide details panel' });
    press('i', { ctrlKey: true });

    expect(
      screen.queryByRole('complementary', { name: 'Properties' })
    ).not.toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: 'Show details panel' })
    ).toHaveAttribute('aria-pressed', 'false');

    press('s');
    fireEvent.click(await screen.findByRole('option', { name: /Doing/ }));
    await waitFor(() => {
      expect(updateIssue).toHaveBeenCalledWith('iss-1', { status_id: 'st-2' });
    });

    press('i', { metaKey: true });
    expect(
      await screen.findByRole('complementary', { name: 'Properties' })
    ).toBeInTheDocument();
  });
});

describe('on a phone', () => {
  it('folds the properties behind a toggle below the sm breakpoint and leaves desktop alone', async () => {
    const user = userEvent.setup();
    renderPage();

    const panel = await screen.findByRole('complementary', {
      name: 'Properties',
    });
    const toggle = screen.getByRole('button', { name: 'Show properties' });
    expect(toggle).toHaveClass('sm:hidden');
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(panel).toHaveClass('max-sm:hidden');
    expect(panel.className).not.toMatch(/(^|\s)hidden(\s|$)/);

    await user.click(toggle);

    expect(
      screen.getByRole('button', { name: 'Hide properties' })
    ).toHaveAttribute('aria-expanded', 'true');
    expect(
      screen.getByRole('complementary', { name: 'Properties' })
    ).not.toHaveClass('max-sm:hidden');
  });

  it('keeps the title and description ahead of the properties', async () => {
    renderPage();

    const panel = await screen.findByRole('complementary', {
      name: 'Properties',
    });
    const title = screen.getByText('Cache the token');
    expect(
      title.compareDocumentPosition(panel) & Node.DOCUMENT_POSITION_FOLLOWING
    ).toBeTruthy();
  });
});

describe('the issue bar on a phone', () => {
  /** Makes every media query miss, as a viewport below the `sm` breakpoint does. */
  const stubPhone = (): void => {
    vi.stubGlobal('matchMedia', (query: string) => ({
      matches: false,
      media: query,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    }));
  };

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('keeps the key on one line and folds the rarer actions into More', async () => {
    stubPhone();
    const user = userEvent.setup();
    renderPage();

    const key = await screen.findByText('ENG-1', { selector: 'span' });
    expect(key).toHaveClass('whitespace-nowrap', 'shrink-0');
    expect(
      screen.queryByRole('button', { name: 'Hide details panel' })
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Share' })
    ).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Issue actions' }));
    const menu = screen.getByRole('menu', { name: 'Issue actions' });
    expect(
      within(menu).getByRole('menuitem', { name: 'Hide details panel' })
    ).toBeInTheDocument();
    await user.click(within(menu).getByRole('menuitem', { name: 'Share…' }));

    expect(
      await screen.findByRole('dialog', { name: 'Share' })
    ).toBeInTheDocument();
  });

  it('opens and closes the details panel from More', async () => {
    stubPhone();
    const user = userEvent.setup();
    renderPage();

    await user.click(
      await screen.findByRole('button', { name: 'Issue actions' })
    );
    await user.click(
      screen.getByRole('menuitem', { name: 'Hide details panel' })
    );

    expect(localStorage.getItem(DETAILS_PANEL_STORAGE_KEY)).toBe('hidden');
  });

  it('keeps Close in a pane and moves the favorite and full page into More', async () => {
    stubPhone();
    const user = userEvent.setup();
    const onClose = vi.fn();
    render(
      <MemoryRouter initialEntries={['/w/mine/inbox']}>
        <Routes>
          <Route
            path="/w/:slug/inbox"
            element={<IssuePane issueId="iss-1" onClose={onClose} />}
          />
        </Routes>
      </MemoryRouter>
    );

    const key = await screen.findByText('ENG-1', { selector: 'span' });
    expect(key).toHaveClass('whitespace-nowrap', 'shrink-0');
    expect(screen.getByRole('button', { name: 'Close' })).toBeInTheDocument();
    expect(
      screen.queryByRole('link', { name: 'Open full page' })
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Add to favorites' })
    ).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Issue actions' }));
    const menu = screen.getByRole('menu', { name: 'Issue actions' });
    expect(
      within(menu).getByRole('menuitem', { name: 'Add to favorites' })
    ).toBeInTheDocument();
    expect(
      within(menu).getByRole('menuitem', { name: 'Open full page' })
    ).toHaveAttribute('href', '/w/mine/issues/ENG-1');
  });

  it('leaves the desktop bar as it was', async () => {
    const user = userEvent.setup();
    renderPage();

    expect(
      await screen.findByRole('button', { name: 'Hide details panel' })
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Share' })).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Issue actions' }));
    expect(
      screen.queryByRole('menuitem', { name: 'Hide details panel' })
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole('menuitem', { name: 'Share…' })
    ).not.toBeInTheDocument();
  });
});

describe('the properties panel while its lists load', () => {
  /** The issue with an assignee and a label, whose names need the team's lists. */
  const assigned: IssueRead = {
    ...issue,
    assignee_id: 'user-2',
    label_ids: ['lb-1'],
  };

  it('shows placeholders, not empty-value labels, while the team config is pending', async () => {
    getIssueByKey.mockResolvedValue(assigned);
    listStatuses.mockReturnValue(new Promise<StatusRead[]>(() => undefined));
    renderPage();

    const panel = await screen.findByRole('complementary', {
      name: 'Properties',
    });
    const status = within(panel).getByRole('status', {
      name: 'Loading status',
    });
    expect(status).toHaveAttribute('data-pending', 'held');
    await waitFor(() => {
      expect(status).toHaveAttribute('data-pending', 'shown');
    });
    expect(
      findPlaceholderText(panel, {
        pendingText: [/^Unknown$/],
        extraText: ['Status', 'Add label', 'No assignee'],
      }).map((match) => match.text)
    ).toEqual([]);
    expect(
      within(panel).getByRole('status', { name: 'Loading assignee' })
    ).toBeInTheDocument();
    expect(
      within(panel).getByRole('status', { name: 'Loading labels' })
    ).toBeInTheDocument();
    for (const empty of ['Status', 'Unknown', 'Add label', 'No assignee']) {
      expect(within(panel).queryByText(empty)).not.toBeInTheDocument();
    }
    expect(
      within(panel).queryByRole('button', { name: /^Status:/ })
    ).not.toBeInTheDocument();
  });

  it('shows an error with a retry, not empty lists, when the team config read fails', async () => {
    const consoleError = vi
      .spyOn(console, 'error')
      .mockImplementation(() => undefined);
    getIssueByKey.mockResolvedValue(assigned);
    listStatuses.mockRejectedValue(
      Object.assign(new Error('Not Found'), { status: 404 })
    );
    const user = userEvent.setup();
    renderPage();

    const panel = await screen.findByRole('complementary', {
      name: 'Properties',
    });
    const message = await within(panel).findByText(
      "Couldn't load this team's statuses, labels and members."
    );
    const alert = message.closest<HTMLElement>('[role="alert"]');
    if (alert === null) throw new Error('The error has no alert role.');
    for (const empty of ['Status', 'Unknown', 'Add label']) {
      expect(within(panel).queryByText(empty)).not.toBeInTheDocument();
    }
    await waitFor(() => {
      expect(consoleError).toHaveBeenCalledWith(
        '[standupless] required read failed',
        { read: 'teams-config', message: 'Not Found', status: 404 }
      );
    });

    listStatuses.mockResolvedValue(statuses);
    await user.click(within(alert).getByRole('button', { name: 'Retry' }));

    expect(
      await within(panel).findByRole('button', { name: 'Status: Todo' })
    ).toBeInTheDocument();
    expect(
      within(panel).queryByText(
        "Couldn't load this team's statuses, labels and members."
      )
    ).not.toBeInTheDocument();
    consoleError.mockRestore();
  });

  it('shows the real values once the team config lands', async () => {
    getIssueByKey.mockResolvedValue(assigned);
    renderPage();

    const panel = await screen.findByRole('complementary', {
      name: 'Properties',
    });
    expect(
      await within(panel).findByRole('button', { name: 'Status: Todo' })
    ).toBeInTheDocument();
    expect(
      within(panel).getByRole('button', { name: 'Assignee: Other' })
    ).toBeInTheDocument();
    expect(within(panel).getByText('bug')).toBeInTheDocument();
    expect(
      within(panel).queryByRole('status', { name: /^Loading/ })
    ).not.toBeInTheDocument();
  });
});

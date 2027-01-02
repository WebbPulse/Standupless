/**
 * One project's page. Covers that it reads the project from the id alone,
 * that the overview shows the summary and the progress, that a status,
 * health, priority, member, icon and colour change is written in place, that the issues tab lists the project's issues, that
 * milestones are added, renamed, reordered, open their issues and convert
 * into a project of their own, and that
 * deleting is offered only to an admin and returns to the list. The updates
 * tab opens from `?tab=updates`, lists updates under their anchors, posts,
 * edits and deletes them, and a quiet live project nudges for one. The
 * overview's activity interleaves property changes with the updates. R
 * focuses the name and Cmd or Ctrl+Shift+Comma copies the project's address.
 * The issues, milestones, updates and team lists are read beside
 * the project read rather than after it.
 * On a phone the header keeps its actions to icons and the property chips
 * scroll in one line.
 */

import type { Editor } from '@tiptap/core';
import { ApiError } from '@webbpulse/api-client';
import { setPolledQueryData } from '@webbpulse/api-client/react';
import { projectsKey } from '../../lib/queryKeys';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import {
  afterEach,
  beforeAll,
  beforeEach,
  describe,
  expect,
  it,
  vi,
} from 'vitest';
import type { WorkspaceContextType } from '../../contexts/WorkspaceContextDefinition';
import type {
  MilestoneRead,
  ProjectActivityListRead,
  ProjectRead,
  ProjectUpdateListRead,
  ProjectUpdateRead,
  PulseFollowRead,
  TeamMemberRead,
  TeamRead,
  WorkspaceRead,
  WorkspaceRole,
} from '../../types/Api';
import ShortcutProvider from '../../components/shortcuts/ShortcutProvider';
import { projectPath } from '../../lib/paths';
import BoundKeys from '../../test/BoundKeys';
import { keysBound } from '../../test/shortcuts';
import ProjectDetail from './ProjectDetail';
import { teamConfigsFrom } from '../../test/teamConfigs';

const network = vi.hoisted(() => ({ offline: false }));

vi.mock('../../hooks/useOffline', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  useOffline: () => network.offline,
  useWritable: (permitted: boolean) => permitted && !network.offline,
}));

afterEach(() => {
  network.offline = false;
});

const getProject = vi.fn<() => Promise<ProjectRead | null>>();
const updateProject = vi.fn<(body: unknown) => Promise<ProjectRead>>();
const deleteProject = vi.fn<(id: string) => Promise<void>>();
const archiveProject = vi.fn<(id: string) => Promise<unknown>>();
const listProjects =
  vi.fn<() => Promise<{ projects: ProjectRead[]; next_cursor: null }>>();
const createProjectRelation = vi.fn<(body: unknown) => Promise<unknown>>();
const listIssues = vi.fn<(query: unknown) => Promise<unknown>>();
const listTeams = vi.fn<() => Promise<TeamRead[]>>();
const listMilestones = vi.fn<() => Promise<MilestoneRead[]>>();
const createMilestone = vi.fn<(body: unknown) => Promise<MilestoneRead>>();
const updateMilestone =
  vi.fn<(id: string, body: unknown) => Promise<MilestoneRead>>();
const deleteMilestone = vi.fn<(id: string) => Promise<void>>();
const convertMilestoneToProject =
  vi.fn<
    (id: string) => Promise<{ project: ProjectRead; moved_issue_ids: string[] }>
  >();
const listProjectUpdates =
  vi.fn<(query: unknown) => Promise<ProjectUpdateListRead>>();
const listProjectActivity =
  vi.fn<(query: unknown) => Promise<ProjectActivityListRead>>();
const createProjectUpdate =
  vi.fn<(body: unknown) => Promise<ProjectUpdateRead>>();
const updateProjectUpdate =
  vi.fn<(id: string, body: unknown) => Promise<ProjectUpdateRead>>();
const deleteProjectUpdate = vi.fn<(id: string) => Promise<void>>();
const listTeamMembers = vi.fn<() => Promise<TeamMemberRead[]>>();
const getFollow = vi.fn<() => Promise<PulseFollowRead>>();
const setFollow =
  vi.fn<
    (
      subject: string,
      id: string,
      following: boolean
    ) => Promise<PulseFollowRead>
  >();

vi.mock('../../api/views', async () => ({
  ...(await vi.importActual<typeof import('../../api/views')>(
    '../../api/views'
  )),
  listEntityReminders: () => Promise.resolve([]),
  setEntityReminder: vi.fn(),
  cancelEntityReminder: vi.fn(),
}));

vi.mock('../../api/pulse', () => ({
  getFollow: () => getFollow(),
  setFollow: (_w: string, subject: string, id: string, following: boolean) =>
    setFollow(subject, id, following),
}));

vi.mock('../../hooks/useAuth', () => ({
  useAuth: () => ({
    isAuthenticated: true,
    user: null,
    isLoading: false,
    isBusy: false,
    login: vi.fn(),
    logout: vi.fn(),
    checkAuthStatus: vi.fn(),
  }),
}));

vi.mock('../../api/projectStatuses', () => ({
  projectStatusesPath: (workspaceId: string) =>
    `/workspaces/${workspaceId}/project-statuses`,
  listProjectStatuses: () => Promise.resolve([]),
  createProjectStatus: vi.fn(),
  updateProjectStatus: vi.fn(),
  deleteProjectStatus: vi.fn(),
}));

vi.mock('../../api/projectLabels', () => ({
  projectLabelsPath: (workspaceId: string) =>
    `/workspaces/${workspaceId}/project-labels`,
  listProjectLabels: () => Promise.resolve([]),
  createProjectLabel: vi.fn(),
  updateProjectLabel: vi.fn(),
  deleteProjectLabel: vi.fn(),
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

vi.mock('../../api/planning', () => ({
  getProject: () => getProject(),
  updateProject: (_w: string, _id: string, body: unknown) =>
    updateProject(body),
  deleteProject: (_w: string, id: string) => deleteProject(id),
  archiveProject: (_w: string, id: string) => archiveProject(id),
  listProjects: () => listProjects(),
  createProjectRelation: (_w: string, _p: string, body: unknown) =>
    createProjectRelation(body),
  listProjectRelations: () => Promise.resolve([]),
  deleteProjectRelation: () => Promise.resolve(),
  listCycles: () => Promise.resolve({ cycles: [], next_cursor: null }),
  listMilestones: () => listMilestones(),
  createMilestone: (_w: string, _p: string, body: unknown) =>
    createMilestone(body),
  updateMilestone: (_w: string, _p: string, id: string, body: unknown) =>
    updateMilestone(id, body),
  deleteMilestone: (_w: string, _p: string, id: string) => deleteMilestone(id),
  convertMilestoneToProject: (_w: string, _p: string, id: string) =>
    convertMilestoneToProject(id),
  listProjectUpdates: (_w: string, _p: string, query: unknown) =>
    listProjectUpdates(query),
  listProjectActivity: (_w: string, _p: string, query: unknown) =>
    listProjectActivity(query),
  getProjectHistory: () =>
    Promise.resolve({
      project_id: 'prj-1',
      start_date: null,
      target_date: null,
      today: '2026-03-01',
      measure: 'issues',
      recorded_since: null,
      days: [],
      projection: null,
    }),
  createProjectUpdate: (_w: string, _p: string, body: unknown) =>
    createProjectUpdate(body),
  updateProjectUpdate: (_w: string, _p: string, id: string, body: unknown) =>
    updateProjectUpdate(id, body),
  deleteProjectUpdate: (_w: string, _p: string, id: string) =>
    deleteProjectUpdate(id),
}));

vi.mock('../../api/initiatives', () => ({
  listInitiatives: () =>
    Promise.resolve({
      initiatives: [
        {
          initiative_id: 'ini-1',
          workspace_id: 'ws-1',
          name: 'Grow',
          description: null,
          owner_id: null,
          status: 'active',
          health: null,
          target_date: null,
          project_ids: [],
          project_count: 0,
          counts: { todo: 0, in_progress: 0, done: 0, cancelled: 0, total: 0 },
          points: { todo: 0, in_progress: 0, done: 0, cancelled: 0, total: 0 },
          project_health: { on_track: 0, at_risk: 0, off_track: 0, none: 0 },
          last_update_at: null,
          update_interval_days: 7,
          update_interval_inherited: true,
          next_update_due_at: null,
          update_due_state: null,
          created_by: 'user-1',
          created_at: '2026-10-01T00:00:00Z',
          updated_at: '2026-10-01T00:00:00Z',
        },
      ],
      next_cursor: null,
    }),
}));

vi.mock('../../api/teams', () => ({
  listTeamConfigs: () =>
    teamConfigsFrom(['team-1'], {
      members: () => listTeamMembers(),
    }),
  listTeams: () => listTeams(),
  listStatuses: () => Promise.resolve([]),
  listLabels: () => Promise.resolve([]),
  listTeamMembers: () => listTeamMembers(),
}));

vi.mock('../../api/issues', async () => {
  const actual =
    await vi.importActual<typeof import('../../api/issues')>(
      '../../api/issues'
    );
  return {
    ...actual,
    listIssues: (_w: string, query: unknown) => listIssues(query),
    appendIssues: (held: unknown) => held,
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

/** The team the project belongs to. */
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

/** The project the page reads. */
const launch: ProjectRead = {
  project_id: 'prj-1',
  workspace_id: 'ws-1',
  team_id: 'team-1',
  team_ids: ['team-1'],
  lead_id: null,
  start_date: null,
  name: 'Launch',
  description: 'Getting it out',
  target_date: '2026-10-01',
  status: 'in_progress',
  icon: null,
  color: null,
  health: null,
  priority: 'none',
  member_ids: [],
  counts: { todo: 1, in_progress: 1, done: 2, cancelled: 0, total: 4 },
  created_by: 'user-1',
  created_at: '2026-09-18T00:00:00Z',
  updated_at: '2026-09-18T00:00:00Z',
};

/** Builds a milestone of the project. */
const milestone = (
  id: string,
  name: string,
  sortOrder: string
): MilestoneRead => ({
  milestone_id: id,
  workspace_id: 'ws-1',
  project_id: 'prj-1',
  name,
  description: null,
  target_date: null,
  sort_order: sortOrder,
  counts: { todo: 1, in_progress: 0, done: 1, cancelled: 0, total: 2 },
  created_by: 'user-1',
  created_at: '2026-09-18T00:00:00Z',
  updated_at: '2026-09-18T00:00:00Z',
});

/** Builds an update of the project. */
const projectUpdate = (
  id: string,
  body: string,
  overrides: Partial<ProjectUpdateRead> = {}
): ProjectUpdateRead => ({
  update_id: id,
  project_id: 'prj-1',
  workspace_id: 'ws-1',
  body,
  health: 'on_track',
  author_id: 'user-1',
  created_at: '2026-09-25T00:00:00Z',
  updated_at: '2026-09-25T00:00:00Z',
  edited_at: null,
  can_edit: true,
  ...overrides,
});

/** The person who writes the updates. */
const ada: TeamMemberRead = {
  user_id: 'user-1',
  email: 'ada@example.com',
  display_name: 'Ada Lovelace',
  role: 'admin',
  added_at: '2026-09-17T00:00:00Z',
};

/** The update composer's surface once the lazy editor has arrived. */
const findComposer = async (): Promise<HTMLElement> =>
  screen.findByRole(
    'textbox',
    { name: 'Write a project update' },
    { timeout: 10_000 }
  );

/** Types into a rich editor surface through its Tiptap instance. */
const typeInto = (surface: HTMLElement, text: string): void => {
  act(() => {
    (surface as HTMLElement & { editor: Editor }).editor.commands.setContent(
      text
    );
  });
};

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

const renderPage = (entry = '/w/mine/projects/prj-1') =>
  render(
    <MemoryRouter initialEntries={[entry]}>
      <Routes>
        <Route path="/w/:slug/projects/:id" element={<ProjectDetail />} />
        <Route path="/w/:slug/projects" element={<p>projects list</p>} />
      </Routes>
    </MemoryRouter>
  );

describe('ProjectDetail', () => {
  beforeAll(async () => {
    await import('../../components/editor/RichMarkdownEditor');
  }, 60_000);

  beforeEach(() => {
    vi.clearAllMocks();
    useWorkspaceMock.mockReturnValue(resolved('admin'));
    listTeams.mockResolvedValue([engine]);
    getProject.mockResolvedValue(launch);
    listProjects.mockResolvedValue({ projects: [], next_cursor: null });
    listIssues.mockResolvedValue({ issues: [], next_cursor: null });
    listMilestones.mockResolvedValue([]);
    listProjectUpdates.mockResolvedValue({ updates: [], next_cursor: null });
    listProjectActivity.mockResolvedValue({ activity: [], next_cursor: null });
    listTeamMembers.mockResolvedValue([ada]);
    getFollow.mockResolvedValue({ following: true, explicit: false });
  });

  it('unfollows the project in Pulse', async () => {
    const user = userEvent.setup();
    setFollow.mockResolvedValue({ following: false, explicit: true });
    renderPage();

    const button = await screen.findByRole('button', { name: 'Following' });
    expect(button).toHaveAttribute('aria-pressed', 'true');
    await user.click(button);

    expect(setFollow).toHaveBeenCalledWith('project', 'prj-1', false);
    expect(
      await screen.findByRole('button', { name: 'Follow' })
    ).toHaveAttribute('aria-pressed', 'false');
  });

  it('reads the project lists while the project read is still in flight', async () => {
    getProject.mockReturnValue(new Promise(() => undefined));
    renderPage();

    await waitFor(() => {
      expect(listIssues).toHaveBeenCalled();
    });
    expect(listIssues).toHaveBeenCalledWith(
      expect.objectContaining({ project_id: 'prj-1' })
    );
    expect(listMilestones).toHaveBeenCalled();
    expect(listProjectUpdates).toHaveBeenCalled();
  });

  it('paints the project from its list row while its own read is in flight', async () => {
    getProject.mockReturnValue(new Promise(() => undefined));
    listProjects.mockResolvedValue({ projects: [launch], next_cursor: null });
    setPolledQueryData(projectsKey('ws-1', '', ''), [launch]);
    renderPage();

    expect(await screen.findByText('Getting it out')).toBeInTheDocument();
    expect(getProject).toHaveBeenCalled();
    await waitFor(() => {
      expect(listTeamMembers).toHaveBeenCalled();
    });
  });

  it('waits on its own read for a project the list does not hold', async () => {
    getProject.mockReturnValue(new Promise(() => undefined));
    renderPage();

    await waitFor(() => {
      expect(getProject).toHaveBeenCalled();
    });
    await act(() => Promise.resolve());
    expect(screen.queryByText('Getting it out')).not.toBeInTheDocument();
  });

  it('reads no project list until a dependency picker opens', async () => {
    const user = userEvent.setup();
    renderPage();

    const row = await screen.findByRole('group', { name: 'Properties' });
    await waitFor(() => {
      expect(listProjectUpdates).toHaveBeenCalled();
    });
    expect(listProjects).not.toHaveBeenCalled();

    await user.click(
      within(row).getByRole('button', { name: 'Blocking: Blocking' })
    );
    await waitFor(() => {
      expect(listProjects).toHaveBeenCalledTimes(1);
    });
  });

  it('shows the overview from the id alone', async () => {
    renderPage();

    expect(await screen.findByText('Getting it out')).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'Overview' })).toHaveAttribute(
      'aria-selected',
      'true'
    );
    expect(
      screen.getAllByRole('link', { name: 'Projects' })[0]
    ).toHaveAttribute('href', '/w/mine/projects');
    expect(screen.getByText('Scope')).toBeInTheDocument();
    expect(screen.getByText('Completed')).toBeInTheDocument();
  });

  it('puts the properties in a chip row under the name', async () => {
    renderPage();

    const row = await screen.findByRole('group', { name: 'Properties' });
    expect(
      within(row).getByRole('button', { name: /^Status: / })
    ).toBeInTheDocument();
    expect(
      within(row).getByRole('button', { name: /^Lead: / })
    ).toBeInTheDocument();
    expect(
      within(row).getByRole('button', { name: /^Start date: / })
    ).toBeInTheDocument();
    expect(
      within(row).getByRole('button', { name: /^Target date: / })
    ).toBeInTheDocument();
    expect(
      within(row).getByRole('button', { name: 'Health: No updates' })
    ).toBeInTheDocument();
    expect(
      within(row).getByRole('button', { name: /^Priority: / })
    ).toBeInTheDocument();
    expect(
      within(row).getByRole('button', { name: 'Members: Members' })
    ).toBeInTheDocument();
  });

  it('writes a health change in place', async () => {
    const user = userEvent.setup();
    updateProject.mockResolvedValue({ ...launch, health: 'at_risk' });
    renderPage();

    const row = await screen.findByRole('group', { name: 'Properties' });
    await user.click(
      within(row).getByRole('button', { name: 'Health: No updates' })
    );
    await user.click(await screen.findByRole('option', { name: /At risk/ }));

    await waitFor(() => {
      expect(updateProject).toHaveBeenCalledWith({ health: 'at_risk' });
    });
  });

  it('marks the project as blocked by another from the properties row', async () => {
    const user = userEvent.setup();
    const foundation: ProjectRead = {
      ...launch,
      project_id: 'prj-2',
      name: 'Foundation',
    };
    listProjects.mockResolvedValue({
      projects: [launch, foundation],
      next_cursor: null,
    });
    createProjectRelation.mockResolvedValue({
      relation_id: 'rel-1',
      type: 'blocked_by',
      project_id: 'prj-1',
      target_project_id: 'prj-2',
      created_by: 'user-1',
      created_at: '2026-10-23T00:00:00Z',
    });
    renderPage();

    const row = await screen.findByRole('group', { name: 'Properties' });
    await user.click(
      within(row).getByRole('button', { name: 'Blocked by: Blocked by' })
    );
    await user.click(await screen.findByRole('option', { name: /Foundation/ }));

    await waitFor(() => {
      expect(createProjectRelation).toHaveBeenCalledWith({
        type: 'blocked_by',
        target_project_id: 'prj-2',
      });
    });
    expect(
      within(row).getByRole('button', {
        name: 'Blocked by: Blocked by Foundation',
      })
    ).toBeInTheDocument();
  });

  it('puts the project in an initiative from the properties row', async () => {
    const user = userEvent.setup();
    updateProject.mockResolvedValue({
      ...launch,
      initiative_id: 'ini-1',
      initiative_ids: ['ini-1'],
    });
    renderPage();

    const row = await screen.findByRole('group', { name: 'Properties' });
    await user.click(
      within(row).getByRole('button', { name: 'Initiatives: Initiatives' })
    );
    await user.click(await screen.findByRole('option', { name: /Grow/ }));

    await waitFor(() => {
      expect(updateProject).toHaveBeenCalledWith({ initiative_ids: ['ini-1'] });
    });
  });

  it('keeps an initiative it cannot name when taking the project out of another', async () => {
    const user = userEvent.setup();
    getProject.mockResolvedValue({
      ...launch,
      initiative_id: 'ini-1',
      initiative_ids: ['ini-1', 'ini-hidden'],
    });
    updateProject.mockResolvedValue({
      ...launch,
      initiative_id: 'ini-hidden',
      initiative_ids: ['ini-hidden'],
    });
    renderPage();

    const row = await screen.findByRole('group', { name: 'Properties' });
    await user.click(
      within(row).getByRole('button', { name: 'Initiatives: 2 initiatives' })
    );
    await user.click(await screen.findByRole('option', { name: /Grow/ }));

    await waitFor(() => {
      expect(updateProject).toHaveBeenCalledWith({
        initiative_ids: ['ini-hidden'],
      });
    });
  });

  it('writes a priority change in place', async () => {
    const user = userEvent.setup();
    updateProject.mockResolvedValue({ ...launch, priority: 'high' });
    renderPage();

    const row = await screen.findByRole('group', { name: 'Properties' });
    await user.click(within(row).getByRole('button', { name: /^Priority: / }));
    await user.click(await screen.findByRole('option', { name: /High/ }));

    await waitFor(() => {
      expect(updateProject).toHaveBeenCalledWith({ priority: 'high' });
    });
  });

  it('picks an icon and a colour from the project mark', async () => {
    const user = userEvent.setup();
    updateProject.mockImplementation((body) =>
      Promise.resolve({ ...launch, ...(body as Partial<ProjectRead>) })
    );
    renderPage();

    await screen.findByText('Getting it out');
    await user.click(screen.getByRole('button', { name: 'Icon and colour' }));
    await user.click(await screen.findByRole('radio', { name: 'Icon rocket' }));

    await waitFor(() => {
      expect(updateProject).toHaveBeenCalledWith({ icon: 'rocket' });
    });
    await user.click(
      await screen.findByRole('radio', { name: 'Colour #ef4444' })
    );

    await waitFor(() => {
      expect(updateProject).toHaveBeenCalledWith({ color: '#ef4444' });
    });
  });

  it('reports a project it cannot read', async () => {
    getProject.mockResolvedValue(null);
    renderPage();

    expect(
      await screen.findByText(/That project does not exist/)
    ).toBeInTheDocument();
  });

  it('offers a retry when the project could not be read', async () => {
    const user = userEvent.setup();
    getProject.mockRejectedValue(new Error('Network down'));
    renderPage();

    const retry = await screen.findByRole('button', { name: 'Retry' });
    expect(screen.getByRole('alert')).toHaveTextContent(
      'Could not load this project.'
    );
    expect(
      screen.queryByText(/That project does not exist/)
    ).not.toBeInTheDocument();

    getProject.mockResolvedValue(launch);
    await user.click(retry);

    expect(await screen.findByText('Getting it out')).toBeInTheDocument();
  });

  it('offers a retry instead of an endless skeleton when the teams fail', async () => {
    const user = userEvent.setup();
    listTeams.mockRejectedValue(new Error('Network down'));
    renderPage();

    const retry = await screen.findByRole('button', { name: 'Retry' });
    expect(screen.getByRole('alert')).toHaveTextContent(
      'Could not load the teams.'
    );
    expect(screen.queryByLabelText('Loading project')).not.toBeInTheDocument();

    listTeams.mockResolvedValue([engine]);
    await user.click(retry);

    expect(await screen.findByText('Getting it out')).toBeInTheDocument();
  });

  it('reports a project the server answers 404 for as not found', async () => {
    getProject.mockRejectedValue(
      new ApiError({
        status: 404,
        statusText: 'Not Found',
        body: { message: 'Project not found.' },
        url: '/api/workspaces/ws-1/projects/prj-1',
        method: 'GET',
      })
    );
    renderPage();

    expect(
      await screen.findByText(/That project does not exist/)
    ).toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Retry' })
    ).not.toBeInTheDocument();
  });

  it('writes a status change in place', async () => {
    const user = userEvent.setup();
    updateProject.mockResolvedValue({ ...launch, status: 'completed' });
    renderPage();

    await screen.findByText('Getting it out');
    const [status] = screen.getAllByRole('button', {
      name: /^Status: /,
    });
    if (status === undefined) throw new Error('no status control');
    await user.click(status);
    await user.click(await screen.findByRole('option', { name: /Completed/ }));
    expect(updateProject).not.toHaveBeenCalled();
    await user.click(
      await screen.findByRole('button', { name: 'Complete project' })
    );

    await waitFor(() => {
      expect(updateProject).toHaveBeenCalledWith({
        status: 'completed',
        open_issues: { action: 'keep' },
      });
    });
  });

  it('writes a status that leaves the project open straight away', async () => {
    const user = userEvent.setup();
    updateProject.mockResolvedValue({ ...launch, status: 'paused' });
    renderPage();

    await screen.findByText('Getting it out');
    const [status] = screen.getAllByRole('button', {
      name: /^Status: /,
    });
    if (status === undefined) throw new Error('no status control');
    await user.click(status);
    await user.click(await screen.findByRole('option', { name: /Paused/ }));

    await waitFor(() => {
      expect(updateProject).toHaveBeenCalledWith({ status: 'paused' });
    });
  });

  it('lists the project issues on the issues tab', async () => {
    renderPage('/w/mine/projects/prj-1?tab=issues');

    await waitFor(() => {
      expect(listIssues).toHaveBeenCalledWith(
        expect.objectContaining({ project_id: 'prj-1' })
      );
    });
    expect(screen.getByRole('tab', { name: /^Issues/ })).toHaveAttribute(
      'aria-selected',
      'true'
    );
  });

  it('shows each milestone with its progress', async () => {
    listMilestones.mockResolvedValue([
      milestone('ms-2', 'Beta', 'X'),
      milestone('ms-1', 'Alpha', 'V'),
    ]);
    renderPage();

    const list = await screen.findByRole('list', { name: 'Milestones' });
    const rows = within(list).getAllByRole('listitem');
    expect(rows.map((row) => row.getAttribute('aria-label'))).toEqual([
      'Alpha',
      'Beta',
    ]);
    expect(within(list).getAllByText('50% of 2')).toHaveLength(2);
  });

  it('adds a milestone typed into the list', async () => {
    const user = userEvent.setup();
    createMilestone.mockResolvedValue(milestone('ms-1', 'Alpha', 'V'));
    renderPage();

    await screen.findByText('Getting it out');
    await user.click(screen.getByRole('button', { name: 'Add milestone' }));
    await user.type(
      screen.getByRole('textbox', { name: 'New milestone name' }),
      'Alpha{Enter}'
    );

    await waitFor(() => {
      expect(createMilestone).toHaveBeenCalledWith({ name: 'Alpha' });
    });
  });

  it('moves a milestone up between its neighbours', async () => {
    const user = userEvent.setup();
    listMilestones.mockResolvedValue([
      milestone('ms-1', 'Alpha', 'V'),
      milestone('ms-2', 'Beta', 'X'),
    ]);
    updateMilestone.mockResolvedValue(milestone('ms-2', 'Beta', 'U'));
    renderPage();

    await screen.findByRole('list', { name: 'Milestones' });
    await user.click(screen.getByRole('button', { name: 'Beta actions' }));
    await user.click(await screen.findByRole('menuitem', { name: 'Move up' }));

    await waitFor(() => {
      expect(updateMilestone).toHaveBeenCalledWith('ms-2', {
        sort_order: expect.any(String) as string,
      });
    });
    const call = updateMilestone.mock.calls[0];
    const key = (call?.[1] as { sort_order: string }).sort_order;
    expect(key < 'V').toBe(true);
  });

  it('opens the issues of one milestone', async () => {
    const user = userEvent.setup();
    listMilestones.mockResolvedValue([milestone('ms-1', 'Alpha', 'V')]);
    renderPage();

    await user.click(
      await screen.findByRole('button', { name: /^Alpha issues/ })
    );

    await waitFor(() => {
      expect(listIssues).toHaveBeenCalledWith(
        expect.objectContaining({
          project_id: 'prj-1',
          project_milestone_id: ['ms-1'],
        })
      );
    });
    expect(screen.getByRole('tab', { name: /^Issues/ })).toHaveAttribute(
      'aria-selected',
      'true'
    );
  });

  it('converts a milestone into a project after naming its issue count', async () => {
    const user = userEvent.setup();
    listMilestones.mockResolvedValue([milestone('ms-1', 'Alpha', 'V')]);
    convertMilestoneToProject.mockResolvedValue({
      project: { ...launch, project_id: 'prj-2', name: 'Alpha' },
      moved_issue_ids: ['iss-1', 'iss-2'],
    });
    renderPage();

    await screen.findByRole('list', { name: 'Milestones' });
    await user.click(screen.getByRole('button', { name: 'Alpha actions' }));
    await user.click(
      await screen.findByRole('menuitem', { name: 'Convert to project' })
    );

    const dialog = await screen.findByRole('dialog');
    expect(
      within(dialog).getByText(/Its 2 issues move into the new project/)
    ).toBeInTheDocument();
    await user.click(
      within(dialog).getByRole('button', { name: 'Convert to project' })
    );

    await waitFor(() => {
      expect(convertMilestoneToProject).toHaveBeenCalledWith('ms-1');
    });
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
  });

  it('deletes the project and returns to the list', async () => {
    const user = userEvent.setup();
    deleteProject.mockResolvedValue(undefined);
    renderPage();

    await screen.findByText('Getting it out');
    await user.click(screen.getByRole('button', { name: 'Project actions' }));
    await user.click(
      await screen.findByRole('menuitem', { name: 'Delete project' })
    );
    const dialog = await screen.findByRole('dialog');
    await user.click(
      within(dialog).getByRole('button', { name: 'Delete project' })
    );

    await waitFor(() => {
      expect(deleteProject).toHaveBeenCalledWith('prj-1');
    });
    expect(await screen.findByText('projects list')).toBeInTheDocument();
  });

  it('does not offer deleting to a role that is not an admin', async () => {
    const user = userEvent.setup();
    useWorkspaceMock.mockReturnValue(resolved('member'));
    listTeams.mockResolvedValue([{ ...engine, role: 'member' }]);
    renderPage();

    await screen.findByText('Getting it out');
    await user.click(screen.getByRole('button', { name: 'Project actions' }));
    expect(
      await screen.findByRole('menuitem', { name: 'Archive project' })
    ).toBeInTheDocument();
    expect(
      screen.queryByRole('menuitem', { name: 'Delete project' })
    ).toBeNull();
  });

  it('opens the reminder dialog from its actions menu', async () => {
    const user = userEvent.setup();
    renderPage();

    await screen.findByText('Getting it out');
    await user.click(screen.getByRole('button', { name: 'Project actions' }));
    await user.click(
      await screen.findByRole('menuitem', { name: 'Remind me…' })
    );

    expect(
      await screen.findByText(
        'Launch comes back to your inbox at the time you pick.'
      )
    ).toBeInTheDocument();
  });

  it('archives the project from its actions menu', async () => {
    const user = userEvent.setup();
    archiveProject.mockResolvedValue({});
    renderPage();

    await screen.findByText('Getting it out');
    await user.click(screen.getByRole('button', { name: 'Project actions' }));
    await user.click(
      await screen.findByRole('menuitem', { name: 'Archive project' })
    );

    await waitFor(() => {
      expect(archiveProject).toHaveBeenCalledWith('prj-1');
    });
  });

  it('opens the updates tab from the address and lists each update', async () => {
    listProjectUpdates.mockResolvedValue({
      updates: [
        projectUpdate('upd-2', 'Slipping a week', {
          health: 'at_risk',
          edited_at: '2026-09-25T01:00:00Z',
          can_edit: false,
        }),
        projectUpdate('upd-1', 'Kicked off'),
      ],
      next_cursor: 'next',
    });
    const { container } = renderPage('/w/mine/projects/prj-1?tab=updates');

    expect(await screen.findByText('Slipping a week')).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'Updates' })).toHaveAttribute(
      'aria-selected',
      'true'
    );
    const newest = container.querySelector('#update-upd-2');
    expect(newest).not.toBeNull();
    expect(within(newest as HTMLElement).getByText('At risk')).toBeVisible();
    expect(within(newest as HTMLElement).getByText('(edited)')).toBeVisible();
    await waitFor(() => {
      expect(
        within(newest as HTMLElement).getByText('Ada Lovelace')
      ).toBeVisible();
    });
    expect(container.querySelector('#update-upd-1')).not.toBeNull();
    expect(listProjectUpdates).toHaveBeenCalledWith({ limit: 20 });
    expect(screen.getByRole('button', { name: 'Load more' })).toBeVisible();
  });

  it('posts an update with the health it calls', async () => {
    const user = userEvent.setup();
    createProjectUpdate.mockResolvedValue(projectUpdate('upd-3', 'Beta out'));
    renderPage('/w/mine/projects/prj-1?tab=updates');

    await user.click(
      await screen.findByRole('button', { name: /Write a project update/ })
    );
    const surface = await findComposer();
    typeInto(surface, 'Beta out');
    await user.click(screen.getByRole('radio', { name: /At risk/ }));
    await user.click(screen.getByRole('button', { name: /^Post update/ }));

    await waitFor(() => {
      expect(createProjectUpdate).toHaveBeenCalledWith({
        body: 'Beta out',
        health: 'at_risk',
        hide_details: false,
      });
    });
    await waitFor(() => {
      expect(getProject.mock.calls.length).toBeGreaterThan(1);
    });
  });

  it('edits and deletes an update the reader may change', async () => {
    const user = userEvent.setup();
    listProjectUpdates.mockResolvedValue({
      updates: [projectUpdate('upd-1', 'Kicked off')],
      next_cursor: null,
    });
    updateProjectUpdate.mockResolvedValue(
      projectUpdate('upd-1', 'Kicked off', { health: 'off_track' })
    );
    deleteProjectUpdate.mockResolvedValue(undefined);
    renderPage('/w/mine/projects/prj-1?tab=updates');

    await screen.findByText('Kicked off');
    await user.click(screen.getByRole('button', { name: 'Update actions' }));
    await user.click(await screen.findByRole('menuitem', { name: /Edit/ }));
    await screen.findByRole(
      'textbox',
      { name: 'Edit update' },
      { timeout: 10_000 }
    );
    await user.click(screen.getByRole('radio', { name: /Off track/ }));
    await user.click(screen.getByRole('button', { name: /^Save/ }));
    await waitFor(() => {
      expect(updateProjectUpdate).toHaveBeenCalledWith('upd-1', {
        body: 'Kicked off',
        health: 'off_track',
      });
    });

    await user.click(screen.getByRole('button', { name: 'Update actions' }));
    await user.click(await screen.findByRole('menuitem', { name: /Delete/ }));
    await user.click(
      await screen.findByRole('button', { name: 'Delete update' })
    );
    await waitFor(() => {
      expect(deleteProjectUpdate).toHaveBeenCalledWith('upd-1');
    });
  });

  it('offers only a link on an update the reader may not change', async () => {
    const user = userEvent.setup();
    listProjectUpdates.mockResolvedValue({
      updates: [projectUpdate('upd-1', 'Kicked off', { can_edit: false })],
      next_cursor: null,
    });
    renderPage('/w/mine/projects/prj-1?tab=updates');

    await screen.findByText('Kicked off');
    await user.click(screen.getByRole('button', { name: 'Update actions' }));
    expect(
      await screen.findByRole('menuitem', { name: /Copy link/ })
    ).toBeVisible();
    expect(screen.queryByRole('menuitem', { name: /Edit/ })).toBeNull();
    expect(screen.queryByRole('menuitem', { name: /Delete/ })).toBeNull();
  });

  it('nudges a live project with no updates toward the composer', async () => {
    const user = userEvent.setup();
    renderPage();

    const nudge = await screen.findByText('No updates yet');
    await user.click(
      within(nudge.closest('[role="status"]') as HTMLElement).getByRole(
        'button',
        { name: 'Write update' }
      )
    );

    expect(screen.getByRole('tab', { name: 'Updates' })).toHaveAttribute(
      'aria-selected',
      'true'
    );
    expect(await findComposer()).toBeInTheDocument();
  });

  it('does not nudge a project with a recent update', async () => {
    getProject.mockResolvedValue({
      ...launch,
      last_update_at: new Date().toISOString(),
    });
    renderPage();

    await screen.findByText('Getting it out');
    expect(screen.queryByText('No updates yet')).toBeNull();
    expect(screen.queryByText('No update in 2 weeks')).toBeNull();
  });

  it('shows the project activity on the overview beside the updates', async () => {
    const user = userEvent.setup();
    listProjectUpdates.mockResolvedValue({
      updates: [
        projectUpdate('upd-1', 'Kicked off', {
          created_at: '2026-09-26T00:00:00Z',
        }),
      ],
      next_cursor: null,
    });
    listProjectActivity.mockResolvedValue({
      activity: [
        {
          activity_id: 'act-2',
          project_id: 'prj-1',
          actor_id: 'user-1',
          kind: 'field_changed',
          field: 'status',
          from: 'backlog',
          to: 'in_progress',
          milestone_id: null,
          created_at: '2026-09-27T00:00:00Z',
        },
        {
          activity_id: 'act-1',
          project_id: 'prj-1',
          actor_id: 'user-1',
          kind: 'created',
          field: null,
          from: null,
          to: null,
          milestone_id: null,
          created_at: '2026-09-20T00:00:00Z',
        },
      ],
      next_cursor: null,
    });
    renderPage();

    const section = (
      await screen.findByRole('heading', { name: 'Activity' })
    ).closest('section') as HTMLElement;
    const rows = await waitFor(() => {
      const items = within(section).getAllByRole('listitem');
      expect(items).toHaveLength(3);
      return items;
    });
    expect(rows[0]).toHaveTextContent(/changed the status from/);
    expect(rows[1]).toHaveTextContent(/posted an update/);
    expect(rows[2]).toHaveTextContent(/created the project/);
    expect(listProjectActivity).toHaveBeenCalledWith({ limit: 20 });

    await user.click(
      within(section).getByRole('button', { name: 'posted an update' })
    );
    expect(screen.getByRole('tab', { name: 'Updates' })).toHaveAttribute(
      'aria-selected',
      'true'
    );
  });

  it('shows the latest update in the progress panel', async () => {
    const user = userEvent.setup();
    listProjectUpdates.mockResolvedValue({
      updates: [projectUpdate('upd-1', 'Kicked off')],
      next_cursor: null,
    });
    renderPage();

    const panel = await screen.findByRole('complementary', {
      name: 'Project progress',
    });
    expect(await within(panel).findByText('Kicked off')).toBeVisible();
    await user.click(
      within(panel).getByRole('button', { name: 'See all updates' })
    );
    expect(screen.getByRole('tab', { name: 'Updates' })).toHaveAttribute(
      'aria-selected',
      'true'
    );
  });

  describe('overview', () => {
    /** The overview surface once the lazy editor has arrived. */
    const findOverview = (): Promise<HTMLElement> =>
      screen.findByRole(
        'textbox',
        { name: 'Description' },
        { timeout: 10_000 }
      );

    it('edits a plain text description in the rich editor with block grips, saving nothing unchanged', async () => {
      getProject.mockResolvedValue({
        ...launch,
        description: 'Getting it out\n\nThen tidying up',
        body_version: 'v1',
      });
      renderPage();

      const surface = await findOverview();
      expect(surface).toHaveTextContent('Getting it out');
      expect(surface).toHaveTextContent('Then tidying up');
      expect(surface.closest('[data-block-handles]')).not.toBeNull();
      act(() => {
        surface.focus();
        surface.blur();
      });

      expect(updateProject).not.toHaveBeenCalled();
    });

    it('saves an edit against the version it read', async () => {
      getProject.mockResolvedValue({ ...launch, body_version: 'v1' });
      updateProject.mockResolvedValue({
        ...launch,
        description: 'Ship it',
        body_version: 'v2',
      });
      renderPage();

      typeInto(await findOverview(), 'Ship it');

      await waitFor(
        () => {
          expect(updateProject).toHaveBeenCalledWith({
            description: 'Ship it',
            base_body_version: 'v1',
          });
        },
        { timeout: 5_000 }
      );
      expect(updateProject).toHaveBeenCalledTimes(1);
    });

    it('offers the conflict choices when someone else saved first, and keeps mine on request', async () => {
      const user = userEvent.setup();
      getProject.mockResolvedValue({ ...launch, body_version: 'v1' });
      updateProject
        .mockRejectedValueOnce(
          new ApiError({
            status: 409,
            statusText: 'Conflict',
            body: {
              success: false,
              error_code: 'BODY_CHANGED',
              message: 'Someone else edited this since you opened it',
              details: { body: 'Theirs', body_version: 'v9' },
            },
            url: '/api/workspaces/ws-1/projects/prj-1',
            method: 'PATCH',
          })
        )
        .mockResolvedValue({
          ...launch,
          description: 'Mine',
          body_version: 'v10',
        });
      renderPage();

      typeInto(await findOverview(), 'Mine');

      expect(
        await screen.findByText(
          'Someone else edited this. Your changes are not saved yet.',
          undefined,
          { timeout: 5_000 }
        )
      ).toBeInTheDocument();
      await user.click(screen.getByRole('button', { name: 'Keep mine' }));

      await waitFor(() => {
        expect(updateProject).toHaveBeenLastCalledWith({
          description: 'Mine',
          base_body_version: 'v9',
        });
      });
      expect(
        screen.queryByText(
          'Someone else edited this. Your changes are not saved yet.'
        )
      ).not.toBeInTheDocument();
    });
  });

  describe('keyboard', () => {
    /** Renders the page inside a shortcut registry, as the workspace shell does. */
    const renderWithKeys = (entry = '/w/mine/projects/prj-1') =>
      render(
        <ShortcutProvider>
          <BoundKeys />
          <MemoryRouter initialEntries={[entry]}>
            <Routes>
              <Route path="/w/:slug/projects/:id" element={<ProjectDetail />} />
            </Routes>
          </MemoryRouter>
        </ShortcutProvider>
      );

    /** Dispatches one key the way the shortcut layer listens for it. */
    const press = (key: string, init: KeyboardEventInit = {}) => {
      act(() => {
        document.body.dispatchEvent(
          new KeyboardEvent('keydown', { key, bubbles: true, ...init })
        );
      });
    };

    it('focuses and selects the name on R', async () => {
      renderWithKeys();
      const name = await screen.findByRole<HTMLInputElement>('textbox', {
        name: 'Project name',
      });
      await keysBound('r');

      press('r');

      expect(name).toHaveFocus();
      expect(name.selectionStart).toBe(0);
      expect(name.selectionEnd).toBe('Launch'.length);
    });

    it('leaves R to the field being typed in', async () => {
      const user = userEvent.setup();
      renderWithKeys();
      const name = await screen.findByRole('textbox', {
        name: 'Project name',
      });
      const description = await screen.findByRole(
        'textbox',
        { name: 'Description' },
        { timeout: 10_000 }
      );
      await keysBound('r');

      act(() => {
        description.focus();
      });
      await user.keyboard('r');

      expect(description).toHaveFocus();
      expect(name).not.toHaveFocus();
    });

    it('does not bind R for a viewer who cannot rename', async () => {
      useWorkspaceMock.mockReturnValue(resolved('guest'));
      const outsider: TeamRead = { ...engine };
      delete outsider.role;
      listTeams.mockResolvedValue([outsider]);
      renderWithKeys();
      await screen.findByRole('textbox', { name: 'Project name' });
      await keysBound('mod+shift+,');

      expect(
        screen.getByTestId('bound-keys').getAttribute('data-keys')?.split('|')
      ).not.toContain('r');
    });

    it('copies the project URL on Cmd or Ctrl+Shift+,', async () => {
      const writeText = vi.fn(() => Promise.resolve());
      Object.defineProperty(globalThis.navigator, 'clipboard', {
        value: { writeText },
        configurable: true,
      });
      renderWithKeys();
      await screen.findByRole('group', { name: 'Properties' });
      await keysBound('mod+shift+,');

      press('<', { ctrlKey: true, shiftKey: true, code: 'Comma' });

      expect(writeText).toHaveBeenCalledWith(
        `${globalThis.location.origin}${projectPath('mine', launch)}`
      );
    });
  });
});

describe('ProjectDetail offline', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    useWorkspaceMock.mockReturnValue(resolved('admin'));
    listTeams.mockResolvedValue([engine]);
    getProject.mockResolvedValue(launch);
    listProjects.mockResolvedValue({ projects: [], next_cursor: null });
    listIssues.mockResolvedValue({ issues: [], next_cursor: null });
    listMilestones.mockResolvedValue([]);
    listProjectUpdates.mockResolvedValue({ updates: [], next_cursor: null });
    listProjectActivity.mockResolvedValue({ activity: [], next_cursor: null });
    listTeamMembers.mockResolvedValue([ada]);
    getFollow.mockResolvedValue({ following: true, explicit: false });
  });

  it('holds the properties back while offline', async () => {
    network.offline = true;
    renderPage();

    const row = await screen.findByRole('group', { name: 'Properties' });
    expect(
      within(row).getByRole('button', { name: /^Priority: / })
    ).toBeDisabled();
  });
});

describe('ProjectDetail on a phone', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    useWorkspaceMock.mockReturnValue(resolved('admin'));
    listTeams.mockResolvedValue([engine]);
    getProject.mockResolvedValue({
      ...launch,
      update_due_state: 'overdue',
    });
    listProjects.mockResolvedValue({ projects: [], next_cursor: null });
    listIssues.mockResolvedValue({ issues: [], next_cursor: null });
    listMilestones.mockResolvedValue([]);
    listProjectUpdates.mockResolvedValue({ updates: [], next_cursor: null });
    listProjectActivity.mockResolvedValue({ activity: [], next_cursor: null });
    listTeamMembers.mockResolvedValue([ada]);
    getFollow.mockResolvedValue({ following: true, explicit: false });
  });

  it('keeps the header actions to their icons below the sm breakpoint', async () => {
    renderPage();

    const follow = await screen.findByRole('button', { name: 'Following' });
    expect(within(follow).getByText('Following')).toHaveClass('max-sm:sr-only');
    const badge = screen
      .getAllByText('Update overdue')
      .find((element) => element.closest('h1') !== null);
    expect(badge).toHaveClass('max-sm:hidden');
  });

  it('scrolls the property chips sideways in one line on a phone', async () => {
    renderPage();

    const row = await screen.findByRole('group', { name: 'Properties' });
    expect(row).toHaveClass('phone-scroll-row', 'flex-wrap');
  });
});

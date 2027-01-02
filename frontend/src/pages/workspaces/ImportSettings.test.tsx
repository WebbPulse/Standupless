/**
 * The issue import page. It opens on the import assistant, one row per
 * provider, and the page links to
 * the export below. For a CSV an admin picks a source, a team and a file,
 * dry runs it and sees the row problems, remaps a column, which runs the dry
 * run again with the change, and starts the import with the same body. For
 * Linear they paste a key, load its teams, map each and start, and the key is
 * cleared once the job is queued. For Shortcut they paste a token, load its
 * teams, map each, preview and start, and the token is cleared the same way.
 * For Asana they paste a token, tick projects, pick a team, preview where
 * each section lands, override one and start. For Jira they enter the site,
 * email and token, tick a project, preview where each status lands, override
 * one and start, and the token is cleared. For GitHub they pick a
 * repository the App
 * covers and a team and start, or are told why they cannot when the App is
 * missing or suspended. A running job can be cancelled. Anyone below admin is
 * told they cannot.
 */

import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { WorkspaceContextType } from '../../contexts/WorkspaceContextDefinition';
import type { InstallationState } from '../../api/integrations';
import type {
  AsanaImportPreviewRead,
  AsanaImportRequest,
  AsanaProjectRead,
  GitHubImportRepositoryRead,
  GitHubImportRequest,
  GithubInstallationRead,
  IssueImportPreviewRead,
  IssueImportRead,
  IssueImportRequest,
  JiraCredentials,
  JiraImportPreviewRead,
  JiraImportRequest,
  JiraProjectListRead,
  LinearImportPreviewRead,
  LinearImportRequest,
  LinearTeamRead,
  ShortcutImportPreviewRead,
  ShortcutImportRequest,
  ShortcutTeamRead,
  StatusRead,
  TeamRead,
  WorkspaceRead,
  WorkspaceRole,
} from '../../types/Api';
import ImportSettings from './ImportSettings';

const listIssueImports = vi.fn<() => Promise<IssueImportRead[]>>();
const previewIssueImport =
  vi.fn<(body: IssueImportRequest) => Promise<IssueImportPreviewRead>>();
const startIssueImport =
  vi.fn<(body: IssueImportRequest) => Promise<IssueImportRead>>();
const listLinearTeams = vi.fn<(apiKey: string) => Promise<LinearTeamRead[]>>();
const startLinearImport =
  vi.fn<(body: LinearImportRequest) => Promise<IssueImportRead>>();
const previewLinearImport =
  vi.fn<(body: LinearImportRequest) => Promise<LinearImportPreviewRead>>();
const listShortcutTeams =
  vi.fn<(apiToken: string) => Promise<ShortcutTeamRead[]>>();
const previewShortcutImport =
  vi.fn<(body: ShortcutImportRequest) => Promise<ShortcutImportPreviewRead>>();
const startShortcutImport =
  vi.fn<(body: ShortcutImportRequest) => Promise<IssueImportRead>>();
const listAsanaProjects =
  vi.fn<(token: string) => Promise<AsanaProjectRead[]>>();
const previewAsanaImport =
  vi.fn<(body: AsanaImportRequest) => Promise<AsanaImportPreviewRead>>();
const startAsanaImport =
  vi.fn<(body: AsanaImportRequest) => Promise<IssueImportRead>>();
const listJiraProjects =
  vi.fn<(credentials: JiraCredentials) => Promise<JiraProjectListRead>>();
const previewJiraImport =
  vi.fn<(body: JiraImportRequest) => Promise<JiraImportPreviewRead>>();
const startJiraImport =
  vi.fn<(body: JiraImportRequest) => Promise<IssueImportRead>>();
const listStatuses = vi.fn<(teamId: string) => Promise<StatusRead[]>>();
const cancelIssueImport =
  vi.fn<(importId: string) => Promise<IssueImportRead>>();
const listGitHubImportRepositories =
  vi.fn<() => Promise<GitHubImportRepositoryRead[]>>();
const startGitHubImport =
  vi.fn<(body: GitHubImportRequest) => Promise<IssueImportRead>>();
const readInstallation = vi.fn<() => Promise<InstallationState>>();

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

vi.mock('../../api/imports', () => ({
  listIssueImports: () => listIssueImports(),
  previewIssueImport: (_workspaceId: string, body: IssueImportRequest) =>
    previewIssueImport(body),
  startIssueImport: (_workspaceId: string, body: IssueImportRequest) =>
    startIssueImport(body),
  listLinearTeams: (_workspaceId: string, apiKey: string) =>
    listLinearTeams(apiKey),
  startLinearImport: (_workspaceId: string, body: LinearImportRequest) =>
    startLinearImport(body),
  previewLinearImport: (_workspaceId: string, body: LinearImportRequest) =>
    previewLinearImport(body),
  listShortcutTeams: (_workspaceId: string, apiToken: string) =>
    listShortcutTeams(apiToken),
  previewShortcutImport: (_workspaceId: string, body: ShortcutImportRequest) =>
    previewShortcutImport(body),
  startShortcutImport: (_workspaceId: string, body: ShortcutImportRequest) =>
    startShortcutImport(body),
  listAsanaProjects: (_workspaceId: string, token: string) =>
    listAsanaProjects(token),
  previewAsanaImport: (_workspaceId: string, body: AsanaImportRequest) =>
    previewAsanaImport(body),
  startAsanaImport: (_workspaceId: string, body: AsanaImportRequest) =>
    startAsanaImport(body),
  listJiraProjects: (_workspaceId: string, credentials: JiraCredentials) =>
    listJiraProjects(credentials),
  previewJiraImport: (_workspaceId: string, body: JiraImportRequest) =>
    previewJiraImport(body),
  startJiraImport: (_workspaceId: string, body: JiraImportRequest) =>
    startJiraImport(body),
  cancelIssueImport: (_workspaceId: string, importId: string) =>
    cancelIssueImport(importId),
  listGitHubImportRepositories: () => listGitHubImportRepositories(),
  startGitHubImport: (_workspaceId: string, body: GitHubImportRequest) =>
    startGitHubImport(body),
}));

vi.mock('../../api/teams', async () => {
  const actual =
    await vi.importActual<typeof import('../../api/teams')>('../../api/teams');
  return {
    ...actual,
    listStatuses: (_workspaceId: string, teamId: string) =>
      listStatuses(teamId),
  };
});

vi.mock('../../api/integrations', async () => {
  const actual = await vi.importActual<typeof import('../../api/integrations')>(
    '../../api/integrations'
  );
  return { ...actual, readInstallation: () => readInstallation() };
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

/** One team in the shape the team list answers with. */
const team = (id: string, name: string): TeamRead => ({
  id,
  workspace_id: 'ws-1',
  name,
  key_prefix: name.slice(0, 3).toUpperCase(),
  description: null,
  estimate_scale: 'off',
  created_at: '2026-09-18T00:00:00Z',
  updated_at: '2026-09-18T00:00:00Z',
});

vi.mock('../../hooks/useTeams', () => ({
  useTeamsFor: () => ({
    data: [team('team-1', 'Platform'), team('team-2', 'Web')],
    isLoading: false,
    error: null,
    refetch: () => Promise.resolve(),
    workspaceId: 'ws-1',
  }),
}));

/** A resolved workspace context with the caller holding `role`. */
const resolved = (role: WorkspaceRole): WorkspaceContextType => {
  const workspace: WorkspaceRead = {
    id: 'ws-1',
    name: 'Engineering',
    slug: 'engineering',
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

/** One import job in the shape the contract answers with. */
const job = (over: Partial<IssueImportRead> = {}): IssueImportRead => ({
  import_id: 'imp-1',
  workspace_id: 'ws-1',
  team_id: 'team-1',
  preset: 'jira',
  file_name: 'jira.csv',
  status: 'completed',
  requested_by: 'user-1',
  created_at: '2026-10-07T00:00:00Z',
  updated_at: '2026-10-07T00:00:00Z',
  total_rows: 3,
  processed_rows: 3,
  created_count: 2,
  skipped_count: 1,
  labels_created: 1,
  problem_count: 1,
  problems: [],
  problems_truncated: false,
  ...over,
});

const CSV = 'Summary,Issue key,Status,Owner\nFix login,PROJ-1,Done,a\n';

/** A dry run of CSV with one skipped row. */
const dryRun = (
  over: Partial<IssueImportPreviewRead> = {}
): IssueImportPreviewRead => ({
  headers: ['Summary', 'Issue key', 'Status', 'Owner'],
  mapping: {
    title: 'Summary',
    status: 'Status',
    source_key: 'Issue key',
    assignee: null,
  },
  total_rows: 2,
  importable_rows: 1,
  problems: [
    {
      row: 3,
      field: 'title',
      severity: 'error',
      message: 'The title is empty.',
    },
  ],
  problems_truncated: false,
  rows: [],
  new_labels: ['docs'],
  statuses: [{ source: 'Done', status_name: 'Done', count: 1 }],
  ...over,
});

/** An installation of the App on the WebbPulse organization. */
const installation = (
  over: Partial<GithubInstallationRead> = {}
): GithubInstallationRead => ({
  installation_id: '42',
  account_login: 'WebbPulse',
  account_type: 'Organization',
  repository_selection: 'selected',
  html_url: 'https://github.com/WebbPulse',
  manage_url:
    'https://github.com/organizations/WebbPulse/settings/installations/42',
  avatar_url: '',
  suspended: false,
  label_set: { enabled: false, include_public: false, queued: false },
  installed_by: 'user-1',
  installed_at: '2026-10-01T00:00:00Z',
  repository_count: 2,
  ...over,
});

/** Mounts the page inside a router, which the shell and section nav require. */
const renderPage = () =>
  render(
    <MemoryRouter>
      <ImportSettings />
    </MemoryRouter>
  );

/** Opens one row of the import assistant by the provider it names. */
const chooseProvider = async (
  user: ReturnType<typeof userEvent.setup>,
  name: RegExp
) => {
  await user.click(screen.getByRole('button', { name }));
};

/** Opens the file row and picks the Jira export preset. */
const chooseCsv = async (user: ReturnType<typeof userEvent.setup>) => {
  await chooseProvider(user, /^CSV or file/);
  await user.selectOptions(screen.getByLabelText('Source'), 'jira');
};

/** Opens the GitHub row of the import assistant. */
const chooseGitHub = async (user: ReturnType<typeof userEvent.setup>) => {
  await chooseProvider(user, /^GitHub/);
};

/** Opens the Jira file flow unless it is open, picks the fixture file, then dry runs it. */
const pickAndCheck = async (user: ReturnType<typeof userEvent.setup>) => {
  if (screen.queryByRole('list', { name: 'Import assistant' }) !== null) {
    await chooseCsv(user);
  }
  await user.upload(
    screen.getByLabelText('CSV file'),
    new File([CSV], 'jira.csv', { type: 'text/csv' })
  );
  const check = screen.getByRole('button', { name: 'Check file' });
  await waitFor(() => {
    expect(check).toBeEnabled();
  });
  await user.click(check);
};

beforeEach(() => {
  listIssueImports.mockReset();
  previewIssueImport.mockReset();
  startIssueImport.mockReset();
  listLinearTeams.mockReset();
  startLinearImport.mockReset();
  previewLinearImport.mockReset();
  cancelIssueImport.mockReset();
  useWorkspaceMock.mockReset();
  useWorkspaceMock.mockReturnValue(resolved('admin'));
  listIssueImports.mockResolvedValue([job()]);
  previewIssueImport.mockResolvedValue(dryRun());
  startIssueImport.mockResolvedValue(job({ status: 'queued' }));
  listLinearTeams.mockResolvedValue([
    { id: 'lin-team-1', key: 'PLA', name: 'Linear Platform' },
  ]);
  startLinearImport.mockResolvedValue(
    job({ kind: 'linear', status: 'queued', file_name: '' })
  );
  listShortcutTeams.mockReset();
  previewShortcutImport.mockReset();
  startShortcutImport.mockReset();
  listShortcutTeams.mockResolvedValue([
    { id: 'sc-team-1', key: 'pla', name: 'Shortcut Platform' },
  ]);
  previewShortcutImport.mockResolvedValue({
    teams: [
      {
        shortcut_team_id: 'sc-team-1',
        name: 'Shortcut Platform',
        team_id: 'team-1',
        stories: 12,
        stories_capped: false,
        epics: 2,
        iterations: 1,
        statuses: [
          { source: 'In Development', status_name: 'In Progress', count: 3 },
        ],
        new_labels: ['backend'],
        matched_owners: 2,
        unmatched_owners: 1,
      },
    ],
  });
  startShortcutImport.mockResolvedValue(
    job({ kind: 'shortcut', status: 'queued', file_name: 'Shortcut' })
  );
  cancelIssueImport.mockResolvedValue(job({ status: 'cancelled' }));
  listAsanaProjects.mockReset();
  previewAsanaImport.mockReset();
  startAsanaImport.mockReset();
  listStatuses.mockReset();
  listAsanaProjects.mockResolvedValue([
    {
      gid: '1200000000000001',
      name: 'Website relaunch',
      workspace_gid: '1000000000000001',
      workspace_name: 'Acme',
      team_name: 'Marketing',
      archived: false,
      completed: false,
    },
    {
      gid: '1200000000000002',
      name: 'Old archive',
      workspace_gid: '1000000000000001',
      workspace_name: 'Acme',
      archived: true,
      completed: true,
    },
  ]);
  previewAsanaImport.mockResolvedValue({
    projects: [
      {
        project_gid: '1200000000000001',
        name: 'Website relaunch',
        team_id: 'team-1',
        create_project: true,
        task_count: 5,
        completed_count: 1,
        sections: ['To do', 'Waiting on legal'],
        status_fields: [
          { gid: '1300000000000002', name: 'Stage', options: ['Backlog'] },
        ],
        statuses: [
          { source: 'To do', status_id: 'st-todo', status_name: 'Todo' },
          {
            source: 'Waiting on legal',
            status_id: 'st-backlog',
            status_name: 'Backlog',
          },
        ],
      },
    ],
  });
  startAsanaImport.mockResolvedValue(
    job({ kind: 'asana', status: 'queued', file_name: 'Asana' })
  );
  listJiraProjects.mockReset();
  previewJiraImport.mockReset();
  startJiraImport.mockReset();
  listJiraProjects.mockResolvedValue({
    site_url: 'https://acme-example.atlassian.net',
    items: [
      {
        id: '10000',
        key: 'PAY',
        name: 'Payments',
        project_type: 'software',
        team_managed: false,
        archived: false,
      },
      {
        id: '10001',
        key: 'OLD',
        name: 'Legacy support',
        project_type: 'service_desk',
        team_managed: false,
        archived: true,
      },
    ],
  });
  previewJiraImport.mockResolvedValue({
    site_url: 'https://acme-example.atlassian.net',
    projects: [
      {
        project_key: 'PAY',
        jql: null,
        name: 'Payments',
        team_id: 'team-1',
        epics_as: 'projects',
        issue_count: 4,
        done_count: 1,
        estimate_field: 'Story point estimate',
        sprint_field: 'Sprint',
        statuses: [
          {
            source: 'To Do',
            category: 'new',
            status_id: 'st-backlog',
            status_name: 'Backlog',
          },
          {
            source: 'In Review',
            category: 'indeterminate',
            status_id: 'st-backlog',
            status_name: 'Backlog',
          },
        ],
      },
    ],
  });
  startJiraImport.mockResolvedValue(
    job({ kind: 'jira', status: 'queued', file_name: 'Jira' })
  );
  listStatuses.mockResolvedValue([
    {
      id: 'st-backlog',
      name: 'Backlog',
      category: 'backlog',
      position: 0,
    },
    { id: 'st-todo', name: 'Todo', category: 'unstarted', position: 1 },
    {
      id: 'st-progress',
      name: 'In Progress',
      category: 'started',
      position: 2,
    },
  ]);
  listGitHubImportRepositories.mockReset();
  startGitHubImport.mockReset();
  readInstallation.mockReset();
  readInstallation.mockResolvedValue({
    status: 'installed',
    installation: installation(),
  });
  listGitHubImportRepositories.mockResolvedValue([
    {
      repository_id: '101',
      full_name: 'WebbPulse/api',
      private: false,
      team_id: null,
    },
    {
      repository_id: '102',
      full_name: 'WebbPulse/web',
      private: true,
      team_id: 'team-2',
    },
  ]);
  startGitHubImport.mockResolvedValue(
    job({ kind: 'github', status: 'queued', file_name: 'WebbPulse/api' })
  );
});

describe('the issue import page', () => {
  it('opens on the import assistant with a row per provider', () => {
    renderPage();

    const assistant = screen.getByRole('list', { name: 'Import assistant' });
    const rows = within(assistant).getAllByRole('button');
    expect(rows.map((row) => row.textContent)).toEqual([
      expect.stringMatching(/^Asana/),
      expect.stringMatching(/^Shortcut/),
      expect.stringMatching(/^GitHub/),
      expect.stringMatching(/^Jira/),
      expect.stringMatching(/^Linear/),
      expect.stringMatching(/^CSV or file/),
    ]);
    expect(screen.queryByLabelText('Linear API key')).not.toBeInTheDocument();
    expect(
      screen.getByRole('link', { name: 'export settings' })
    ).toHaveAttribute('href', '/w/engineering/settings/export');
  });

  it('opens any file on the generic preset and goes back to the list', async () => {
    const user = userEvent.setup();
    renderPage();

    await chooseProvider(user, /^CSV or file/);

    expect(screen.getByLabelText('Source')).toHaveValue('generic');
    expect(screen.queryByText(/coming soon/)).not.toBeInTheDocument();

    await user.click(
      screen.getByRole('button', { name: 'All import sources' })
    );
    expect(
      screen.getByRole('list', { name: 'Import assistant' })
    ).toBeInTheDocument();
  });

  it('sends a Trello board without its activity log', async () => {
    const user = userEvent.setup();
    renderPage();
    await chooseProvider(user, /^CSV or file/);
    await user.selectOptions(screen.getByLabelText('Source'), 'trello');

    const input = screen.getByLabelText('Board JSON');
    expect(input).toHaveAttribute('accept', '.json,application/json');
    const board = { name: 'Launch', cards: [], actions: [{ id: 'a1' }] };
    await user.upload(
      input,
      new File([JSON.stringify(board)], 'board.json', {
        type: 'application/json',
      })
    );
    const check = screen.getByRole('button', { name: 'Check file' });
    await waitFor(() => {
      expect(check).toBeEnabled();
    });
    await user.click(check);

    await waitFor(() => {
      expect(previewIssueImport).toHaveBeenCalledWith(
        expect.objectContaining({
          preset: 'trello',
          csv: JSON.stringify({ name: 'Launch', cards: [] }),
          file_name: 'board.json',
        })
      );
    });
  });

  it('lists a finished import with what it created', async () => {
    renderPage();

    expect(await screen.findByText('Completed')).toBeInTheDocument();
    expect(
      screen.getByText(/2 issues created, 1 skipped, 1 new label/)
    ).toBeInTheDocument();
  });

  it('dry runs the file against the chosen team and preset', async () => {
    const user = userEvent.setup();
    renderPage();
    await chooseCsv(user);

    await user.selectOptions(screen.getByLabelText('Team'), 'team-2');
    await user.selectOptions(screen.getByLabelText('Source'), 'linear');
    await pickAndCheck(user);

    await waitFor(() => {
      expect(previewIssueImport).toHaveBeenCalledWith({
        team_id: 'team-2',
        preset: 'linear',
        csv: CSV,
        file_name: 'jira.csv',
        mapping: null,
      });
    });
    const dry = await screen.findByLabelText('Dry run');
    expect(
      within(dry).getByText(/1 issue will be created from 2 rows/)
    ).toBeInTheDocument();
    expect(within(dry).getByText('The title is empty.')).toBeInTheDocument();
    expect(within(dry).getByText('Skipped')).toBeInTheDocument();
    expect(within(dry).getByText('docs')).toBeInTheDocument();
  });

  it('runs the dry run again when a column is remapped', async () => {
    const user = userEvent.setup();
    renderPage();
    await pickAndCheck(user);

    await user.selectOptions(await screen.findByLabelText('Assignee'), 'Owner');

    await waitFor(() => {
      expect(previewIssueImport).toHaveBeenLastCalledWith(
        expect.objectContaining({ mapping: { assignee: 'Owner' } })
      );
    });
  });

  it('starts the import with the checked body', async () => {
    const user = userEvent.setup();
    renderPage();
    await pickAndCheck(user);

    await user.click(
      await screen.findByRole('button', { name: 'Import 1 issue' })
    );

    await waitFor(() => {
      expect(startIssueImport).toHaveBeenCalledWith({
        team_id: 'team-1',
        preset: 'jira',
        csv: CSV,
        file_name: 'jira.csv',
        mapping: null,
      });
    });
  });

  it('cannot start before a dry run', async () => {
    const user = userEvent.setup();
    renderPage();
    await chooseCsv(user);

    expect(
      await screen.findByRole('button', { name: 'Start import' })
    ).toBeDisabled();
  });

  it('refuses a second start while one is importing', async () => {
    const user = userEvent.setup();
    listIssueImports.mockResolvedValue([
      job({ status: 'running', processed_rows: 100, total_rows: 400 }),
    ]);
    renderPage();
    await chooseCsv(user);

    expect(
      await screen.findByRole('button', { name: 'Import in progress' })
    ).toBeDisabled();
    expect(screen.getByText(/100 of 400 rows/)).toBeInTheDocument();
  });

  it('imports Linear teams into the team with the same key and clears the key', async () => {
    const user = userEvent.setup();
    renderPage();
    await chooseProvider(user, /^Linear/);

    const key = screen.getByLabelText('Linear API key');
    await user.type(key, 'lin_api_example');
    await user.click(screen.getByRole('button', { name: 'Load teams' }));

    expect(
      await screen.findByLabelText('Standupless team for Linear Platform')
    ).toHaveValue('team-1');
    expect(listLinearTeams).toHaveBeenCalledWith('lin_api_example');

    await user.click(screen.getByRole('button', { name: 'Import 1 team' }));

    await waitFor(() => {
      expect(startLinearImport).toHaveBeenCalledWith({
        api_key: 'lin_api_example',
        teams: [
          {
            linear_team_id: 'lin-team-1',
            team_id: 'team-1',
            create_statuses: false,
            import_templates: false,
          },
        ],
      });
    });
    await waitFor(() => {
      expect(screen.getByLabelText('Linear API key')).toHaveValue('');
    });
  });

  it('previews and sends the Linear status and template switches per team', async () => {
    previewLinearImport.mockResolvedValue({
      teams: [
        {
          linear_team_id: 'lin-team-1',
          linear_key: 'PLA',
          name: 'Linear Platform',
          team_id: 'team-1',
          new_statuses: ['Doing', 'Shipped'],
          new_templates: ['Bug report'],
          status_count: 2,
          template_count: 1,
        },
      ],
    });
    const user = userEvent.setup();
    renderPage();
    await chooseProvider(user, /^Linear/);

    await user.type(screen.getByLabelText('Linear API key'), 'lin_api_example');
    await user.click(screen.getByRole('button', { name: 'Load teams' }));
    await user.click(
      await screen.findByLabelText(
        'Create missing statuses for Linear Platform'
      )
    );
    await user.click(
      screen.getByLabelText('Import issue templates for Linear Platform')
    );
    await user.click(screen.getByRole('button', { name: 'Preview' }));

    expect(
      await screen.findByText('2 new statuses: Doing, Shipped')
    ).toBeInTheDocument();
    expect(
      screen.getByText('1 issue template: Bug report')
    ).toBeInTheDocument();
    const choice = {
      linear_team_id: 'lin-team-1',
      team_id: 'team-1',
      create_statuses: true,
      import_templates: true,
    };
    expect(previewLinearImport).toHaveBeenCalledWith({
      api_key: 'lin_api_example',
      teams: [choice],
    });

    await user.click(screen.getByRole('button', { name: 'Import 1 team' }));

    await waitFor(() => {
      expect(startLinearImport).toHaveBeenCalledWith({
        api_key: 'lin_api_example',
        teams: [choice],
      });
    });
  });

  it('previews and imports Shortcut teams and clears the token', async () => {
    const user = userEvent.setup();
    renderPage();
    await chooseProvider(user, /^Shortcut/);

    expect(screen.queryByText(/coming soon/)).not.toBeInTheDocument();
    await user.type(
      screen.getByLabelText('Shortcut API token'),
      'shortcut-example'
    );
    await user.click(screen.getByRole('button', { name: 'Load teams' }));

    expect(
      await screen.findByLabelText('Standupless team for Shortcut Platform')
    ).toHaveValue('team-1');
    expect(listShortcutTeams).toHaveBeenCalledWith('shortcut-example');
    expect(
      screen.getByRole('button', { name: 'Import 1 team' })
    ).toBeDisabled();

    await user.click(screen.getByRole('button', { name: 'Preview import' }));

    const body = {
      api_token: 'shortcut-example',
      teams: [{ shortcut_team_id: 'sc-team-1', team_id: 'team-1' }],
    };
    expect(
      await screen.findByText('12 stories, 2 epics, 1 iteration, 1 new label')
    ).toBeInTheDocument();
    expect(previewShortcutImport).toHaveBeenCalledWith(body);
    expect(
      screen.getByText('In Development becomes In Progress')
    ).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Import 1 team' }));

    await waitFor(() => {
      expect(startShortcutImport).toHaveBeenCalledWith(body);
    });
    await waitFor(() => {
      expect(screen.getByLabelText('Shortcut API token')).toHaveValue('');
    });
  });

  it('lists what a finished Shortcut import brought over', async () => {
    listIssueImports.mockResolvedValue([
      job({
        kind: 'shortcut',
        file_name: 'Shortcut',
        created_count: 4,
        updated_count: 0,
        counts: { comments: 3, sub_issues: 1, projects: 1 },
        source_teams: [
          {
            source_id: 'sc-team-1',
            key: 'pla',
            name: 'Shortcut Platform',
            team_id: 'team-1',
          },
        ],
      }),
    ]);
    renderPage();

    expect(
      await screen.findByText('Shortcut Shortcut Platform into Platform')
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        /4 issues created, 3 comments, 1 sub-issue link, 1 project/
      )
    ).toBeInTheDocument();
  });

  it('previews Asana projects, takes a status override and clears the token', async () => {
    const user = userEvent.setup();
    renderPage();
    await chooseProvider(user, /^Asana/);
    expect(screen.queryByText(/coming soon/)).not.toBeInTheDocument();

    await user.type(
      screen.getByLabelText('Asana personal access token'),
      'asana-example-token'
    );
    await user.click(screen.getByRole('button', { name: 'Load projects' }));

    const relaunch = await screen.findByRole('checkbox', {
      name: /Website relaunch/,
    });
    expect(relaunch).toBeChecked();
    expect(
      screen.getByRole('checkbox', { name: /Old archive/ })
    ).not.toBeChecked();
    expect(listAsanaProjects).toHaveBeenCalledWith('asana-example-token');
    expect(
      screen.getByRole('button', { name: 'Import 1 project' })
    ).toBeDisabled();

    await user.click(screen.getByRole('button', { name: 'Preview import' }));
    const override = await screen.findByLabelText(
      'Status for Waiting on legal'
    );
    expect(override).toHaveValue('st-backlog');
    expect(screen.getByText('5 tasks, 1 completed')).toBeInTheDocument();
    expect(listStatuses).toHaveBeenCalledWith('team-1');
    expect(previewAsanaImport).toHaveBeenCalledWith({
      token: 'asana-example-token',
      projects: [
        {
          project_gid: '1200000000000001',
          team_id: 'team-1',
          create_project: true,
          status_field_gid: null,
          statuses: {},
        },
      ],
    });

    await user.selectOptions(override, 'st-progress');
    await user.click(screen.getByRole('button', { name: 'Import 1 project' }));

    await waitFor(() => {
      expect(startAsanaImport).toHaveBeenCalledWith({
        token: 'asana-example-token',
        projects: [
          {
            project_gid: '1200000000000001',
            team_id: 'team-1',
            create_project: true,
            status_field_gid: null,
            statuses: { 'Waiting on legal': 'st-progress' },
          },
        ],
      });
    });
    await waitFor(() => {
      expect(screen.getByLabelText('Asana personal access token')).toHaveValue(
        ''
      );
    });
  });

  it('lists what a finished Asana import brought over', async () => {
    listIssueImports.mockResolvedValue([
      job({
        kind: 'asana',
        file_name: 'Asana',
        created_count: 5,
        updated_count: 0,
        counts: { comments: 3, labels: 2, sub_issues: 2, projects: 1 },
        asana_projects: [
          {
            project_gid: '1200000000000001',
            name: 'Website relaunch',
            team_id: 'team-1',
            create_project: true,
          },
        ],
      }),
    ]);
    renderPage();

    expect(
      await screen.findByText('Asana Website relaunch into Platform')
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        /5 issues created, 3 comments, 2 new labels, 2 sub-issue links, 1 project/
      )
    ).toBeInTheDocument();
  });

  it('previews a Jira project, takes a status override and clears the token', async () => {
    const user = userEvent.setup();
    renderPage();
    await chooseProvider(user, /^Jira/);
    expect(screen.queryByText(/coming soon/)).not.toBeInTheDocument();

    await user.type(
      screen.getByLabelText('Jira site'),
      'acme-example.atlassian.net'
    );
    await user.type(
      screen.getByLabelText('Atlassian account email'),
      'admin@example.com'
    );
    await user.type(
      screen.getByLabelText('Jira API token'),
      'jira-example-token'
    );
    await user.click(screen.getByRole('button', { name: 'Load projects' }));

    const payments = await screen.findByRole('checkbox', {
      name: /Payments/,
    });
    expect(payments).not.toBeChecked();
    expect(listJiraProjects).toHaveBeenCalledWith({
      site_url: 'acme-example.atlassian.net',
      email: 'admin@example.com',
      token: 'jira-example-token',
    });
    expect(
      screen.getByRole('checkbox', { name: /Legacy support/ })
    ).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: 'Preview import' })
    ).toBeDisabled();

    await user.click(payments);
    await user.click(screen.getByRole('button', { name: 'Preview import' }));
    const override = await screen.findByLabelText('Status for In Review');
    expect(override).toHaveValue('st-backlog');
    expect(screen.getByText('4 issues, 1 done')).toBeInTheDocument();
    expect(listStatuses).toHaveBeenCalledWith('team-1');
    const choice = {
      project_key: 'PAY',
      jql: null,
      team_id: 'team-1',
      epics_as: 'projects',
    };
    expect(previewJiraImport).toHaveBeenCalledWith({
      site_url: 'https://acme-example.atlassian.net',
      email: 'admin@example.com',
      token: 'jira-example-token',
      projects: [{ ...choice, statuses: {} }],
    });

    await user.selectOptions(override, 'st-progress');
    await user.click(screen.getByRole('button', { name: 'Import 1 project' }));

    await waitFor(() => {
      expect(startJiraImport).toHaveBeenCalledWith({
        site_url: 'https://acme-example.atlassian.net',
        email: 'admin@example.com',
        token: 'jira-example-token',
        projects: [{ ...choice, statuses: { 'In Review': 'st-progress' } }],
      });
    });
    await waitFor(() => {
      expect(screen.getByLabelText('Jira API token')).toHaveValue('');
    });
  });

  it('lists what a finished Jira import brought over', async () => {
    listIssueImports.mockResolvedValue([
      job({
        kind: 'jira',
        file_name: 'Jira',
        created_count: 4,
        updated_count: 0,
        counts: { comments: 2, labels: 3, cycles: 1, relations: 2 },
        jira_projects: [
          {
            site_url: 'https://acme-example.atlassian.net',
            project_key: 'PAY',
            name: 'Payments',
            team_id: 'team-1',
            epics_as: 'projects',
          },
        ],
      }),
    ]);
    renderPage();

    expect(
      await screen.findByText('Jira Payments into Platform')
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        /4 issues created, 2 comments, 3 new labels, 1 cycle, 2 relations/
      )
    ).toBeInTheDocument();
  });

  it('cancels a running import', async () => {
    const user = userEvent.setup();
    listIssueImports.mockResolvedValue([
      job({ status: 'running', processed_rows: 100, total_rows: 400 }),
    ]);
    renderPage();

    await user.click(await screen.findByRole('button', { name: 'Cancel' }));

    await waitFor(() => {
      expect(cancelIssueImport).toHaveBeenCalledWith('imp-1');
    });
  });

  it('lists what a finished Linear import brought over', async () => {
    listIssueImports.mockResolvedValue([
      job({
        kind: 'linear',
        file_name: '',
        created_count: 4,
        updated_count: 0,
        counts: { comments: 3, relations: 2, cycles: 1 },
        linear_teams: [
          {
            linear_team_id: 'lin-team-1',
            linear_key: 'PLA',
            name: 'Linear Platform',
            team_id: 'team-1',
          },
        ],
      }),
    ]);
    renderPage();

    expect(
      await screen.findByText('Linear PLA into Platform')
    ).toBeInTheDocument();
    expect(
      screen.getByText(/4 issues created, 3 comments, 2 relations, 1 cycle/)
    ).toBeInTheDocument();
  });

  it('lists the customer requests a Linear import wrote and left out', async () => {
    listIssueImports.mockResolvedValue([
      job({
        kind: 'linear',
        file_name: '',
        created_count: 4,
        updated_count: 0,
        counts: {
          customers: 2,
          customer_requests: 5,
          customer_requests_on_projects: 1,
          customer_requests_without_issue: 3,
          customer_requests_without_customer: 1,
        },
      }),
    ]);
    renderPage();

    expect(
      await screen.findByText(
        /4 issues created, 2 customers, 5 customer requests, 1 customer request on a project left out, 3 customer requests left out because their issues were not imported, 1 customer request left out because its customer was not imported/
      )
    ).toBeInTheDocument();
  });

  it('lists the saved views a Linear import wrote and left out, and why', async () => {
    const reason =
      'View "My team" left out: creator has no Standupless equivalent';
    listIssueImports.mockResolvedValue([
      job({
        kind: 'linear',
        file_name: '',
        created_count: 4,
        updated_count: 0,
        counts: {
          views: 3,
          views_blocked: 1,
          views_personal: 2,
          views_not_issues: 1,
        },
        problem_count: 1,
        problems: [
          { row: 0, field: 'views', message: reason, severity: 'warning' },
        ],
      }),
    ]);
    renderPage();

    expect(
      await screen.findByText(
        /4 issues created, 3 saved views, 1 saved view left out \(see problems\), 2 personal views left out, 1 view that does not list issues left out/
      )
    ).toBeInTheDocument();
    expect(screen.getByText(new RegExp(reason))).toBeInTheDocument();
  });

  it('shows a running Linear import reading customer requests', async () => {
    listIssueImports.mockResolvedValue([
      job({
        kind: 'linear',
        status: 'running',
        file_name: '',
        created_count: 4,
        phase: 'customer_requests',
        phase_index: 7,
        phase_count: 8,
      }),
    ]);
    renderPage();

    expect(
      await screen.findByText(
        /Reading customer requests, step 8 of 8, 4 issues so far/
      )
    ).toBeInTheDocument();
  });

  it('imports a GitHub repository into the team it is pinned to', async () => {
    const user = userEvent.setup();
    renderPage();
    await chooseGitHub(user);

    const repository = await screen.findByLabelText('Repository');
    expect(repository).toHaveValue('101');
    expect(screen.getByLabelText('Team')).toHaveValue('team-1');

    await user.selectOptions(repository, '102');
    expect(screen.getByLabelText('Team')).toHaveValue('team-2');
    expect(
      screen.getByRole('option', { name: 'WebbPulse/web (private)' })
    ).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Import issues' }));

    await waitFor(() => {
      expect(startGitHubImport).toHaveBeenCalledWith({
        repository_id: '102',
        team_id: 'team-2',
      });
    });
  });

  it('links to the GitHub settings when the App is not installed', async () => {
    const user = userEvent.setup();
    readInstallation.mockResolvedValue({ status: 'not_installed' });
    renderPage();
    await chooseGitHub(user);

    expect(
      await screen.findByText('The GitHub App is not installed')
    ).toBeInTheDocument();
    expect(
      screen.getByRole('link', { name: 'GitHub integration settings' })
    ).toHaveAttribute('href', '/w/engineering/settings/integrations');
    expect(listGitHubImportRepositories).not.toHaveBeenCalled();
  });

  it('says the App is suspended instead of listing repositories', async () => {
    const user = userEvent.setup();
    readInstallation.mockResolvedValue({
      status: 'installed',
      installation: installation({ suspended: true }),
    });
    renderPage();
    await chooseGitHub(user);

    expect(
      await screen.findByText('The GitHub App is suspended')
    ).toBeInTheDocument();
    expect(screen.queryByLabelText('Repository')).not.toBeInTheDocument();
    expect(listGitHubImportRepositories).not.toHaveBeenCalled();
  });

  it('says so when the App covers no repositories', async () => {
    const user = userEvent.setup();
    listGitHubImportRepositories.mockResolvedValue([]);
    renderPage();
    await chooseGitHub(user);

    expect(
      await screen.findByText('No repositories to import')
    ).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: 'Import issues' })
    ).toBeDisabled();
  });

  it('shows the start error from the server', async () => {
    const user = userEvent.setup();
    startGitHubImport.mockRejectedValue(new Error('Repository not available'));
    renderPage();
    await chooseGitHub(user);

    await user.click(
      await screen.findByRole('button', { name: 'Import issues' })
    );

    expect(await screen.findByRole('alert')).toBeInTheDocument();
  });

  it('lists what a finished GitHub import brought over and skipped', async () => {
    listIssueImports.mockResolvedValue([
      job({
        kind: 'github',
        file_name: 'WebbPulse/api',
        created_count: 5,
        updated_count: 2,
        skipped_count: 1,
        counts: {
          issues_created: 5,
          issues_updated: 2,
          comments: 4,
          already_synced: 1,
          pull_requests_skipped: 3,
        },
      }),
    ]);
    renderPage();

    expect(
      await screen.findByText('GitHub WebbPulse/api into Platform')
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        /5 issues created, 2 updated, 4 comments, 1 already synced, 3 pull requests skipped/
      )
    ).toBeInTheDocument();
  });

  it('shows a running GitHub import reading issues', async () => {
    listIssueImports.mockResolvedValue([
      job({
        kind: 'github',
        status: 'running',
        file_name: 'WebbPulse/api',
        created_count: 12,
        phase: 'issues',
        phase_index: 0,
        phase_count: 1,
      }),
    ]);
    renderPage();

    expect(
      await screen.findByText(/Reading issues, 12 issues so far/)
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Cancel' })).toBeInTheDocument();
  });

  it('says so when there are no imports', async () => {
    listIssueImports.mockResolvedValue([]);
    renderPage();

    expect(await screen.findByText('No imports yet.')).toBeInTheDocument();
  });

  it('tells a member only admins can import', () => {
    useWorkspaceMock.mockReturnValue(resolved('member'));
    renderPage();

    expect(
      screen.getByText('Only workspace owners and admins can import issues.')
    ).toBeInTheDocument();
    expect(listIssueImports).not.toHaveBeenCalled();
  });
});

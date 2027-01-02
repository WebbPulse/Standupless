/**
 * Templates in the new issue dialog: the team's default prefilling the draft
 * as it opens, a preset winning over the template, a template named by the
 * caller in place of the default, picking one from the header chip and going
 * back to none, a field the person clears staying cleared, a prefilled
 * draft nobody touched closing without the discard guard, a form's chosen
 * option previewing the labels and priority it maps to, and a template's
 * sub-issues previewed as rows that can be dropped before the save.
 */

import type { Editor } from '@tiptap/core';
import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { WorkspaceContextType } from '../../contexts/WorkspaceContextDefinition';
import { WorkspaceContext } from '../../contexts/WorkspaceContextDefinition';
import type {
  IssueCreate,
  IssueRead,
  LabelRead,
  StatusRead,
  TeamRead,
  TemplateListRead,
  TemplateRead,
} from '../../types/Api';
import CreateIssueDialog, { type CreateIssuePreset } from './CreateIssueDialog';

/** How long the lazily loaded editor may take to arrive on a busy runner. */
const EDITOR_LOAD_MS = 10_000;

/** The description surface once the lazy editor has arrived. */
const findDescription = async (): Promise<HTMLElement> =>
  screen.findByRole(
    'textbox',
    { name: 'Description' },
    { timeout: EDITOR_LOAD_MS }
  );

/** Waits for the description to read as this text. */
const expectDescription = async (text: string): Promise<void> => {
  const surface = await findDescription();
  await waitFor(() => {
    expect(surface.textContent).toBe(text);
  });
};

/** The Tiptap editor behind a surface. */
const editorOf = (surface: HTMLElement): Editor =>
  (surface as HTMLElement & { editor: Editor }).editor;

/** Whether the caller is on the Engine team; unset reads as a member. */
let engineMember: boolean | undefined;

const createIssue = vi.fn<(body: IssueCreate) => Promise<IssueRead>>();
const listTeamTemplates =
  vi.fn<(teamId: string) => Promise<TemplateListRead>>();

vi.mock('../../api/issues', () => ({
  createIssue: (_w: string, body: IssueCreate) => createIssue(body),
  createLink: () => Promise.resolve({}),
  listIssues: () => Promise.resolve({ issues: [], next_cursor: null }),
}));

vi.mock('../../api/teams', () => ({
  listTeams: () =>
    Promise.resolve([
      {
        ...makeTeam('t-1', 'Engine', 'ENG'),
        ...(engineMember === undefined ? {} : { is_member: engineMember }),
      },
      makeTeam('t-2', 'Design', 'DES'),
    ]),
  listStatuses: () => Promise.resolve(statuses),
  listLabels: () => Promise.resolve(labels),
  listTeamMembers: () => Promise.resolve([]),
  createLabel: vi.fn(),
}));

vi.mock('../../api/templates', () => ({
  listTeamTemplates: (_w: string, teamId: string) => listTeamTemplates(teamId),
}));

vi.mock('../../api/views', () => ({
  similarIssues: () => Promise.resolve([]),
}));

vi.mock('../../api/planning', () => ({
  listCycles: () => Promise.resolve({ cycles: [], next_cursor: null }),
  listProjects: () => Promise.resolve({ projects: [], next_cursor: null }),
}));

vi.mock('../../api/newIssueDrafts', () => ({
  listNewIssueDrafts: () => Promise.resolve([]),
  saveNewIssueDraft: () => Promise.resolve(undefined),
  deleteNewIssueDraft: () => Promise.resolve(undefined),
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

/** Builds a team the caller may write to. */
function makeTeam(id: string, name: string, prefix: string): TeamRead {
  return {
    id,
    workspace_id: 'ws-1',
    name,
    key_prefix: prefix,
    description: null,
    estimate_scale: 'off',
    created_at: '2026-09-17T00:00:00Z',
    updated_at: '2026-09-17T00:00:00Z',
    role: 'member',
  };
}

const statuses: StatusRead[] = [
  { id: 'st-1', name: 'Backlog', category: 'backlog', position: 0 },
  { id: 'st-2', name: 'Todo', category: 'unstarted', position: 1 },
];

const labels: LabelRead[] = [{ id: 'lb-1', name: 'bug', color: '#ef4444' }];

/** A template with nothing filled, for each test to fill what it needs. */
const template = (fields: Partial<TemplateRead>): TemplateRead => ({
  id: 'tp-1',
  name: 'Bug report',
  team_id: 't-1',
  scope: 'team',
  title: null,
  body: null,
  status_id: null,
  priority: null,
  assignee_id: null,
  label_ids: [],
  estimate: null,
  project_id: null,
  project_milestone_id: null,
  cycle_id: null,
  position: 0,
  created_by: 'user-1',
  created_at: '2026-10-10T00:00:00Z',
  updated_at: '2026-10-10T00:00:00Z',
  ...fields,
});

const bug = template({
  title: 'Bug: ',
  body: 'Steps to reproduce',
  status_id: 'st-2',
  priority: 'high',
  label_ids: ['lb-1', 'lb-gone'],
});

const spike = template({
  id: 'tp-2',
  name: 'Spike',
  title: 'Spike: ',
  scope: 'workspace',
  position: 1,
});

/** What the server answers for a created issue. */
const created = (body: IssueCreate): IssueRead => ({
  id: 'id-ENG-1',
  workspace_id: 'ws-1',
  team_id: body.team_id,
  key: 'ENG-1',
  number: 1,
  title: body.title,
  body: body.body ?? null,
  status_id: body.status_id ?? 'st-1',
  priority: body.priority ?? 'none',
  assignee_id: null,
  label_ids: body.label_ids ?? [],
  estimate: null,
  start_date: null,
  due_date: null,
  parent_id: null,
  cycle_id: null,
  project_id: null,
  progress: { total: 0, completed: 0 },
  created_by: 'user-1',
  created_at: '2026-09-18T00:00:00Z',
  updated_at: '2026-09-18T00:00:00Z',
});

const workspace: WorkspaceContextType = {
  workspace: {
    id: 'ws-1',
    name: 'Mine',
    slug: 'mine',
    plan: 'free',
    created_at: '2026-09-17T00:00:00Z',
    role: 'member',
  },
  isLoading: false,
  notFound: false,
  error: null,
  refresh: () => Promise.resolve(),
};

const onCreated = vi.fn<(issue: IssueRead) => void>();
const onClose = vi.fn<() => void>();

const renderDialog = (preset?: CreateIssuePreset) =>
  render(
    <WorkspaceContext.Provider value={workspace}>
      <CreateIssueDialog
        workspaceId="ws-1"
        teamId="t-1"
        estimateScale="off"
        statuses={statuses}
        labels={labels}
        people={[]}
        onCreated={onCreated}
        onClose={onClose}
        {...(preset === undefined ? {} : { preset })}
      />
    </WorkspaceContext.Provider>
  );

/** The title box, once a template has had the chance to fill it. */
const titleBox = () => screen.getByRole('textbox', { name: 'Title' });

beforeEach(() => {
  engineMember = undefined;
  for (const spy of [createIssue, listTeamTemplates, onCreated, onClose]) {
    spy.mockReset();
  }
  createIssue.mockImplementation((body) => Promise.resolve(created(body)));
  listTeamTemplates.mockResolvedValue({
    templates: [bug, spike],
    default_template_id: null,
  });
});

describe('the default template', () => {
  it('prefills the draft and sends what the fields hold, never the template', async () => {
    listTeamTemplates.mockResolvedValue({
      templates: [bug, spike],
      default_template_id: 'tp-1',
    });
    const user = userEvent.setup();
    renderDialog();

    await waitFor(() => {
      expect(titleBox()).toHaveValue('Bug: ');
    });
    await expectDescription('Steps to reproduce');
    expect(
      screen.getByRole('button', { name: 'Template: Bug report' })
    ).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: 'Status: Todo' })
    ).toBeInTheDocument();

    await user.type(titleBox(), 'login loops');
    await user.keyboard('{Control>}{Enter}{/Control}');

    await waitFor(() => {
      expect(createIssue).toHaveBeenCalledWith({
        team_id: 't-1',
        title: 'Bug: login loops',
        body: 'Steps to reproduce',
        status_id: 'st-2',
        priority: 'high',
        label_ids: ['lb-1'],
      });
    });
  });

  it('opens with the non-member default for someone outside the team', async () => {
    engineMember = false;
    listTeamTemplates.mockResolvedValue({
      templates: [bug, spike],
      default_template_id: 'tp-1',
      non_member_default_template_id: 'tp-2',
    });
    renderDialog();

    await waitFor(() => {
      expect(titleBox()).toHaveValue('Spike: ');
    });
    expect(
      screen.getByRole('button', { name: 'Template: Spike' })
    ).toBeInTheDocument();
  });

  it('opens with the members default for a team member', async () => {
    engineMember = true;
    listTeamTemplates.mockResolvedValue({
      templates: [bug, spike],
      default_template_id: 'tp-1',
      non_member_default_template_id: 'tp-2',
    });
    renderDialog();

    await waitFor(() => {
      expect(titleBox()).toHaveValue('Bug: ');
    });
    expect(
      screen.getByRole('button', { name: 'Template: Bug report' })
    ).toBeInTheDocument();
  });

  it('leaves a preset property alone', async () => {
    listTeamTemplates.mockResolvedValue({
      templates: [bug],
      default_template_id: 'tp-1',
    });
    const user = userEvent.setup();
    renderDialog({ statusId: 'st-1' });

    await waitFor(() => {
      expect(titleBox()).toHaveValue('Bug: ');
    });
    expect(
      screen.getByRole('button', { name: 'Status: Backlog' })
    ).toBeInTheDocument();

    await user.type(titleBox(), 'x');
    await user.keyboard('{Control>}{Enter}{/Control}');

    await waitFor(() => {
      expect(createIssue).toHaveBeenCalledWith(
        expect.objectContaining({ status_id: 'st-1', priority: 'high' })
      );
    });
  });

  it('gives way to a template the caller named', async () => {
    listTeamTemplates.mockResolvedValue({
      templates: [bug, spike],
      default_template_id: 'tp-1',
    });
    renderDialog({ templateId: 'tp-2' });

    await waitFor(() => {
      expect(titleBox()).toHaveValue('Spike: ');
    });
    await expectDescription('');
  });

  it('keeps a cleared field cleared', async () => {
    listTeamTemplates.mockResolvedValue({
      templates: [bug],
      default_template_id: 'tp-1',
    });
    const user = userEvent.setup();
    renderDialog();

    await waitFor(() => {
      expect(titleBox()).toHaveValue('Bug: ');
    });
    const description = await findDescription();
    await waitFor(() => {
      expect(description).toHaveTextContent('Steps to reproduce');
    });
    act(() => {
      editorOf(description).commands.clearContent(true);
    });
    await user.type(titleBox(), 'x');
    await user.keyboard('{Control>}{Enter}{/Control}');

    await waitFor(() => {
      expect(createIssue).toHaveBeenCalled();
    });
    const sent = createIssue.mock.calls[0]?.[0];
    expect(sent).not.toHaveProperty('body');
    expect(sent).not.toHaveProperty('template_id');
  });

  it('closes an untouched prefilled draft without asking', async () => {
    listTeamTemplates.mockResolvedValue({
      templates: [bug],
      default_template_id: 'tp-1',
    });
    const user = userEvent.setup();
    renderDialog();

    await waitFor(() => {
      expect(titleBox()).toHaveValue('Bug: ');
    });
    await user.keyboard('{Escape}');

    expect(onClose).toHaveBeenCalled();
  });
});

describe('the template picker', () => {
  it('starts the draft from the picked template and back to none', async () => {
    const user = userEvent.setup();
    renderDialog();

    await user.click(
      await screen.findByRole('button', { name: 'Template: none' })
    );
    expect(screen.getByRole('option', { name: /Spike/ })).toBeInTheDocument();
    await user.click(screen.getByRole('option', { name: /Bug report/ }));

    expect(titleBox()).toHaveValue('Bug: ');
    expect(titleBox()).toHaveFocus();
    expect(
      screen.getByRole('button', { name: 'Status: Todo' })
    ).toBeInTheDocument();

    await user.click(
      screen.getByRole('button', { name: 'Template: Bug report' })
    );
    await user.click(screen.getByRole('option', { name: /No template/ }));

    expect(titleBox()).toHaveValue('');
    await expectDescription('');
    expect(
      screen.getByRole('button', { name: 'Status: Backlog' })
    ).toBeInTheDocument();
  });

  it('keeps a title the person typed when a template is picked', async () => {
    const user = userEvent.setup();
    renderDialog();

    await user.type(titleBox(), 'My own words');
    await user.click(
      await screen.findByRole('button', { name: 'Template: none' })
    );
    await user.click(screen.getByRole('option', { name: /Bug report/ }));

    expect(titleBox()).toHaveValue('My own words');
    await expectDescription('Steps to reproduce');
  });

  it('is absent when the team offers no templates', async () => {
    listTeamTemplates.mockResolvedValue({
      templates: [],
      default_template_id: null,
    });
    renderDialog();

    await waitFor(() => {
      expect(listTeamTemplates).toHaveBeenCalledWith('t-1');
    });
    expect(
      screen.queryByRole('button', { name: /^Template/ })
    ).not.toBeInTheDocument();
  });
});

describe('a form template', () => {
  const form = template({
    id: 'tp-3',
    name: 'Crash report',
    title: 'Crash: ',
    form_fields: [
      {
        key: 'f1',
        label: 'Severity',
        type: 'select',
        required: true,
        options: [
          { value: 'Crash', label_id: 'lb-1', priority: 'urgent' },
          { value: 'Typo' },
        ],
      },
    ],
  });

  it('previews the labels and priority a chosen option maps to', async () => {
    listTeamTemplates.mockResolvedValue({
      templates: [form],
      default_template_id: null,
    });
    const user = userEvent.setup();
    renderDialog({ templateId: 'tp-3' });

    const severity = await screen.findByRole('combobox', { name: /Severity/ });
    await user.selectOptions(severity, 'Crash');
    expect(
      screen.getByRole('button', { name: 'Priority: Urgent' })
    ).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: 'Labels: bug' })
    ).toBeInTheDocument();

    await user.selectOptions(severity, 'Typo');
    expect(
      screen.getByRole('button', { name: 'Priority: Priority' })
    ).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: 'Labels: Labels' })
    ).toBeInTheDocument();

    await user.type(titleBox(), 'app quits');
    await user.keyboard('{Control>}{Enter}{/Control}');

    await waitFor(() => {
      expect(createIssue).toHaveBeenCalledWith(
        expect.objectContaining({
          template_id: 'tp-3',
          form_answers: { f1: 'Typo' },
          priority: 'none',
          label_ids: [],
        })
      );
    });
  });
});

describe('a template with sub-issues', () => {
  const checklist = template({
    id: 'tp-3',
    name: 'Launch',
    title: 'Launch: ',
    sub_issues: [
      { key: 's1', title: 'Write the notes', label_ids: [] },
      { key: 's2', title: 'Announce it', label_ids: [] },
    ],
  });

  it('previews the sub-issues and sends the keys of the rows kept', async () => {
    listTeamTemplates.mockResolvedValue({
      templates: [checklist],
      default_template_id: 'tp-3',
    });
    const user = userEvent.setup();
    renderDialog();

    const first = await screen.findByRole('textbox', {
      name: 'Sub-issue 1 title',
    });
    expect(first).toHaveValue('Write the notes');
    expect(
      screen.getByRole('textbox', { name: 'Sub-issue 2 title' })
    ).toHaveValue('Announce it');

    await user.click(
      screen.getByRole('button', { name: 'Remove sub-issue 1' })
    );
    const description = await findDescription();
    await waitFor(() => {
      expect(description).toHaveFocus();
    });
    await user.type(titleBox(), 'v2');
    await user.keyboard('{Control>}{Enter}{/Control}');

    await waitFor(() => {
      expect(createIssue).toHaveBeenCalledTimes(1);
    });
    expect(createIssue.mock.calls[0]?.[0]).toMatchObject({
      title: 'Launch: v2',
      template_id: 'tp-3',
      template_sub_issue_keys: ['s2'],
    });
  });

  it('sends no keys once every template row is dropped', async () => {
    listTeamTemplates.mockResolvedValue({
      templates: [checklist],
      default_template_id: 'tp-3',
    });
    const user = userEvent.setup();
    renderDialog();

    await screen.findByRole('textbox', { name: 'Sub-issue 2 title' });
    await user.click(
      screen.getByRole('button', { name: 'Remove sub-issue 2' })
    );
    await user.click(
      screen.getByRole('button', { name: 'Remove sub-issue 1' })
    );
    await user.type(titleBox(), 'v3');
    await user.keyboard('{Control>}{Enter}{/Control}');

    await waitFor(() => {
      expect(createIssue).toHaveBeenCalledTimes(1);
    });
    expect(createIssue.mock.calls[0]?.[0]).toMatchObject({
      template_id: 'tp-3',
      template_sub_issue_keys: [],
    });
  });
});

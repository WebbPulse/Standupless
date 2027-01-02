/**
 * The new issue dialog while its description editor is still loading: a
 * request to write the description is honoured once the editor arrives, and
 * is dropped when the person has gone on to type somewhere else.
 */

import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { lazy } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { WorkspaceContextType } from '../../contexts/WorkspaceContextDefinition';
import { WorkspaceContext } from '../../contexts/WorkspaceContextDefinition';
import type { RichMarkdownEditorProps } from '../editor/RichMarkdownEditor';
import CreateIssueDialog from './CreateIssueDialog';

/** How long the real editor module may take to import on a busy runner. */
const EDITOR_LOAD_MS = 10_000;

/** How long an arriving editor is given to take focus, if it is going to. */
const FOCUS_SETTLE_MS = 100;

/** One test's description editor, held back until the test lets it arrive. */
interface HeldEditor {
  Editor: React.ComponentType<RichMarkdownEditorProps>;
  arrive: () => void;
}

/** Builds a lazy description editor that loads only once `arrive` is called. */
const holdEditor = (): HeldEditor => {
  let arrive = (): void => undefined;
  const arrived = new Promise<void>((resolve) => {
    arrive = resolve;
  });
  return {
    Editor: lazy(async () => {
      await arrived;
      const actual = await vi.importActual<
        typeof import('../editor/RichMarkdownEditor')
      >('../editor/RichMarkdownEditor');
      return { default: actual.RichMarkdownEditor };
    }),
    arrive: () => {
      arrive();
    },
  };
};

let held = holdEditor();

vi.mock('../editor/RichMarkdownEditor', () => ({
  default: (props: RichMarkdownEditorProps): React.ReactNode => (
    <held.Editor {...props} />
  ),
}));

vi.mock('../../api/issues', () => ({
  createIssue: vi.fn(),
  createLink: vi.fn(),
  listIssues: () => Promise.resolve({ issues: [], next_cursor: null }),
}));

vi.mock('../../api/teams', () => ({
  listTeams: () => Promise.resolve([]),
  listStatuses: () => Promise.resolve([]),
  listLabels: () => Promise.resolve([]),
  listTeamMembers: () => Promise.resolve([]),
  createLabel: vi.fn(),
}));

vi.mock('../../api/templates', () => ({
  listTeamTemplates: () =>
    Promise.resolve({
      templates: [
        {
          id: 'tp-1',
          name: 'Launch',
          team_id: 't-1',
          scope: 'team',
          title: 'Launch: ',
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
          sub_issues: [
            { key: 's1', title: 'Write the notes', label_ids: [] },
            { key: 's2', title: 'Announce it', label_ids: [] },
          ],
        },
      ],
      default_template_id: 'tp-1',
    }),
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

/** The title box. */
const titleBox = (): HTMLElement =>
  screen.getByRole('textbox', { name: 'Title' });

/** Opens the dialog and waits for the template's rows to be drawn. */
const openDialog = async (): Promise<void> => {
  render(
    <WorkspaceContext.Provider value={workspace}>
      <CreateIssueDialog
        workspaceId="ws-1"
        teamId="t-1"
        estimateScale="off"
        statuses={[]}
        labels={[]}
        people={[]}
        onCreated={vi.fn()}
        onClose={vi.fn()}
      />
    </WorkspaceContext.Provider>
  );
  await screen.findByRole('textbox', { name: 'Sub-issue 1 title' });
};

/** Lets the editor arrive and gives it time to take focus. */
const editorArrives = async (): Promise<HTMLElement> => {
  held.arrive();
  const surface = await screen.findByRole(
    'textbox',
    { name: 'Description' },
    { timeout: EDITOR_LOAD_MS }
  );
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, FOCUS_SETTLE_MS));
  });
  return surface;
};

beforeEach(() => {
  held = holdEditor();
});

describe('while the description editor is loading', () => {
  it('focuses the description on arrival when that was the last thing asked for', async () => {
    const user = userEvent.setup();
    await openDialog();

    await user.click(
      screen.getByRole('button', { name: 'Remove sub-issue 1' })
    );

    expect(await editorArrives()).toHaveFocus();
  });

  it('keeps typing in the title after a row was removed', async () => {
    const user = userEvent.setup();
    await openDialog();

    await user.click(
      screen.getByRole('button', { name: 'Remove sub-issue 1' })
    );
    await user.type(titleBox(), 'v');
    const surface = await editorArrives();
    await user.keyboard('2');

    expect(titleBox()).toHaveValue('Launch: v2');
    expect(surface.textContent).toBe('');
  });

  it('keeps typing in the title after Enter asked for the description', async () => {
    const user = userEvent.setup();
    await openDialog();

    await user.type(titleBox(), 'v{Enter}2');
    const surface = await editorArrives();
    await user.keyboard('3');

    expect(titleBox()).toHaveValue('Launch: v23');
    expect(surface.textContent).toBe('');
  });

  it('keeps typing in a new sub-issue after a row was removed', async () => {
    const user = userEvent.setup();
    await openDialog();

    await user.click(
      screen.getByRole('button', { name: 'Remove sub-issue 1' })
    );
    await user.click(screen.getByRole('button', { name: 'Add sub-issues' }));
    const added = screen.getByRole('textbox', { name: 'Sub-issue 2 title' });
    await user.type(added, 'Tell');
    const surface = await editorArrives();
    await user.keyboard(' sales');

    expect(added).toHaveValue('Tell sales');
    expect(surface.textContent).toBe('');
  });
});

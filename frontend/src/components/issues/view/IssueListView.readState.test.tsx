/**
 * The list while the team config read behind its statuses, labels and people
 * is pending, failed and settled: a placeholder held invisible for 150 ms,
 * a loud error with a retry, and the rows once the read lands. Neither of
 * the first two shows the empty state.
 */

import { act, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { OrderedIssueRead } from '../../../api/issues';
import type { IssueCollection } from '../../../hooks/useIssueCollection';
import type { IssueContextState } from '../../../hooks/useIssueContext';
import {
  CreateIssueContext,
  type CreateIssueState,
} from '../../../hooks/useCreateIssue';
import {
  createShortcutRegistry,
  ShortcutRegistryContext,
} from '../../../hooks/useShortcuts';
import {
  defaultViewState,
  type IssueContext,
  type ViewState,
} from '../../../lib/issueView';
import IssueListView from './IssueListView';
import { READY_READ } from '../../../test/readState';
import type { ReadState } from '../../../lib/readState';
import { findPlaceholderText } from '@webbpulse/vitest-config/pending';

vi.mock(
  '../../../hooks/useProjectStatuses',
  () => import('../../../test/projectStatuses')
);

/** One issue in a status. */
const make = (id: string, statusId: string): OrderedIssueRead => ({
  id,
  workspace_id: 'ws-1',
  team_id: 'team-1',
  key: `ENG-${id}`,
  number: 1,
  title: `Issue ${id}`,
  body: null,
  status_id: statusId,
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
  created_by: 'user-1',
  created_at: '2026-09-17T00:00:00Z',
  updated_at: '2026-09-17T00:00:00Z',
  completed_at: '2026-01-01T00:00:00Z',
});

const context: IssueContext = {
  statuses: [
    {
      id: 'st-done',
      name: 'Done',
      category: 'completed',
      position: 0,
      team_id: 'team-1',
    },
  ],
  labels: [],
  people: [{ user_id: 'user-1', email: 'me@example.com', display_name: 'Me' }],
  projects: [],
  cycles: [],
  currentUserId: 'user-1',
};

/** The list's context state behind a team config read in `read`. */
const listsFor = (read: ReadState): IssueContextState => ({
  context,
  forTeam: () => context,
  isLoading: read.status === 'pending',
  read,
  createLabel: () => Promise.resolve(null),
});

/** Mounts the list over one issue with the team config read in `read`. */
const renderList = (read: ReadState) => {
  const creator: CreateIssueState = {
    open: vi.fn(),
    close: vi.fn(),
    isOpen: false,
    canCreate: true,
    request: null,
  };
  render(
    <MemoryRouter>
      <ShortcutRegistryContext.Provider value={createShortcutRegistry()}>
        <CreateIssueContext.Provider value={creator}>
          <IssueListView
            slug="mine"
            state={{ ...defaultViewState('list'), completed: 'all' }}
            onStateChange={vi.fn<(state: ViewState) => void>()}
            collection={{
              issues: [make('1', 'st-done')],
              isLoading: false,
              error: null,
              truncated: false,
              queryKey: ['issues'],
              update: vi.fn<IssueCollection['update']>(),
            }}
            lists={listsFor(read)}
            scaleFor={() => 'off'}
            createTeamId="team-1"
            canEdit
          />
        </CreateIssueContext.Provider>
      </ShortcutRegistryContext.Provider>
    </MemoryRouter>
  );
};

afterEach(() => {
  vi.useRealTimers();
});

describe('IssueListView while the team config read is pending', () => {
  it('holds the placeholder invisible, then shows it, and never the empty state', () => {
    vi.useFakeTimers();
    renderList({ status: 'pending', error: null, retry: vi.fn() });
    const placeholder = screen
      .getByRole('status', { name: 'Loading issues' })
      .closest('[data-pending]');
    expect(placeholder).toHaveAttribute('data-pending', 'held');
    act(() => {
      vi.advanceTimersByTime(150);
    });
    expect(placeholder).toHaveAttribute('data-pending', 'shown');
    expect(findPlaceholderText(document.body)).toEqual([]);
    expect(screen.queryByText(/No issues/)).not.toBeInTheDocument();
    expect(screen.queryByText('Issue 1')).not.toBeInTheDocument();
  });
});

describe('IssueListView when the team config read fails', () => {
  it('shows a loud error with a retry instead of rows or the empty state', () => {
    const retry = vi.fn();
    renderList({ status: 'error', error: new Error('Not Found'), retry });
    expect(screen.getByRole('alert')).toHaveTextContent(
      "Couldn't load the statuses, labels and members of these teams."
    );
    expect(
      screen.queryByRole('status', { name: 'Loading issues' })
    ).not.toBeInTheDocument();
    expect(screen.queryByText(/No issues/)).not.toBeInTheDocument();
    expect(screen.queryByText('Issue 1')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(retry).toHaveBeenCalledTimes(1);
  });
});

describe('IssueListView once the team config read lands', () => {
  it('draws the rows', () => {
    renderList(READY_READ);
    expect(screen.getByText('Issue 1')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(
      screen.queryByRole('status', { name: 'Loading issues' })
    ).not.toBeInTheDocument();
  });
});

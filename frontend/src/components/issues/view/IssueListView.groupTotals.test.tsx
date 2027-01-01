/**
 * A list read by status group shows a collapsed closed group's total before
 * its rows are read, shows none while the display options hide some closed
 * rows, and says nothing about sorting only the rows loaded so far.
 */

import { render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';
import type { OrderedIssueRead } from '../../../api/issues';
import type { IssueCollection } from '../../../hooks/useIssueCollection';
import type { IssueContextState } from '../../../hooks/useIssueContext';
import {
  createShortcutRegistry,
  ShortcutRegistryContext,
} from '../../../hooks/useShortcuts';
import {
  defaultViewState,
  type IssueContext,
  type ViewState,
} from '../../../lib/issueView';
import type { StatusGroupLoad } from '../../../lib/statusGroupLoading';
import IssueListView from './IssueListView';
import { READY_READ } from '../../../test/readState';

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
      id: 'st-todo',
      name: 'Todo',
      category: 'unstarted',
      position: 0,
      team_id: 'team-1',
    },
    {
      id: 'st-done',
      name: 'Done',
      category: 'completed',
      position: 1,
      team_id: 'team-1',
    },
  ],
  labels: [],
  people: [{ user_id: 'user-1', email: 'me@example.com', display_name: 'Me' }],
  projects: [],
  cycles: [],
  currentUserId: 'user-1',
};

const lists: IssueContextState = {
  context,
  forTeam: () => context,
  isLoading: false,
  read: READY_READ,
  createLabel: () => Promise.resolve(null),
};

/**
 * One status group's paging.
 *
 * @param overrides - The fields to set.
 * @returns The paging.
 */
const load = (overrides: Partial<StatusGroupLoad>): StatusGroupLoad => ({
  requested: true,
  total: 200,
  totalIsLowerBound: false,
  loadedCount: 1,
  hasMore: true,
  isFetching: false,
  error: null,
  fetchNext: vi.fn(),
  ...overrides,
});

/**
 * Mounts a list with Todo read and Done only counted.
 *
 * @param state - The view fields to set.
 * @param paging - The collection's paging, by status group unless given.
 */
const renderList = (
  state: Partial<ViewState> = {},
  paging: Pick<IssueCollection, 'groups' | 'more'> = {
    groups: new Map([
      ['st-todo', load({})],
      ['st-done', load({ requested: false, total: 1240, loadedCount: 0 })],
    ]),
  }
): void => {
  render(
    <MemoryRouter>
      <ShortcutRegistryContext.Provider value={createShortcutRegistry()}>
        <IssueListView
          slug="mine"
          state={{
            ...defaultViewState('list'),
            groupBy: 'status',
            ...state,
          }}
          onStateChange={vi.fn()}
          collection={{
            issues: [make('1', 'st-todo')],
            isLoading: false,
            error: null,
            queryKey: ['issues'],
            update: vi.fn<IssueCollection['update']>(),
            ...paging,
          }}
          lists={lists}
          folds={{
            collapsed: new Set(['completed:done']),
            onToggle: vi.fn(),
            onSet: vi.fn(),
          }}
          scaleFor={() => 'off'}
          canEdit={false}
        />
      </ShortcutRegistryContext.Provider>
    </MemoryRouter>
  );
};

/** The Done group. */
const done = (): HTMLElement => screen.getByRole('region', { name: 'Done' });

describe('IssueListView closed group totals', () => {
  it('shows the total of a collapsed closed group not read yet', () => {
    renderList();

    expect(within(done()).getByText('1,240')).toBeInTheDocument();
  });

  it('shows no total while the display options hide closed rows', () => {
    renderList({ completed: 'past_week' });

    expect(within(done()).queryByText('1,240')).toBeNull();
  });

  it('says nothing about sorting the loaded rows alone', () => {
    renderList({}, { more: load({ unread: { 'st-todo': 199 } }) });

    expect(screen.queryByText(/sorts the issues loaded so far/)).toBeNull();
  });
});

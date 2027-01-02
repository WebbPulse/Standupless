/**
 * A list read by status group shows a collapsed closed group's total before
 * its rows are read, shows none while the display options hide some closed
 * rows, and says nothing about sorting only the rows loaded so far.
 */

import { cleanup, render, screen, within } from '@testing-library/react';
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
 * @param rows - The issues read.
 * @param folded - The folded groups.
 */
const renderList = (
  state: Partial<ViewState> = {},
  paging: Pick<IssueCollection, 'groups' | 'more'> = {
    groups: new Map([
      ['st-todo', load({})],
      ['st-done', load({ requested: false, total: 1240, loadedCount: 0 })],
    ]),
  },
  rows: OrderedIssueRead[] = [make('1', 'st-todo')],
  folded: string[] = ['completed:done']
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
            issues: rows,
            isLoading: false,
            error: null,
            queryKey: ['issues'],
            update: vi.fn<IssueCollection['update']>(),
            ...paging,
          }}
          lists={lists}
          folds={{
            collapsed: new Set(folded),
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

describe('IssueListView places while the display options hide rows', () => {
  /** The position and set size each drawn row announces, by issue id. */
  const places = (): Record<string, string> =>
    Object.fromEntries(
      [...document.querySelectorAll<HTMLElement>('[data-row-id]')].map(
        (row) => [
          row.dataset['rowId'] ?? '',
          `${row.getAttribute('aria-posinset')}/${row.getAttribute('aria-setsize')}`,
        ]
      )
    );

  const withSubs: OrderedIssueRead[] = [
    make('1', 'st-todo'),
    { ...make('2', 'st-todo'), parent_id: '1' },
    { ...make('3', 'st-todo'), parent_id: '1' },
    make('4', 'st-todo'),
  ];
  const closed: OrderedIssueRead[] = [
    { ...make('1', 'st-done'), completed_at: new Date().toISOString() },
    { ...make('2', 'st-done'), completed_at: '2020-01-01T00:00:00Z' },
  ];

  /**
   * One status group's paging, with more to read unless it has ended.
   *
   * @param statusId - The status.
   * @param loadedCount - How many of its rows are read.
   * @param hasMore - False once it is read to the end.
   * @returns The collection's paging.
   */
  const groupOf = (
    statusId: string,
    loadedCount: number,
    hasMore = true
  ): Pick<IssueCollection, 'groups'> => ({
    groups: new Map([
      [
        statusId,
        load({ loadedCount, hasMore, total: hasMore ? 200 : loadedCount }),
      ],
    ]),
  });

  it.each(['list', 'board'] as const)(
    'gives no size in a %s with sub-issues hidden until the group is read',
    (layout) => {
      const state = { layout, showSubIssues: false };
      renderList(state, groupOf('st-todo', 4), withSubs);
      expect(places()).toEqual({ '4': '1/-1', '1': '2/-1' });
      cleanup();

      renderList(state, groupOf('st-todo', 4, false), withSubs);

      expect(places()).toEqual({ '4': '1/2', '1': '2/2' });
    }
  );

  it.each(['list', 'board'] as const)(
    'gives no size in a %s with older closed issues hidden until the group is read',
    (layout) => {
      const state = { layout, completed: 'past_week' } as const;
      renderList(state, groupOf('st-done', 2), closed, []);
      expect(places()).toEqual({ '1': '1/-1' });
      cleanup();

      renderList(state, groupOf('st-done', 2, false), closed, []);

      expect(places()).toEqual({ '1': '1/1' });
    }
  );

  it('gives no size in a list with no grouping while rows are left', () => {
    renderList(
      { groupBy: 'none', showSubIssues: false },
      { more: load({ loadedCount: 4 }) },
      withSubs
    );

    expect(places()).toEqual({ '4': '1/-1', '1': '2/-1' });
  });

  it('keeps the size of an open column when only closed issues are hidden', () => {
    renderList(
      { layout: 'board', completed: 'past_week' },
      groupOf('st-todo', 1)
    );

    expect(places()).toEqual({ '1': '1/200' });
  });
});

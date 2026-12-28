/**
 * The count a group header shows on a list read as one query: page one's
 * exact count for the group while later pages are unread, "N+" for a grouping
 * page one does not count, and the rows held once the whole list is read.
 */

import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import type { OrderedIssueRead } from '../../../api/issues';
import {
  defaultViewState,
  type IssueContext,
  type ViewState,
} from '../../../lib/issueView';
import type { StatusGroupLoad } from '../../../lib/statusGroupLoading';
import { IssueViewEnvContext, type IssueViewEnv } from './IssueViewContext';
import { GroupFigure } from './ListRows';

/**
 * An issue assigned as given.
 *
 * @param id - The issue id.
 * @param assigneeId - Its assignee, or null.
 * @returns The issue.
 */
const issue = (id: string, assigneeId: string | null): OrderedIssueRead => ({
  id,
  workspace_id: 'ws-1',
  team_id: 'team-1',
  key: `ENG-${id}`,
  number: 1,
  title: id,
  body: null,
  status_id: 'st-todo',
  priority: 'none',
  assignee_id: assigneeId,
  label_ids: [],
  estimate: null,
  start_date: null,
  due_date: null,
  parent_id: null,
  cycle_id: null,
  project_id: null,
  progress: { total: 0, completed: 0 },
  created_by: 'user-1',
  created_at: '2026-12-01T00:00:00Z',
  updated_at: '2026-12-01T00:00:00Z',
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
  ],
  labels: [],
  people: [],
  projects: [],
  cycles: [],
};

/** Three teams that all use the one workspace Todo status. */
const sharedContext: IssueContext = {
  ...context,
  statuses: ['team-1', 'team-2', 'team-3'].map((teamId) => ({
    id: 'st-todo',
    name: 'Todo',
    category: 'unstarted',
    position: 0,
    team_id: teamId,
  })),
};

/**
 * The paging of a list read as one query.
 *
 * @param overrides - The fields to set.
 * @returns The paging.
 */
const listLoad = (overrides: Partial<StatusGroupLoad>): StatusGroupLoad => ({
  requested: true,
  total: 500,
  totalIsLowerBound: false,
  loadedCount: 50,
  hasMore: true,
  isFetching: false,
  error: null,
  fetchNext: vi.fn(),
  ...overrides,
});

/**
 * Renders one group header's figure.
 *
 * @param state - The view's grouping.
 * @param load - The list's paging.
 * @param groupKey - The group's key.
 * @param issues - The group's rows held.
 * @param shown - The lists the view draws from.
 */
const renderFigure = (
  state: Partial<ViewState>,
  load: StatusGroupLoad,
  groupKey: string,
  issues: OrderedIssueRead[],
  shown: IssueContext = context
): void => {
  const env: IssueViewEnv = {
    slug: 'acme',
    state: { ...defaultViewState(), ...state },
    context: shown,
    forTeam: () => shown,
    scaleFor: () => 'off',
    canEdit: false,
    update: vi.fn(),
    createLabel: () => Promise.resolve(null),
    focusedId: null,
    selected: new Set(),
    selectable: false,
    peekedKey: null,
    focus: vi.fn(),
    toggleSelected: vi.fn(),
    peek: vi.fn(),
    listLoad: load,
  };
  render(
    <IssueViewEnvContext.Provider value={env}>
      <GroupFigure issues={issues} groupKey={groupKey} />
    </IssueViewEnvContext.Provider>
  );
};

describe('GroupFigure on a list read as one query', () => {
  it('counts an assignee group past the rows loaded', () => {
    renderFigure(
      { groupBy: 'assignee' },
      listLoad({ unread: { 'user-1': 40, none: 7 } }),
      'user-1',
      [issue('a', 'user-1'), issue('b', 'user-1')]
    );

    expect(screen.getByText('42')).toBeInTheDocument();
  });

  it('counts the unassigned group under none', () => {
    renderFigure(
      { groupBy: 'assignee' },
      listLoad({ unread: { 'user-1': 40, none: 7 } }),
      'none',
      [issue('c', null)]
    );

    expect(screen.getByText('8')).toBeInTheDocument();
  });

  it('counts a status group from every status id it merges', () => {
    renderFigure(
      { groupBy: 'status' },
      listLoad({ unread: { 'st-todo': 9 } }),
      'unstarted:todo',
      [issue('a', null)]
    );

    expect(screen.getByText('10')).toBeInTheDocument();
  });

  it('counts a status several teams share once', () => {
    renderFigure(
      { groupBy: 'status' },
      listLoad({ unread: { 'st-todo': 9 } }),
      'unstarted:todo',
      [issue('a', null)],
      sharedContext
    );

    expect(screen.getByText('10')).toBeInTheDocument();
  });

  it('shows a floor for a grouping page one does not count', () => {
    renderFigure(
      { groupBy: 'priority' },
      listLoad({ unread: { 'st-todo': 9 } }),
      'none',
      [issue('a', null), issue('b', null)]
    );

    expect(screen.getByText('2+')).toBeInTheDocument();
  });

  it('shows the rows held once the list is read whole', () => {
    renderFigure(
      { groupBy: 'assignee' },
      listLoad({ unread: { 'user-1': 3 }, hasMore: false }),
      'user-1',
      [issue('a', 'user-1')]
    );

    expect(screen.getByText('1')).toBeInTheDocument();
  });
});

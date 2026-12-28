/**
 * The loading row of a list read as one query stands inside an open group
 * that still has rows to read, never under a collapsed one, and rows of a
 * group the list does not draw yet are asked for without a placeholder.
 */

import { render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';
import type { OrderedIssueRead } from '../../../api/issues';
import {
  defaultViewState,
  type IssueContext,
  type ViewState,
} from '../../../lib/issueView';
import type { StatusGroupLoad } from '../../../lib/statusGroupLoading';
import { IssueViewEnvContext, type IssueViewEnv } from './IssueViewContext';
import { ListRows, type IssueSection } from './ListRows';

/**
 * An issue in a status.
 *
 * @param n - The issue's number.
 * @param statusId - Its status.
 * @returns The issue.
 */
const issue = (n: number, statusId: string): OrderedIssueRead => ({
  id: `iss-${n}`,
  workspace_id: 'ws-1',
  team_id: 'team-1',
  key: `ENG-${n}`,
  number: n,
  title: `Issue ${n}`,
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
    {
      id: 'st-done',
      name: 'Done',
      category: 'completed',
      position: 1,
      team_id: 'team-1',
    },
  ],
  labels: [],
  people: [],
  projects: [],
  cycles: [],
};

const TODO = 'unstarted:todo';
const DONE = 'completed:done';

/** Todo and Done with one row each. */
const sections: IssueSection[] = [
  {
    group: {
      key: TODO,
      field: 'status',
      label: 'Todo',
      category: 'unstarted',
      issues: [issue(1, 'st-todo')],
    },
    subs: null,
  },
  {
    group: {
      key: DONE,
      field: 'status',
      label: 'Done',
      category: 'completed',
      issues: [issue(2, 'st-done')],
    },
    subs: null,
  },
];

/**
 * Draws Todo and Done while a page of the list is being read.
 *
 * @param unread - The rows page one counted and no page has read.
 * @param collapsed - The collapsed groups.
 * @param overrides - The paging fields to set.
 * @param state - The view fields to set.
 * @returns The rendered list's container.
 */
const draw = (
  unread: Record<string, number> | null,
  collapsed: readonly string[],
  overrides: Partial<StatusGroupLoad> = {},
  state: Partial<ViewState> = {}
): HTMLElement => {
  const env: IssueViewEnv = {
    slug: 'acme',
    state: { ...defaultViewState(), groupBy: 'status', ...state },
    context,
    forTeam: () => context,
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
    listLoad: {
      requested: true,
      total: 100,
      totalIsLowerBound: false,
      loadedCount: 2,
      hasMore: true,
      isFetching: true,
      error: null,
      fetchNext: vi.fn(),
      unread,
      ...overrides,
    },
  };
  return render(
    <MemoryRouter>
      <IssueViewEnvContext.Provider value={env}>
        <ListRows
          sections={sections}
          collapsed={new Set(collapsed)}
          onToggle={vi.fn()}
          nest
        />
      </IssueViewEnvContext.Provider>
    </MemoryRouter>
  ).container;
};

/**
 * The names of the groups the feet stand in, null for a foot in no group.
 *
 * @param container - The rendered list.
 * @returns One name per foot, in order.
 */
const footGroups = (container: HTMLElement): (string | null)[] =>
  [...container.querySelectorAll('[data-group-foot]')].map(
    (foot) => foot.closest('section')?.getAttribute('aria-label') ?? null
  );

describe('ListRows loading row', () => {
  it('stands in the open group with rows to read, not under a collapsed one', () => {
    const container = draw({ 'st-todo': 5, 'st-done': 90 }, [DONE]);

    expect(footGroups(container)).toEqual(['Todo']);
    expect(
      container.querySelector('[data-group-foot]')?.childElementCount
    ).toBe(1);
  });

  it('shows none once only a collapsed group has rows to read', () => {
    expect(footGroups(draw({ 'st-todo': 0, 'st-done': 90 }, [DONE]))).toEqual(
      []
    );
  });

  it('stands in the last open group where page one counted none', () => {
    expect(footGroups(draw(null, [DONE]))).toEqual(['Todo']);
  });

  it('offers the retry once, inside an open group', () => {
    draw({ 'st-todo': 5, 'st-done': 90 }, [], {
      isFetching: false,
      error: new Error('offline'),
    });

    expect(screen.getAllByRole('button', { name: 'Retry' })).toHaveLength(1);
    expect(
      within(screen.getByRole('region', { name: 'Todo' })).getByRole('button', {
        name: 'Retry',
      })
    ).toBeInTheDocument();
  });

  it('asks for a group not drawn yet without a placeholder', () => {
    const container = draw({ 'st-todo': 0, 'st-review': 4 }, [TODO, DONE]);

    expect(footGroups(container)).toEqual([null]);
    expect(
      container.querySelector('[data-group-foot]')?.childElementCount
    ).toBe(0);
  });
});

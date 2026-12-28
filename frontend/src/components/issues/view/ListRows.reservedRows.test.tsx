/**
 * A list group holds the height of the rows it has yet to read, so loading a
 * page changes no group's height and moves no group below it, and holds
 * nothing where its total is only a floor.
 */

import { render } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';
import type { OrderedIssueRead } from '../../../api/issues';
import {
  defaultViewState,
  type IssueContext,
  type IssueGroup,
  type ViewState,
} from '../../../lib/issueView';
import type { StatusGroupLoad } from '../../../lib/statusGroupLoading';
import { IssueViewEnvContext, type IssueViewEnv } from './IssueViewContext';
import { ListRows } from './ListRows';

/**
 * An issue in Todo, assigned as given.
 *
 * @param n - The issue's number.
 * @param assigneeId - Its assignee, or null.
 * @returns The issue.
 */
const issue = (
  n: number,
  assigneeId: string | null = null
): OrderedIssueRead => ({
  id: `iss-${n}`,
  workspace_id: 'ws-1',
  team_id: 'team-1',
  key: `ENG-${n}`,
  number: n,
  title: `Issue ${n}`,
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

/**
 * The first n issues.
 *
 * @param n - How many.
 * @param assigneeId - Their assignee, or null.
 * @returns The issues.
 */
const issues = (
  n: number,
  assigneeId: string | null = null
): OrderedIssueRead[] =>
  Array.from({ length: n }, (_, index) => issue(index + 1, assigneeId));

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
 * A group's or a list's paging.
 *
 * @param overrides - The fields to set.
 * @returns The paging.
 */
const paging = (overrides: Partial<StatusGroupLoad>): StatusGroupLoad => ({
  requested: true,
  total: 250,
  totalIsLowerBound: false,
  loadedCount: 0,
  hasMore: true,
  isFetching: false,
  error: null,
  fetchNext: vi.fn(),
  ...overrides,
});

/**
 * The list's env for a grouping and its paging.
 *
 * @param state - The view's grouping.
 * @param loads - The status group paging, or the one-query paging.
 * @param shown - The lists the view draws from.
 * @returns The env.
 */
const envFor = (
  state: Partial<ViewState>,
  loads: { group?: StatusGroupLoad; list?: StatusGroupLoad },
  shown: IssueContext = context
): IssueViewEnv => ({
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
  ...(loads.group === undefined ? {} : { groupLoad: () => loads.group }),
  ...(loads.list === undefined ? {} : { listLoad: loads.list }),
});

/**
 * Draws one group's rows.
 *
 * @param env - The list's env.
 * @param group - The group.
 * @returns The rendered list's container and a rerender for a new env and group.
 */
const draw = (env: IssueViewEnv, group: IssueGroup) => {
  const tree = (nextEnv: IssueViewEnv, nextGroup: IssueGroup) => (
    <MemoryRouter>
      <IssueViewEnvContext.Provider value={nextEnv}>
        <ListRows
          sections={[{ group: nextGroup, subs: null }]}
          collapsed={new Set()}
          onToggle={vi.fn()}
        />
      </IssueViewEnvContext.Provider>
    </MemoryRouter>
  );
  const view = render(tree(env, group));
  return {
    container: view.container,
    rerender: (nextEnv: IssueViewEnv, nextGroup: IssueGroup) => {
      view.rerender(tree(nextEnv, nextGroup));
    },
  };
};

/**
 * How many rows a list draws plus how many it holds space for.
 *
 * @param container - The rendered list.
 * @returns The drawn rows and the reserved rows.
 */
const heightInRows = (
  container: HTMLElement
): { drawn: number; reserved: number } => ({
  drawn: container.querySelectorAll('ul > [data-issue-row], ul > li').length,
  reserved: [
    ...container.querySelectorAll<HTMLElement>('[data-reserved-rows]'),
  ].reduce((sum, node) => sum + Number(node.dataset['reservedRows']), 0),
});

const todo = (rows: OrderedIssueRead[]): IssueGroup => ({
  key: 'unstarted:todo',
  field: 'status',
  label: 'Todo',
  category: 'unstarted',
  issues: rows,
});

describe('ListRows reserving rows not read yet', () => {
  it('holds a status group at its total height as its pages land', () => {
    const state = { groupBy: 'status' as const };
    const view = draw(
      envFor(state, { group: paging({ loadedCount: 3 }) }),
      todo(issues(3))
    );
    expect(heightInRows(view.container)).toEqual({ drawn: 3, reserved: 247 });

    view.rerender(
      envFor(state, { group: paging({ loadedCount: 5 }) }),
      todo(issues(5))
    );

    expect(heightInRows(view.container)).toEqual({ drawn: 5, reserved: 245 });
  });

  it('holds nothing for a group whose total is a floor', () => {
    const view = draw(
      envFor(
        { groupBy: 'status' },
        { group: paging({ loadedCount: 3, totalIsLowerBound: true }) }
      ),
      todo(issues(3))
    );

    expect(heightInRows(view.container).reserved).toBe(0);
  });

  it('holds nothing once the group has ended', () => {
    const view = draw(
      envFor(
        { groupBy: 'status' },
        { group: paging({ loadedCount: 3, total: 3, hasMore: false }) }
      ),
      todo(issues(3))
    );

    expect(heightInRows(view.container).reserved).toBe(0);
  });

  it('holds a group of a list read as one query at its counted height', () => {
    const view = draw(
      envFor(
        { groupBy: 'assignee' },
        { list: paging({ loadedCount: 2, unread: { 'user-1': 40 } }) }
      ),
      {
        key: 'user-1',
        field: 'assignee',
        label: 'Ada',
        issues: issues(2, 'user-1'),
      }
    );

    expect(heightInRows(view.container)).toEqual({ drawn: 2, reserved: 40 });
  });

  it('holds a status several teams share at one height as pages land', () => {
    const state = { groupBy: 'status' as const };
    const view = draw(
      envFor(
        state,
        { list: paging({ loadedCount: 2, unread: { 'st-todo': 40 } }) },
        sharedContext
      ),
      todo(issues(2))
    );
    expect(heightInRows(view.container)).toEqual({ drawn: 2, reserved: 40 });

    view.rerender(
      envFor(
        state,
        { list: paging({ loadedCount: 5, unread: { 'st-todo': 37 } }) },
        sharedContext
      ),
      todo(issues(5))
    );

    expect(heightInRows(view.container)).toEqual({ drawn: 5, reserved: 37 });
  });

  it('holds the rows read but not drawn yet by the progressive fill', () => {
    const view = draw(
      envFor(
        { groupBy: 'status' },
        { group: paging({ loadedCount: 90, total: 90, hasMore: false }) }
      ),
      todo(issues(90))
    );

    const { drawn, reserved } = heightInRows(view.container);
    expect(drawn).toBeLessThan(90);
    expect(drawn + reserved).toBe(90);
  });
});

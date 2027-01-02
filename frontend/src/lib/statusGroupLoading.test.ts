/**
 * A grouped issue list pages each status group off its own index: the plan
 * names which groups to read and in what order, and each group's query is
 * the list's filters narrowed to its one status.
 */

import { describe, expect, it } from 'vitest';
import type { IssueListFilters } from '../api/issues';
import {
  closedGroupTotalQuery,
  groupLoadCount,
  pagesByStatusGroup,
  statusGroupPlan,
  statusGroupQuery,
  viewGroupsByStatus,
  type PlannedStatus,
  type StatusGroupLoad,
} from './statusGroupLoading';

/** A team workflow with every category, listed out of position order. */
const STATUSES: PlannedStatus[] = [
  { id: 'done', category: 'completed', position: 5 },
  { id: 'todo', category: 'unstarted', position: 2 },
  { id: 'backlog', category: 'backlog', position: 1 },
  { id: 'review', category: 'started', position: 4 },
  { id: 'doing', category: 'started', position: 3 },
  { id: 'canceled', category: 'cancelled', position: 6 },
];

/** A one-team list's query. */
const TEAM_QUERY: IssueListFilters = {
  team_id: 'team-1',
  sort: 'priority_desc',
};

/**
 * A group's paging with the given fields over an unread default.
 *
 * @param overrides - The fields to set.
 * @returns The group's paging.
 */
const load = (overrides: Partial<StatusGroupLoad>): StatusGroupLoad => ({
  requested: false,
  total: null,
  totalIsLowerBound: false,
  loadedCount: 0,
  hasMore: true,
  isFetching: false,
  error: null,
  fetchNext: () => undefined,
  ...overrides,
});

describe('statusGroupPlan', () => {
  it('reads started, then unstarted, then backlog, and defers the closed groups', () => {
    expect(statusGroupPlan(TEAM_QUERY, STATUSES)).toEqual({
      active: ['doing', 'review', 'todo', 'backlog'],
      deferred: ['done', 'canceled'],
    });
  });

  it('reads only the statuses the list filters admit', () => {
    expect(
      statusGroupPlan(
        { ...TEAM_QUERY, status_category: ['started', 'canceled'] },
        STATUSES
      )
    ).toEqual({ active: ['doing', 'review'], deferred: ['canceled'] });
    expect(
      statusGroupPlan(
        {
          ...TEAM_QUERY,
          status_id_not: ['review'],
          status_category_not: 'completed',
        },
        STATUSES
      )
    ).toEqual({ active: ['doing', 'todo', 'backlog'], deferred: ['canceled'] });
    expect(
      statusGroupPlan({ ...TEAM_QUERY, status_id: ['todo', 'done'] }, STATUSES)
    ).toEqual({ active: ['todo'], deferred: ['done'] });
  });

  it('answers null for a list that spans more than one status partition', () => {
    expect(statusGroupPlan({ team_id_in: ['a', 'b'] }, STATUSES)).toBeNull();
    expect(
      statusGroupPlan({ ...TEAM_QUERY, match: 'any' }, STATUSES)
    ).toBeNull();
    expect(
      statusGroupPlan({ ...TEAM_QUERY, include_archived: true }, STATUSES)
    ).toBeNull();
    expect(
      statusGroupPlan({ ...TEAM_QUERY, include_sub_teams: true }, STATUSES)
    ).toBeNull();
  });
});

describe('pagesByStatusGroup', () => {
  it('pages a one-team list whose spanning flags are off', () => {
    expect(pagesByStatusGroup({ ...TEAM_QUERY, include_triage: false })).toBe(
      true
    );
    expect(pagesByStatusGroup({ team_id: '' })).toBe(false);
    expect(pagesByStatusGroup({ ...TEAM_QUERY, include_triage: true })).toBe(
      false
    );
  });
});

describe('statusGroupQuery', () => {
  it('replaces the status filters with the group and keeps the rest', () => {
    expect(
      statusGroupQuery(
        {
          ...TEAM_QUERY,
          status_category: 'started',
          status_id_not: ['x'],
          assignee_id: 'user-1',
          completed_by_recency: true,
        },
        'doing',
        false
      )
    ).toEqual({
      team_id: 'team-1',
      sort: 'priority_desc',
      assignee_id: 'user-1',
      status_id: 'doing',
    });
  });

  it('keeps the closed-by-recency order for a closed group', () => {
    expect(
      statusGroupQuery(
        { ...TEAM_QUERY, completed_by_recency: true },
        'done',
        true
      )
    ).toMatchObject({ status_id: 'done', completed_by_recency: true });
  });
});

describe('closedGroupTotalQuery', () => {
  it('asks for one row of the group, whatever the list sorts by', () => {
    expect(
      closedGroupTotalQuery(
        {
          team_id: 'team-1',
          sort: 'priority_desc',
          reverse: true,
          completed_by_recency: true,
          status_category_not: ['backlog'],
        },
        'done'
      )
    ).toEqual({ team_id: 'team-1', status_id: 'done', limit: 1 });
  });

  it('counts nothing for a list filtered by more than its statuses', () => {
    expect(
      closedGroupTotalQuery({ team_id: 'team-1', assignee_id: 'u1' }, 'done')
    ).toBeNull();
    expect(
      closedGroupTotalQuery({ team_id: 'team-1', q: 'cache' }, 'done')
    ).toBeNull();
    expect(closedGroupTotalQuery({ sort: 'updated_desc' }, 'done')).toBeNull();
  });
});

describe('viewGroupsByStatus', () => {
  it('holds for a list grouped by status and a plain board', () => {
    expect(viewGroupsByStatus({ layout: 'list', groupBy: 'status' })).toBe(
      true
    );
    expect(viewGroupsByStatus({ layout: 'board', groupBy: 'none' })).toBe(true);
    expect(viewGroupsByStatus({ layout: 'list', groupBy: 'none' })).toBe(false);
    expect(viewGroupsByStatus({ layout: 'board', groupBy: 'assignee' })).toBe(
      false
    );
  });
});

describe('groupLoadCount', () => {
  it('shows nothing for a group not read yet', () => {
    expect(groupLoadCount(load({}))).toBeNull();
  });

  it('shows the total of a group counted but not read yet', () => {
    expect(groupLoadCount(load({ total: 1240 }))).toBe('1,240');
    expect(groupLoadCount(load({ total: 0 }))).toBe('0');
  });

  it('shows the exact total once page one counted it', () => {
    expect(
      groupLoadCount(
        load({ requested: true, total: 240, loadedCount: 100, hasMore: true })
      )
    ).toBe('240');
  });

  it('shows a floor with a plus', () => {
    expect(
      groupLoadCount(
        load({
          requested: true,
          total: 1000,
          totalIsLowerBound: true,
          loadedCount: 100,
        })
      )
    ).toBe('1,000+');
  });
});

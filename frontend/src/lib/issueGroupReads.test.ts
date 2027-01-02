/**
 * Grouped reads page each status group on its own: a run resumes from the
 * group's cursor, concurrent page ones draw as they land, and a delta folds
 * in only when the rows held can place every change.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { IssueListFilters, OrderedIssueRead } from '../api/issues';
import type { IssueListRead, StatusRead } from '../types/Api';
import { countedKeysOf, listGroupCount } from './groupTotals';
import {
  deltaEffect,
  foldGroupDelta,
  readClosedTotals,
  readGroupRun,
  readGroups,
  readPageRun,
  recountUnread,
  withGroupRun,
  withListPage,
  type GroupedRows,
  type GroupsRead,
} from './issueGroupReads';

const listIssues =
  vi.fn<
    (workspaceId: string, query: IssueListFilters) => Promise<IssueListRead>
  >();

vi.mock('../api/issues', () => ({
  NONE: 'none',
  listIssues: (workspaceId: string, query: IssueListFilters) =>
    listIssues(workspaceId, query),
}));

/**
 * An issue in the given status.
 *
 * @param id - The issue id.
 * @param statusId - Its status.
 * @returns The issue.
 */
const issue = (id: string, statusId: string): OrderedIssueRead => ({
  id,
  workspace_id: 'ws-1',
  team_id: 'team-1',
  key: `ENG-${id}`,
  number: 1,
  title: id,
  body: null,
  status_id: statusId,
  priority: 'medium',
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

const QUERY: IssueListFilters = { team_id: 'team-1', sort: 'priority_desc' };
const signal = new AbortController().signal;

beforeEach(() => {
  listIssues.mockReset();
});

describe('readGroupRun', () => {
  it('reads page one with its count and the delta cursor', async () => {
    listIssues.mockResolvedValue({
      issues: [issue('a', 'doing')],
      next_cursor: 'c1',
      synced_at: '2026-12-17T00:00:00Z',
      total: 140,
      total_is_lower_bound: false,
    });

    const run = await readGroupRun(
      'ws-1',
      { ...QUERY, status_category: 'started' },
      { statusId: 'doing', from: null, pages: 1, closed: false },
      100,
      signal
    );

    expect(listIssues).toHaveBeenCalledWith('ws-1', {
      team_id: 'team-1',
      sort: 'priority_desc',
      status_id: 'doing',
      limit: 100,
    });
    expect(run).toEqual({
      statusId: 'doing',
      issues: [issue('a', 'doing')],
      group: { cursor: 'c1', pages: 1, total: 140, totalIsLowerBound: false },
      syncedAt: '2026-12-17T00:00:00Z',
    });
  });

  it('resumes from the held cursor and keeps the count page one gave', async () => {
    listIssues.mockResolvedValue({
      issues: [issue('b', 'doing')],
      next_cursor: null,
    });

    const run = await readGroupRun(
      'ws-1',
      QUERY,
      {
        statusId: 'doing',
        from: { cursor: 'c1', pages: 1, total: 140, totalIsLowerBound: false },
        pages: 1,
        closed: false,
      },
      100,
      signal
    );

    expect(listIssues.mock.calls[0]?.[1]).toMatchObject({ cursor: 'c1' });
    expect(run.group).toEqual({
      cursor: null,
      pages: 2,
      total: 140,
      totalIsLowerBound: false,
    });
    expect(run.syncedAt).toBeNull();
  });

  it('stops a multi-page run at the group end', async () => {
    listIssues.mockResolvedValue({ issues: [], next_cursor: null });

    await readGroupRun(
      'ws-1',
      QUERY,
      { statusId: 'doing', from: null, pages: 3, closed: false },
      100,
      signal
    );

    expect(listIssues).toHaveBeenCalledTimes(1);
  });
});

describe('readGroups', () => {
  it('sends every page one at once and draws the groups that land first', async () => {
    const resolvers = new Map<string, (page: IssueListRead) => void>();
    listIssues.mockImplementation(
      (_workspaceId, query) =>
        new Promise((resolve) => {
          resolvers.set(String(query.status_id), resolve);
        })
    );
    const partials: GroupsRead[] = [];
    const read = readGroups(
      'ws-1',
      QUERY,
      [
        { statusId: 'doing', from: null, pages: 1, closed: false },
        { statusId: 'todo', from: null, pages: 1, closed: false },
      ],
      100,
      signal,
      (partial) => partials.push(partial)
    );

    await vi.waitFor(() => {
      expect(resolvers.size).toBe(2);
    });
    expect(listIssues.mock.calls.map(([, query]) => query.status_id)).toEqual([
      'doing',
      'todo',
    ]);
    resolvers.get('todo')?.({
      issues: [issue('t', 'todo')],
      next_cursor: null,
      synced_at: '2026-12-17T00:00:02Z',
    });
    await vi.waitFor(() => {
      expect(partials).toHaveLength(1);
    });
    expect(partials[0]?.issues.map((row) => row.id)).toEqual(['t']);
    resolvers.get('doing')?.({
      issues: [issue('d', 'doing')],
      next_cursor: 'c1',
      synced_at: '2026-12-17T00:00:01Z',
    });

    const whole = await read;
    expect(whole.issues.map((row) => row.id)).toEqual(['d', 't']);
    expect(whole.syncedAt).toBe('2026-12-17T00:00:01Z');
    expect(Object.keys(whole.groups)).toEqual(['doing', 'todo']);
    expect(partials).toHaveLength(1);
  });
});

describe('withGroupRun', () => {
  it('replaces rows read again and appends the new ones', () => {
    const held: GroupedRows = {
      issues: [issue('a', 'doing'), issue('t', 'todo')],
      groups: {},
    };
    const next = withGroupRun(held, {
      statusId: 'doing',
      issues: [
        { ...issue('a', 'doing'), title: 'renamed' },
        issue('b', 'doing'),
      ],
      group: { cursor: null, pages: 2, total: 2, totalIsLowerBound: false },
      syncedAt: null,
    });

    expect(next.issues.map((row) => [row.id, row.title])).toEqual([
      ['t', 't'],
      ['a', 'renamed'],
      ['b', 'b'],
    ]);
    expect(next.groups['doing']?.pages).toBe(2);
  });
});

describe('foldGroupDelta', () => {
  const held: GroupedRows = {
    issues: [issue('a', 'doing'), issue('b', 'doing'), issue('t', 'todo')],
    groups: {
      doing: { cursor: null, pages: 1, total: 2, totalIsLowerBound: false },
      todo: { cursor: 'c', pages: 1, total: 1000, totalIsLowerBound: true },
    },
  };

  it('moves a row and its count between read groups', () => {
    const folded = foldGroupDelta(held, [issue('a', 'todo')], []);

    expect(folded?.issues.find((row) => row.id === 'a')?.status_id).toBe(
      'todo'
    );
    expect(folded?.groups['doing']?.total).toBe(1);
    expect(folded?.groups['todo']?.total).toBe(1000);
  });

  it('drops a row that moves to a group not read', () => {
    const folded = foldGroupDelta(held, [issue('b', 'done')], []);

    expect(folded?.issues.map((row) => row.id)).toEqual(['a', 't']);
    expect(folded?.groups['doing']?.total).toBe(1);
  });

  it('moves the count of a closed group that is only counted', () => {
    const counted: GroupedRows = {
      ...held,
      closedTotals: { done: { total: 7, totalIsLowerBound: false } },
    };

    const folded = foldGroupDelta(counted, [issue('b', 'done')], []);

    expect(folded?.issues.map((row) => row.id)).toEqual(['a', 't']);
    expect(folded?.closedTotals?.['done']?.total).toBe(8);
  });

  it('drops a removed row and its count', () => {
    const folded = foldGroupDelta(held, [], ['a']);

    expect(folded?.issues.map((row) => row.id)).toEqual(['b', 't']);
    expect(folded?.groups['doing']?.total).toBe(1);
  });

  it('asks for a read when the delta names a row not held', () => {
    expect(foldGroupDelta(held, [issue('new', 'doing')], [])).toBeNull();
    expect(foldGroupDelta(held, [], ['gone'])).toBeNull();
  });
});

describe('readClosedTotals', () => {
  it('leaves out a group whose count fails and keeps the others', async () => {
    listIssues.mockImplementation((_workspaceId, query) =>
      query.status_id === 'canceled'
        ? Promise.reject(new Error('offline'))
        : Promise.resolve({
            issues: [issue('z', 'done')],
            next_cursor: 'c1',
            total: 240,
            total_is_lower_bound: false,
          })
    );

    const totals = await readClosedTotals(
      'ws-1',
      { team_id: 'team-1' },
      ['done', 'canceled'],
      new AbortController().signal
    );

    expect(totals).toEqual({ done: { total: 240, totalIsLowerBound: false } });
    listIssues.mockReset();
  });
});

describe('deltaEffect', () => {
  const more = {
    cursor: 'c1',
    pages: 1,
    total: 9,
    totalIsLowerBound: false,
    unread: { todo: 8 },
  };
  const held = { issues: [issue('a', 'todo')], more };

  it('folds in a change to rows held', () => {
    expect(deltaEffect(held, [issue('a', 'doing')], [])).toBe('fold');
    expect(deltaEffect(held, [], ['a'])).toBe('fold');
  });

  it('recounts for an id that left and is not held', () => {
    expect(deltaEffect(held, [issue('a', 'doing')], ['z'])).toBe('recount');
  });

  it('reads again for a changed issue that is not held', () => {
    expect(deltaEffect(held, [issue('b', 'todo')], ['z'])).toBe('reread');
  });

  it('folds in anything once the list is whole or holds no group counts', () => {
    const whole = { ...held, more: { ...more, cursor: null } };
    const uncounted = { ...held, more: { ...more, unread: null } };
    expect(deltaEffect(whole, [issue('b', 'todo')], ['z'])).toBe('fold');
    expect(deltaEffect(uncounted, [issue('b', 'todo')], ['z'])).toBe('fold');
  });
});

describe('recountUnread', () => {
  const more = {
    cursor: 'c5',
    pages: 5,
    total: 9,
    totalIsLowerBound: false,
    unread: { todo: 7 },
  };

  it('takes the rows held off fresh counts and keeps the paging', async () => {
    listIssues.mockResolvedValueOnce({
      issues: [issue('a', 'todo')],
      next_cursor: 'c1',
      total: 8,
      total_is_lower_bound: false,
      status_totals: { todo: 5, doing: 3 },
    });

    const counted = await recountUnread(
      'ws-1',
      QUERY,
      [issue('a', 'todo'), issue('b', 'doing')],
      more,
      signal
    );

    expect(listIssues.mock.calls).toEqual([['ws-1', { ...QUERY, limit: 1 }]]);
    expect(counted).toEqual({
      ...more,
      total: 8,
      unread: { todo: 4, doing: 2 },
    });
  });

  it('asks for a full read when the list is no longer counted by group', async () => {
    listIssues.mockResolvedValueOnce({ issues: [], next_cursor: null });

    expect(await recountUnread('ws-1', QUERY, [], more, signal)).toBeNull();
  });

  it('keeps a Focus list whose counts stand and reads it again when they moved', async () => {
    const focus: IssueListFilters = { assignee_id: 'me', totals_by: 'focus' };
    const first = {
      issues: [issue('a', 'todo')],
      next_cursor: 'c1',
      total: 9,
      group_totals: { urgent: 1, active: 8 },
      focus_sections: { a: 'urgent' },
    };
    listIssues.mockResolvedValue(first);
    const { issues, paging } = await readPageRun(
      'ws-1',
      focus,
      null,
      1,
      1,
      signal
    );

    expect(await recountUnread('ws-1', focus, issues, paging, signal)).toBe(
      paging
    );

    listIssues.mockResolvedValue({
      ...first,
      group_totals: { urgent: 2, active: 7 },
    });
    expect(
      await recountUnread('ws-1', focus, issues, paging, signal)
    ).toBeNull();
  });
});

describe('readPageRun', () => {
  it('keeps the assignee counts page one gave, less the rows read', async () => {
    listIssues
      .mockResolvedValueOnce({
        issues: [
          { ...issue('a', 'todo'), assignee_id: 'user-1' },
          issue('b', 'todo'),
        ],
        next_cursor: 'c1',
        total: 30,
        total_is_lower_bound: false,
        status_totals: { todo: 30 },
        group_totals: { 'user-1': 20, none: 10 },
      })
      .mockResolvedValueOnce({
        issues: [{ ...issue('c', 'todo'), assignee_id: 'user-1' }],
        next_cursor: 'c2',
      });

    const run = await readPageRun(
      'ws-1',
      { ...QUERY, totals_by: 'assignee' },
      null,
      2,
      2,
      signal
    );

    expect(run.paging.unread).toEqual({ 'user-1': 18, none: 9 });
  });

  it('keeps the status counts of a list paged by status group, less the rows read', async () => {
    listIssues.mockResolvedValueOnce({
      issues: [issue('a', 'todo'), { ...issue('b', 'doing'), in_triage: true }],
      next_cursor: 'c1',
      total: 9,
      total_is_lower_bound: false,
      status_totals: { triage: 1, todo: 5, doing: 3 },
    });

    const run = await readPageRun(
      'ws-1',
      { subscriber_id: 'me', totals_by: 'status' },
      null,
      1,
      2,
      signal
    );

    expect(run.paging.unread).toEqual({ triage: 0, todo: 4, doing: 3 });
  });

  it('keeps the Focus section counts, less the rows read in each section the server named', async () => {
    listIssues
      .mockResolvedValueOnce({
        issues: [issue('a', 'todo'), issue('b', 'doing')],
        next_cursor: 'c1',
        total: 12,
        total_is_lower_bound: false,
        group_totals: { urgent: 2, sla: 1, active: 9 },
        focus_sections: { a: 'urgent', b: 'urgent' },
      })
      .mockResolvedValueOnce({
        issues: [issue('c', 'todo'), issue('d', 'todo')],
        next_cursor: 'c2',
        focus_sections: { c: 'sla', d: 'active' },
      });

    const run = await readPageRun(
      'ws-1',
      { assignee_id: 'me', totals_by: 'focus' },
      null,
      2,
      2,
      signal
    );

    expect(listIssues).toHaveBeenLastCalledWith('ws-1', {
      assignee_id: 'me',
      totals_by: 'focus',
      limit: 2,
      cursor: 'c1',
    });
    expect(run.paging.unread).toEqual({ urgent: 0, sla: 0, active: 8 });
  });

  it('keys status counts by status id, triage rows under triage', async () => {
    listIssues.mockResolvedValueOnce({
      issues: [issue('a', 'todo'), { ...issue('b', 'todo'), in_triage: true }],
      next_cursor: 'c1',
      total: 9,
      total_is_lower_bound: false,
      status_totals: { todo: 6, triage: 3 },
    });

    const run = await readPageRun('ws-1', QUERY, null, 1, 2, signal);

    expect(run.paging.unread).toEqual({ todo: 5, triage: 2 });
  });

  it('resumes from the counts the paging holds', async () => {
    listIssues.mockResolvedValueOnce({
      issues: [{ ...issue('c', 'todo'), project_id: 'proj-1' }],
      next_cursor: null,
    });

    const run = await readPageRun(
      'ws-1',
      { ...QUERY, totals_by: 'project' },
      {
        cursor: 'c1',
        pages: 1,
        total: 3,
        totalIsLowerBound: false,
        unread: { 'proj-1': 1 },
      },
      1,
      2,
      signal
    );

    expect(run.paging.unread).toEqual({ 'proj-1': 0 });
  });

  it('keeps a shared status at its true total as pages from several teams land', async () => {
    const statuses = ['team-1', 'team-2', 'team-3'].map(
      (teamId): StatusRead & { team_id: string } => ({
        id: 'todo',
        name: 'Todo',
        category: 'unstarted',
        position: 0,
        team_id: teamId,
      })
    );
    listIssues
      .mockResolvedValueOnce({
        issues: [
          issue('a', 'todo'),
          { ...issue('b', 'todo'), team_id: 'team-2' },
        ],
        next_cursor: 'c1',
        total: 6,
        total_is_lower_bound: false,
        status_totals: { todo: 6 },
      })
      .mockResolvedValueOnce({
        issues: [
          { ...issue('c', 'todo'), team_id: 'team-3' },
          { ...issue('d', 'todo'), team_id: 'team-2' },
        ],
        next_cursor: 'c2',
      });
    const keys = countedKeysOf('status', 'unstarted:todo', statuses);

    const first = await readPageRun('ws-1', QUERY, null, 1, 2, signal);
    const second = await readPageRun('ws-1', QUERY, first.paging, 1, 2, signal);

    expect(
      listGroupCount({ ...first.paging, hasMore: true }, keys, 2).total
    ).toBe(6);
    expect(
      listGroupCount({ ...second.paging, hasMore: true }, keys, 4).total
    ).toBe(6);
  });

  it('holds no counts when page one counted no groups', async () => {
    listIssues.mockResolvedValueOnce({
      issues: [issue('a', 'todo')],
      next_cursor: 'c1',
      total: 140,
      total_is_lower_bound: true,
    });

    const run = await readPageRun(
      'ws-1',
      { ...QUERY, totals_by: 'assignee' },
      null,
      1,
      2,
      signal
    );

    expect(run.paging).not.toHaveProperty('unread');
  });
});

describe('withListPage', () => {
  it('takes a page off the Focus counts held when it lands', async () => {
    const focus: IssueListFilters = { assignee_id: 'me', totals_by: 'focus' };
    const from = {
      cursor: 'c1',
      pages: 1,
      total: 5,
      totalIsLowerBound: false,
      unread: { urgent: 3, active: 1 },
      counted: { urgent: 4, active: 1 },
    };
    listIssues.mockResolvedValueOnce({
      issues: [issue('b', 'todo'), issue('c', 'todo'), issue('d', 'todo')],
      next_cursor: 'c2',
      focus_sections: { b: 'urgent', c: 'urgent', d: 'active' },
    });
    const run = await readPageRun(
      'ws-1',
      focus,
      from,
      1,
      100,
      new AbortController().signal
    );

    const landed = withListPage(
      {
        issues: [issue('a', 'todo'), issue('b', 'todo')],
        more: {
          ...from,
          total: 4,
          unread: { urgent: 2, active: 1 },
          counted: { urgent: 3, active: 1 },
        },
      },
      run,
      focus
    );

    expect(landed.issues.map(({ id }) => id)).toEqual(['a', 'b', 'c', 'd']);
    expect(landed.more).toEqual({
      cursor: 'c2',
      pages: 2,
      total: 4,
      totalIsLowerBound: false,
      unread: { urgent: 1, active: 0 },
      counted: { urgent: 3, active: 1 },
    });
  });

  it('leaves a list whose groups are not counted uncounted', () => {
    const more = {
      cursor: 'c1',
      pages: 1,
      total: null,
      totalIsLowerBound: false,
    };

    expect(
      withListPage(
        { issues: [issue('a', 'todo')], more },
        {
          issues: [issue('b', 'todo')],
          paging: { ...more, cursor: null, pages: 2 },
          syncedAt: null,
        },
        {}
      ).more
    ).toEqual({ ...more, cursor: null, pages: 2 });
  });
});

/**
 * Delta polling in the issue collection: one full read, then polls that send
 * the cursor back and fold the answer in, and a full read again when the
 * server asks for one.
 */

import { act, renderHook, waitFor } from '@testing-library/react';
import {
  clearPolledQueryCache,
  invalidateQueries,
} from '@webbpulse/api-client/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type {
  IssueDeltaRead,
  IssueListFilters,
  OrderedIssueRead,
} from '../api/issues';
import type { StatusGroupPlan } from '../lib/statusGroupLoading';
import type { IssueListRead } from '../types/Api';
import {
  issueCollectionKey,
  prefetchIssueCollection,
  useIssueCollection,
} from './useIssueCollection';

const listIssues =
  vi.fn<
    (workspaceId: string, query: IssueListFilters) => Promise<IssueListRead>
  >();

const listIssueDelta =
  vi.fn<
    (
      workspaceId: string,
      query: IssueListFilters,
      etag: string | undefined
    ) => Promise<IssueDeltaRead>
  >();

vi.mock('../api/issues', async () => {
  const actual =
    await vi.importActual<typeof import('../api/issues')>('../api/issues');
  return {
    ...actual,
    listIssues: (workspaceId: string, query: IssueListFilters) =>
      listIssues(workspaceId, query),
    listIssueDelta: (
      workspaceId: string,
      query: IssueListFilters,
      etag: string | undefined
    ) => listIssueDelta(workspaceId, query, etag),
  };
});

vi.mock('@webbpulse/auth/react', async () => {
  const actual = await vi.importActual<typeof import('@webbpulse/auth/react')>(
    '@webbpulse/auth/react'
  );
  return {
    ...actual,
    useQueryAuth: () => ({ waitForToken: () => Promise.resolve(null) }),
  };
});

/** An issue with the given id and update time over a plain default. */
const issue = (id: string, updatedAt: string): OrderedIssueRead => ({
  id,
  workspace_id: 'ws-1',
  team_id: 'team-1',
  key: `ENG-${id}`,
  number: 1,
  title: id,
  body: null,
  status_id: 'st-todo',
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
  created_at: '2026-09-17T00:00:00Z',
  updated_at: updatedAt,
});

/** A list body with the delta fields filled. */
const page = (fields: Partial<IssueListRead>): IssueListRead => ({
  issues: [],
  next_cursor: null,
  synced_at: null,
  removed_ids: [],
  resync_required: false,
  ...fields,
});

const query: IssueListFilters = { team_id: 'team-1', sort: 'updated_desc' };

/** Renders the hook and waits for its first full read. */
const mount = async () => {
  const hook = renderHook(() => useIssueCollection('ws-1', 'team-1', query));
  await waitFor(() => {
    expect(hook.result.current.isLoading).toBe(false);
  });
  return hook;
};

/** Forces one poll and waits for the given number of reads in total. */
const poll = async (hook: Awaited<ReturnType<typeof mount>>, calls: number) => {
  act(() => {
    invalidateQueries(hook.result.current.queryKey);
  });
  await waitFor(() => {
    expect(listIssues).toHaveBeenCalledTimes(calls);
  });
};

describe('useIssueCollection delta polling', () => {
  beforeEach(() => {
    listIssues.mockReset();
    listIssueDelta.mockReset();
    listIssueDelta.mockImplementation(async (workspaceId, deltaQuery) => ({
      page: await listIssues(workspaceId, deltaQuery),
      etag: undefined,
    }));
  });

  it('sends the last delta tag back and keeps the rows on a 304', async () => {
    listIssues.mockResolvedValueOnce(
      page({
        issues: [issue('a', '2026-09-17T02:00:00Z')],
        synced_at: '2026-09-17T02:00:00Z',
      })
    );
    const hook = await mount();
    const rows = hook.result.current.issues;

    listIssueDelta.mockResolvedValueOnce({
      page: page({ synced_at: '2026-09-17T02:00:00Z' }),
      etag: 'W/"one"',
    });
    act(() => {
      invalidateQueries(hook.result.current.queryKey);
    });
    await waitFor(() => {
      expect(listIssueDelta).toHaveBeenCalledTimes(1);
    });
    expect(listIssueDelta.mock.calls[0]?.[2]).toBeUndefined();
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });

    listIssueDelta.mockResolvedValueOnce({ page: null, etag: 'W/"one"' });
    act(() => {
      invalidateQueries(hook.result.current.queryKey);
    });
    await waitFor(() => {
      expect(listIssueDelta).toHaveBeenCalledTimes(2);
    });

    expect(listIssueDelta.mock.calls[1]?.[1]).toMatchObject({
      updated_since: '2026-09-17T02:00:00Z',
    });
    expect(listIssueDelta.mock.calls[1]?.[2]).toBe('W/"one"');
    expect(listIssues).toHaveBeenCalledTimes(1);
    expect(hook.result.current.issues).toBe(rows);
    expect(hook.result.current.error).toBeNull();
  });

  it('polls with the cursor and folds the delta into the rows', async () => {
    listIssues.mockResolvedValueOnce(
      page({
        issues: [
          issue('a', '2026-09-17T02:00:00Z'),
          issue('b', '2026-09-17T01:00:00Z'),
        ],
        synced_at: '2026-09-17T02:00:00Z',
      })
    );
    const hook = await mount();
    expect(hook.result.current.issues.map((row) => row.id)).toEqual(['a', 'b']);

    listIssues.mockResolvedValueOnce(
      page({
        issues: [issue('c', '2026-09-17T03:00:00Z')],
        removed_ids: ['a'],
        synced_at: '2026-09-17T02:30:00Z',
      })
    );
    await poll(hook, 2);

    expect(listIssues.mock.calls[1]?.[1]).toMatchObject({
      team_id: 'team-1',
      updated_since: '2026-09-17T02:00:00Z',
    });
    await waitFor(() => {
      expect(hook.result.current.issues.map((row) => row.id)).toEqual([
        'c',
        'b',
      ]);
    });

    listIssues.mockResolvedValueOnce(
      page({ synced_at: '2026-09-17T02:30:00Z' })
    );
    await poll(hook, 3);
    expect(listIssues.mock.calls[2]?.[1]).toMatchObject({
      updated_since: '2026-09-17T02:30:00Z',
    });
  });

  it('reads every page again when the server asks for a resync', async () => {
    listIssues.mockResolvedValueOnce(
      page({
        issues: [issue('a', '2026-09-17T02:00:00Z')],
        synced_at: '2026-09-17T02:00:00Z',
      })
    );
    const hook = await mount();

    listIssues.mockResolvedValueOnce(
      page({ resync_required: true, synced_at: '2026-09-17T02:00:00Z' })
    );
    listIssues.mockResolvedValueOnce(
      page({
        issues: [issue('z', '2026-09-17T09:00:00Z')],
        synced_at: '2026-09-17T09:00:00Z',
      })
    );
    await poll(hook, 3);

    expect(listIssues.mock.calls[2]?.[1]).not.toHaveProperty('updated_since');
    await waitFor(() => {
      expect(hook.result.current.issues.map((row) => row.id)).toEqual(['z']);
    });
  });

  it('keeps reading in full when the server hands out no cursor', async () => {
    listIssues.mockResolvedValue(
      page({ issues: [issue('a', '2026-09-17T02:00:00Z')] })
    );
    const hook = await mount();

    await poll(hook, 2);

    expect(listIssues.mock.calls[1]?.[1]).not.toHaveProperty('updated_since');
  });
});

/** A page of `count` issues whose ids start at `from`. */
const rowsFrom = (from: number, count: number): OrderedIssueRead[] =>
  Array.from({ length: count }, (_unused, offset) =>
    issue(String(from + offset), '2026-09-17T02:00:00Z')
  );

describe('useIssueCollection first page', () => {
  beforeEach(() => {
    listIssues.mockReset();
    listIssueDelta.mockReset();
  });

  it('reads page one alone and the next page when the foot asks', async () => {
    listIssues.mockResolvedValueOnce(
      page({
        issues: rowsFrom(0, 100),
        next_cursor: 'c1',
        total: 120,
        total_is_lower_bound: false,
      })
    );
    listIssues.mockResolvedValueOnce(page({ issues: rowsFrom(100, 20) }));
    const hook = renderHook(() => useIssueCollection('ws-1', 'team-1', query));

    await waitFor(() => {
      expect(hook.result.current.issues).toHaveLength(100);
    });
    expect(listIssues).toHaveBeenCalledTimes(1);
    expect(hook.result.current.more).toMatchObject({
      total: 120,
      loadedCount: 100,
      hasMore: true,
    });

    act(() => {
      hook.result.current.more?.fetchNext();
    });
    await waitFor(() => {
      expect(hook.result.current.issues).toHaveLength(120);
    });
    expect(listIssues.mock.calls[1]?.[1]).toMatchObject({ cursor: 'c1' });
    expect(hook.result.current.more).toMatchObject({
      total: 120,
      hasMore: false,
    });
  });

  /** Mounts a list of 100 rows read of 120, all in Todo and counted by status. */
  const mountCounted = async () => {
    listIssues.mockResolvedValueOnce(
      page({
        issues: rowsFrom(0, 100),
        next_cursor: 'c1',
        synced_at: '2026-09-17T02:00:00Z',
        status_totals: { 'st-todo': 120 },
      })
    );
    const hook = renderHook(() => useIssueCollection('ws-1', 'team-1', query));
    await waitFor(() => {
      expect(hook.result.current.more?.unread).toEqual({ 'st-todo': 20 });
    });
    return hook;
  };

  it('counts the groups again when an issue not read yet moves', async () => {
    const hook = await mountCounted();
    const moved = {
      ...issue('110', '2026-09-17T03:00:00Z'),
      status_id: 'st-doing',
    };
    listIssueDelta.mockResolvedValueOnce({
      page: page({ issues: [moved], synced_at: '2026-09-17T03:00:00Z' }),
      etag: undefined,
    });
    listIssues.mockResolvedValueOnce(
      page({
        issues: [moved, ...rowsFrom(0, 99)],
        next_cursor: 'c2',
        synced_at: '2026-09-17T03:00:00Z',
        status_totals: { 'st-todo': 119, 'st-doing': 1 },
      })
    );

    act(() => {
      invalidateQueries(hook.result.current.queryKey);
    });

    await waitFor(() => {
      expect(hook.result.current.more?.unread).toEqual({
        'st-todo': 20,
        'st-doing': 0,
      });
    });
    expect(hook.result.current.issues).toHaveLength(100);
  });

  it('counts again in one small read when an issue outside the list changes', async () => {
    const hook = await mountCounted();
    listIssues.mockResolvedValueOnce(
      page({ issues: rowsFrom(100, 10), next_cursor: 'c2' })
    );
    act(() => {
      hook.result.current.more?.fetchNext();
    });
    await waitFor(() => {
      expect(hook.result.current.more?.unread).toEqual({ 'st-todo': 10 });
    });
    listIssueDelta.mockResolvedValueOnce({
      page: page({
        removed_ids: ['elsewhere'],
        synced_at: '2026-09-17T03:00:00Z',
      }),
      etag: undefined,
    });
    listIssues.mockResolvedValueOnce(
      page({
        issues: rowsFrom(0, 1),
        next_cursor: 'c9',
        total: 119,
        status_totals: { 'st-todo': 119 },
      })
    );

    act(() => {
      invalidateQueries(hook.result.current.queryKey);
    });

    await waitFor(() => {
      expect(hook.result.current.more?.unread).toEqual({ 'st-todo': 9 });
    });
    expect(listIssues).toHaveBeenCalledTimes(3);
    expect(listIssues.mock.calls[2]?.[1]).toEqual({ ...query, limit: 1 });
    expect(hook.result.current.issues).toHaveLength(110);
    listIssues.mockResolvedValueOnce(page({ issues: rowsFrom(110, 9) }));
    act(() => {
      hook.result.current.more?.fetchNext();
    });
    await waitFor(() => {
      expect(hook.result.current.issues).toHaveLength(119);
    });
    expect(listIssues.mock.calls[3]?.[1]).toMatchObject({ cursor: 'c2' });
  });

  it('takes a page that lands after a recount off the new counts', async () => {
    const hook = await mountCounted();
    let land: (answer: IssueListRead) => void = () => undefined;
    listIssues.mockReturnValueOnce(
      new Promise((resolve) => {
        land = resolve;
      })
    );
    act(() => {
      hook.result.current.more?.fetchNext();
    });
    listIssueDelta.mockResolvedValueOnce({
      page: page({
        removed_ids: ['elsewhere'],
        synced_at: '2026-09-17T03:00:00Z',
      }),
      etag: undefined,
    });
    listIssues.mockResolvedValueOnce(
      page({
        issues: rowsFrom(0, 1),
        next_cursor: 'c9',
        total: 119,
        status_totals: { 'st-todo': 119 },
      })
    );
    act(() => {
      invalidateQueries(hook.result.current.queryKey);
    });
    await waitFor(() => {
      expect(hook.result.current.more?.unread).toEqual({ 'st-todo': 19 });
    });

    act(() => {
      land(page({ issues: rowsFrom(100, 10), next_cursor: 'c2' }));
    });

    await waitFor(() => {
      expect(hook.result.current.issues).toHaveLength(110);
    });
    expect(hook.result.current.more).toMatchObject({
      total: 119,
      unread: { 'st-todo': 9 },
    });
    listIssues.mockResolvedValueOnce(
      page({ issues: rowsFrom(110, 9), next_cursor: null })
    );
    act(() => {
      hook.result.current.more?.fetchNext();
    });
    await waitFor(() => {
      expect(hook.result.current.issues).toHaveLength(119);
    });
    expect(listIssues.mock.lastCall?.[1]).toMatchObject({ cursor: 'c2' });
  });

  it('folds in a change to a row it holds without counting again', async () => {
    const hook = await mountCounted();
    listIssueDelta.mockResolvedValueOnce({
      page: page({
        issues: [
          { ...issue('5', '2026-09-17T03:00:00Z'), status_id: 'st-doing' },
        ],
        synced_at: '2026-09-17T03:00:00Z',
      }),
      etag: undefined,
    });

    act(() => {
      invalidateQueries(hook.result.current.queryKey);
    });

    await waitFor(() => {
      expect(hook.result.current.issues[0]?.status_id).toBe('st-doing');
    });
    expect(listIssues).toHaveBeenCalledTimes(1);
    expect(hook.result.current.more?.unread).toEqual({ 'st-todo': 20 });
  });

  it('takes a row read twice off the counts once', async () => {
    const hook = await mountCounted();
    listIssues.mockResolvedValueOnce(
      page({ issues: rowsFrom(99, 11), next_cursor: 'c2' })
    );

    act(() => {
      hook.result.current.more?.fetchNext();
    });

    await waitFor(() => {
      expect(hook.result.current.issues).toHaveLength(110);
    });
    expect(hook.result.current.more?.unread).toEqual({ 'st-todo': 10 });
  });

  it('reads past 500 rows a page at a time', async () => {
    for (let index = 0; index < 6; index += 1) {
      listIssues.mockResolvedValueOnce(
        page({
          issues: rowsFrom(index * 100, 100),
          next_cursor: index === 5 ? null : `c${String(index + 1)}`,
        })
      );
    }
    const hook = renderHook(() => useIssueCollection('ws-1', 'team-1', query));

    for (let loaded = 100; loaded <= 600; loaded += 100) {
      await waitFor(() => {
        expect(hook.result.current.issues).toHaveLength(loaded);
      });
      act(() => {
        hook.result.current.more?.fetchNext();
      });
    }
    expect(listIssues).toHaveBeenCalledTimes(6);
    expect(hook.result.current.more?.hasMore).toBe(false);
  });

  it('holds a failed next page as an error until it is read again', async () => {
    listIssues.mockResolvedValueOnce(
      page({ issues: rowsFrom(0, 100), next_cursor: 'c1' })
    );
    listIssues.mockRejectedValueOnce(new Error('offline'));
    listIssues.mockResolvedValueOnce(page({ issues: rowsFrom(100, 5) }));
    const hook = renderHook(() => useIssueCollection('ws-1', 'team-1', query));

    await waitFor(() => {
      expect(hook.result.current.issues).toHaveLength(100);
    });
    act(() => {
      hook.result.current.more?.fetchNext();
    });
    await waitFor(() => {
      expect(hook.result.current.more?.error).toBeInstanceOf(Error);
    });

    act(() => {
      hook.result.current.more?.fetchNext();
    });
    await waitFor(() => {
      expect(hook.result.current.issues).toHaveLength(105);
    });
    expect(hook.result.current.more?.error).toBeNull();
  });
});

describe('useIssueCollection group paging during the first read', () => {
  /** A list of two open groups, read one group at a time. */
  const plan: StatusGroupPlan = {
    active: ['st-todo', 'st-doing'],
    deferred: [],
  };

  /** Lands the slow group's first page. */
  let landSlowGroup: () => void;

  beforeEach(() => {
    clearPolledQueryCache();
    listIssues.mockReset();
    listIssueDelta.mockReset();
    const slowGroup = new Promise<IssueListRead>((resolve) => {
      landSlowGroup = () => {
        resolve(
          page({
            issues: [
              { ...issue('d', '2026-09-17T02:00:00Z'), status_id: 'st-doing' },
            ],
          })
        );
      };
    });
    listIssues.mockImplementation((_workspaceId, asked) => {
      if (asked.cursor === 'c1')
        return Promise.resolve(page({ issues: rowsFrom(100, 20) }));
      return JSON.stringify(asked).includes('st-doing')
        ? slowGroup
        : Promise.resolve(
            page({ issues: rowsFrom(0, 100), next_cursor: 'c1' })
          );
    });
  });

  /** Renders the list and waits for its fast group's rows alone. */
  const mountEarly = async () => {
    const hook = renderHook(() =>
      useIssueCollection('ws-1', 'team-1', query, true, { statusGroups: plan })
    );
    await waitFor(() => {
      expect(hook.result.current.issues).toHaveLength(100);
    });
    expect(listIssues).toHaveBeenCalledTimes(2);
    return hook;
  };

  it('reads the page asked for early once the first read lands', async () => {
    const hook = await mountEarly();
    act(() => {
      hook.result.current.groups?.get('st-todo')?.fetchNext();
      hook.result.current.groups?.get('st-todo')?.fetchNext();
    });
    expect(listIssues).toHaveBeenCalledTimes(2);

    act(() => {
      landSlowGroup();
    });

    await waitFor(() => {
      expect(hook.result.current.issues).toHaveLength(121);
    });
    expect(listIssues).toHaveBeenCalledTimes(3);
    expect(listIssues.mock.calls[2]?.[1]).toMatchObject({ cursor: 'c1' });
    expect(hook.result.current.groups?.get('st-todo')).toMatchObject({
      hasMore: false,
      isFetching: false,
    });
  });

  it('reads no further page when none was asked for early', async () => {
    const hook = await mountEarly();

    act(() => {
      landSlowGroup();
    });

    await waitFor(() => {
      expect(hook.result.current.issues).toHaveLength(101);
    });
    expect(listIssues).toHaveBeenCalledTimes(2);
  });
});

describe('useIssueCollection closed group totals', () => {
  /** A list with one open group and one closed group left unread. */
  const plan: StatusGroupPlan = { active: ['st-todo'], deferred: ['st-done'] };

  /** Lands the closed group's count. */
  let landCount: () => void;

  /** The closed group's count, answered once `landCount` is called. */
  let count: Promise<IssueListRead>;

  beforeEach(() => {
    clearPolledQueryCache();
    listIssues.mockReset();
    listIssueDelta.mockReset();
    count = new Promise<IssueListRead>((resolve) => {
      landCount = () => {
        resolve(
          page({
            issues: [
              { ...issue('z', '2026-09-17T02:00:00Z'), status_id: 'st-done' },
            ],
            next_cursor: 'c1',
            total: 1240,
            total_is_lower_bound: false,
          })
        );
      };
    });
    listIssues.mockImplementation((_workspaceId, asked) =>
      asked.status_id === 'st-done'
        ? count
        : Promise.resolve(page({ issues: rowsFrom(0, 3), total: 3 }))
    );
  });

  it('draws the open rows before the count and reads no closed row', async () => {
    const hook = renderHook(() =>
      useIssueCollection('ws-1', 'team-1', query, true, { statusGroups: plan })
    );
    await waitFor(() => {
      expect(hook.result.current.issues).toHaveLength(3);
    });
    expect(hook.result.current.groups?.get('st-done')?.total).toBeNull();

    act(() => {
      landCount();
    });

    await waitFor(() => {
      expect(hook.result.current.groups?.get('st-done')).toMatchObject({
        requested: false,
        total: 1240,
        totalIsLowerBound: false,
        loadedCount: 0,
        hasMore: true,
      });
    });
    expect(hook.result.current.issues).toHaveLength(3);
    expect(listIssues).toHaveBeenCalledTimes(2);
    expect(
      listIssues.mock.calls
        .map(([, asked]) => asked)
        .find((asked) => asked.status_id === 'st-done')
    ).toEqual({ team_id: 'team-1', status_id: 'st-done', limit: 1 });
  });

  it('reads a closed group asked for while the counts are still landing', async () => {
    const hook = renderHook(() =>
      useIssueCollection('ws-1', 'team-1', query, true, { statusGroups: plan })
    );
    await waitFor(() => {
      expect(hook.result.current.issues).toHaveLength(3);
    });
    listIssues.mockImplementation(() =>
      Promise.resolve(
        page({
          issues: [
            {
              ...issue('z', '2026-09-17T02:00:00Z'),
              status_id: 'st-done',
            },
          ],
          total: 1,
        })
      )
    );

    act(() => {
      hook.result.current.groups?.get('st-done')?.fetchNext();
    });
    await waitFor(() => {
      expect(hook.result.current.issues).toHaveLength(4);
    });
    act(() => {
      landCount();
    });

    await waitFor(() => {
      expect(hook.result.current.groups?.get('st-done')).toMatchObject({
        requested: true,
        loadedCount: 1,
        hasMore: false,
        total: 1,
      });
    });
    expect(
      listIssues.mock.calls.filter(
        ([, asked]) => asked.status_id === 'st-done' && asked.limit !== 1
      )
    ).toHaveLength(1);
  });

  it("reads an open group's second page while a count is pending and keeps it once the count lands", async () => {
    listIssues.mockImplementation((_workspaceId, asked) => {
      if (asked.status_id === 'st-done') return count;
      return Promise.resolve(
        asked.cursor === undefined
          ? page({ issues: rowsFrom(0, 3), next_cursor: 'c2', total: 5 })
          : page({ issues: rowsFrom(3, 2), total: 5 })
      );
    });
    const hook = renderHook(() =>
      useIssueCollection('ws-1', 'team-1', query, true, { statusGroups: plan })
    );
    await waitFor(() => {
      expect(hook.result.current.issues).toHaveLength(3);
    });

    act(() => {
      hook.result.current.groups?.get('st-todo')?.fetchNext();
    });
    await waitFor(() => {
      expect(hook.result.current.issues).toHaveLength(5);
    });
    expect(hook.result.current.groups?.get('st-done')?.total).toBeNull();
    act(() => {
      landCount();
    });

    await waitFor(() => {
      expect(hook.result.current.groups?.get('st-done')?.total).toBe(1240);
    });
    expect(hook.result.current.issues).toHaveLength(5);
  });

  it('keeps the count shown while a full read counts the group again', async () => {
    const hook = renderHook(() =>
      useIssueCollection('ws-1', 'team-1', query, true, { statusGroups: plan })
    );
    await waitFor(() => {
      expect(hook.result.current.issues).toHaveLength(3);
    });
    act(() => {
      landCount();
    });
    await waitFor(() => {
      expect(hook.result.current.groups?.get('st-done')?.total).toBe(1240);
    });
    listIssueDelta.mockResolvedValue({
      page: page({ resync_required: true }),
      etag: undefined,
    });
    listIssues.mockImplementation((_workspaceId, asked) =>
      asked.status_id === 'st-done'
        ? new Promise<IssueListRead>(() => undefined)
        : Promise.resolve(page({ issues: rowsFrom(0, 4), total: 4 }))
    );

    act(() => {
      invalidateQueries(issueCollectionKey('ws-1', 'team-1', query, true));
    });

    await waitFor(() => {
      expect(hook.result.current.issues).toHaveLength(4);
    });
    expect(hook.result.current.groups?.get('st-done')?.total).toBe(1240);
  });

  it('folds in the counts of a prefetched list', async () => {
    await prefetchIssueCollection('ws-1', 'team-1', query, plan);
    const hook = renderHook(() =>
      useIssueCollection('ws-1', 'team-1', query, true, { statusGroups: plan })
    );
    expect(hook.result.current.issues).toHaveLength(3);

    act(() => {
      landCount();
    });

    await waitFor(() => {
      expect(hook.result.current.groups?.get('st-done')?.total).toBe(1240);
    });
  });
});

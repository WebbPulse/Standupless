/**
 * Prefetching an issue collection: a hook mounted on the same key joins the
 * read rather than reading again, draws the prefetched first page while later
 * pages read, and polls for deltas from the prefetched rows.
 */

import { act, renderHook, waitFor } from '@testing-library/react';
import {
  clearPolledQueryCache,
  invalidateQueries,
} from '@webbpulse/api-client/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type {
  IssueDeltaRead,
  IssueListFilters,
  OrderedIssueRead,
} from '../api/issues';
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

/** A list page holding the given rows. */
const page = (
  issues: OrderedIssueRead[],
  nextCursor: string | null = null
): IssueListRead => ({
  issues,
  next_cursor: nextCursor,
  synced_at: '2026-12-17T02:00:00Z',
  removed_ids: [],
  resync_required: false,
});

/** A list page the test answers by hand. */
interface PendingPage {
  promise: Promise<IssueListRead>;
  resolve: (value: IssueListRead) => void;
}

/** A page read held open until the test resolves it. */
const pendingPage = (): PendingPage => {
  let resolve: (value: IssueListRead) => void = () => undefined;
  const promise = new Promise<IssueListRead>((settle) => {
    resolve = settle;
  });
  return { promise, resolve };
};

const query: IssueListFilters = { team_id: 'team-1', sort: 'priority_desc' };

describe('prefetchIssueCollection', () => {
  beforeEach(() => {
    clearPolledQueryCache();
    listIssues.mockReset();
    listIssueDelta.mockReset();
  });

  afterEach(() => {
    clearPolledQueryCache();
  });

  it('reads under the key the hook reads', () => {
    const hook = renderHook(() =>
      useIssueCollection('ws-1', 'team:team-1', query, false)
    );
    expect(hook.result.current.queryKey).toEqual(
      issueCollectionKey('ws-1', 'team:team-1', query)
    );
  });

  it('is joined by a hook mounted while it reads, with one read', async () => {
    const first = pendingPage();
    listIssues.mockReturnValueOnce(first.promise);
    const prefetched = prefetchIssueCollection('ws-1', 'team:team-1', query);
    expect(listIssues).toHaveBeenCalledTimes(1);

    const hook = renderHook(() =>
      useIssueCollection('ws-1', 'team:team-1', query)
    );
    expect(hook.result.current.isLoading).toBe(true);

    await act(async () => {
      first.resolve(page([issue('a', '2026-12-17T01:00:00Z')]));
      await prefetched;
    });

    await waitFor(() => {
      expect(hook.result.current.issues.map((row) => row.id)).toEqual(['a']);
    });
    expect(listIssues).toHaveBeenCalledTimes(1);
  });

  it('shows its first page while later pages read', async () => {
    const second = pendingPage();
    listIssues
      .mockResolvedValueOnce(page([issue('a', '2026-12-17T01:00:00Z')], 'next'))
      .mockReturnValueOnce(second.promise);
    const prefetched = prefetchIssueCollection('ws-1', 'team:team-1', query);
    const hook = renderHook(() =>
      useIssueCollection('ws-1', 'team:team-1', query)
    );

    await waitFor(() => {
      expect(hook.result.current.issues.map((row) => row.id)).toEqual(['a']);
    });
    expect(hook.result.current.loadingMore).toBe(true);

    await act(async () => {
      second.resolve(page([issue('b', '2026-12-17T00:00:00Z')]));
      await prefetched;
    });

    await waitFor(() => {
      expect(hook.result.current.issues.map((row) => row.id)).toEqual([
        'a',
        'b',
      ]);
    });
    expect(hook.result.current.loadingMore).toBe(false);
    expect(listIssues).toHaveBeenCalledTimes(2);
  });

  it('leaves the hook polling for deltas from the prefetched rows', async () => {
    listIssues.mockResolvedValueOnce(
      page([issue('a', '2026-12-17T01:00:00Z')])
    );
    await prefetchIssueCollection('ws-1', 'team:team-1', query);
    const hook = renderHook(() =>
      useIssueCollection('ws-1', 'team:team-1', query)
    );
    await waitFor(() => {
      expect(hook.result.current.issues.map((row) => row.id)).toEqual(['a']);
    });

    listIssueDelta.mockResolvedValueOnce({
      page: page([issue('b', '2026-12-17T03:00:00Z')]),
      etag: undefined,
    });
    act(() => {
      invalidateQueries(hook.result.current.queryKey);
    });

    await waitFor(() => {
      expect(listIssueDelta).toHaveBeenCalledTimes(1);
    });
    expect(listIssueDelta.mock.calls[0]?.[1]).toMatchObject({
      updated_since: '2026-12-17T02:00:00Z',
    });
    expect(listIssues).toHaveBeenCalledTimes(1);
  });

  it('skips the read when the cached rows are fresh', async () => {
    listIssues.mockResolvedValue(page([]));
    await prefetchIssueCollection('ws-1', 'team:team-1', query);
    await prefetchIssueCollection('ws-1', 'team:team-1', query);
    expect(listIssues).toHaveBeenCalledTimes(1);
  });
});

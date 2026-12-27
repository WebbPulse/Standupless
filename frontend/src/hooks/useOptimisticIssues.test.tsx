/**
 * Optimistic issue writes over rows the local store answered: a change to an
 * issue the store holds goes through the store, which shows and rolls it back
 * itself, while an issue it does not hold, or a bulk change, keeps the
 * server write and the overlay kept here.
 */

import { act, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type {
  IssueBulkRead,
  IssueBulkUpdate,
  IssueOrderUpdate,
  OrderedIssueRead,
} from '../api/issues';
import type { WriteOutcome } from '../lib/localStore/writes';
import { clearToasts, currentToasts } from '../lib/toast';
import { clearUndo } from '../lib/undo';
import {
  useOptimisticIssues,
  type IssueEditStore,
} from './useOptimisticIssues';

const updateIssue =
  vi.fn<
    (
      workspaceId: string,
      issueId: string,
      body: IssueOrderUpdate
    ) => Promise<OrderedIssueRead>
  >();
const bulkUpdateIssues =
  vi.fn<
    (workspaceId: string, body: IssueBulkUpdate) => Promise<IssueBulkRead>
  >();

vi.mock('../api/issues', async () => {
  const actual =
    await vi.importActual<typeof import('../api/issues')>('../api/issues');
  return {
    ...actual,
    updateIssue: (
      workspaceId: string,
      issueId: string,
      body: IssueOrderUpdate
    ) => updateIssue(workspaceId, issueId, body),
    bulkUpdateIssues: (workspaceId: string, body: IssueBulkUpdate) =>
      bulkUpdateIssues(workspaceId, body),
  };
});

/**
 * An issue with the given id over a plain default.
 *
 * @param id - The issue id.
 * @param fields - Fields to change.
 * @returns The row.
 */
const issue = (
  id: string,
  fields: Partial<OrderedIssueRead> = {}
): OrderedIssueRead => ({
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
  created_at: '2026-10-01T00:00:00Z',
  updated_at: '2026-10-01T00:00:00Z',
  ...fields,
});

/**
 * A store that holds the named issues and answers each edit with the outcome given.
 *
 * @param held - The issues it holds.
 * @param outcome - How every edit ends.
 * @returns The store and its edit spy.
 */
const fakeStore = (
  held: readonly string[],
  outcome: (issueId: string, patch: IssueOrderUpdate) => WriteOutcome
): IssueEditStore & { writeIssue: ReturnType<typeof vi.fn> } => ({
  holdsIssue: (issueId) => held.includes(issueId),
  writeIssue: vi.fn((issueId: string, patch: IssueOrderUpdate) =>
    Promise.resolve(outcome(issueId, patch))
  ),
});

const ROWS = [issue('a'), issue('b')];
const KEY = ['issues', 'ws-1', 'team-1'] as const;

beforeEach(() => {
  updateIssue.mockReset();
  bulkUpdateIssues.mockReset();
  updateIssue.mockImplementation((_workspaceId, id, body) =>
    Promise.resolve(
      issue(id, {
        ...(body.priority === undefined ? {} : { priority: body.priority }),
        updated_at: '2026-10-02T00:00:00Z',
      })
    )
  );
});

afterEach(() => {
  clearToasts();
  clearUndo();
});

describe('useOptimisticIssues over the local store', () => {
  it('writes a change to a held issue through the store and keeps no overlay of its own', () => {
    const store = fakeStore(['a'], (issueId, patch) => ({
      ok: true,
      issue: issue(issueId, {
        ...(patch.priority === undefined ? {} : { priority: patch.priority }),
        updated_at: '2026-10-02T00:00:00Z',
      }),
    }));
    const hook = renderHook(() =>
      useOptimisticIssues('ws-1', ROWS, KEY, store)
    );

    act(() => {
      hook.result.current.update(['a'], { priority: 'urgent' });
    });

    expect(store.writeIssue).toHaveBeenCalledWith('a', { priority: 'urgent' });
    expect(updateIssue).not.toHaveBeenCalled();
    expect(hook.result.current.issues[0]?.priority).toBe('medium');
  });

  it('leaves the notice to the store when the store rolls a change back', async () => {
    const store = fakeStore(['a'], () => ({ ok: false, reason: 'rejected' }));
    const hook = renderHook(() =>
      useOptimisticIssues('ws-1', ROWS, KEY, store)
    );

    act(() => {
      hook.result.current.update(['a'], { priority: 'urgent' });
    });

    await waitFor(() => {
      expect(store.writeIssue).toHaveBeenCalledTimes(1);
    });
    expect(currentToasts()).toEqual([]);
    expect(updateIssue).not.toHaveBeenCalled();
  });

  it('writes an issue the store does not hold to the server, overlaid here', async () => {
    const store = fakeStore([], () => ({ ok: false, reason: 'unheld' }));
    const hook = renderHook(() =>
      useOptimisticIssues('ws-1', ROWS, KEY, store)
    );

    act(() => {
      hook.result.current.update(['b'], { priority: 'urgent' });
    });

    expect(hook.result.current.issues[1]?.priority).toBe('urgent');
    await waitFor(() => {
      expect(updateIssue).toHaveBeenCalledWith('ws-1', 'b', {
        priority: 'urgent',
      });
    });
    expect(store.writeIssue).not.toHaveBeenCalled();
  });

  it('keeps a bulk change on the bulk route even when the store holds the issues', async () => {
    bulkUpdateIssues.mockImplementation((_workspaceId, body) =>
      Promise.resolve({
        issues: body.issue_ids.map((id) =>
          issue(id, { priority: 'urgent', updated_at: '2026-10-02T00:00:00Z' })
        ),
        skipped: [],
      })
    );
    const store = fakeStore(['a', 'b'], () => ({
      ok: false,
      reason: 'unheld',
    }));
    const hook = renderHook(() =>
      useOptimisticIssues('ws-1', ROWS, KEY, store)
    );

    act(() => {
      hook.result.current.update(['a', 'b'], { priority: 'urgent' });
    });

    expect(hook.result.current.issues.map((row) => row.priority)).toEqual([
      'urgent',
      'urgent',
    ]);
    await waitFor(() => {
      expect(bulkUpdateIssues).toHaveBeenCalledTimes(1);
    });
    expect(store.writeIssue).not.toHaveBeenCalled();
  });
});

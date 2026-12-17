/**
 * The issue view's read. An issue just opened from a list paints its list row
 * at once while the read still goes out and replaces it; any other issue waits
 * on the read.
 */

import { act, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { IssueRead } from '../types/Api';
import { forgetOpenedIssues, rememberOpenedIssue } from '../lib/openedIssues';
import { useIssueRead } from './useIssueRead';

const getIssueByKey =
  vi.fn<(workspaceId: string, key: string) => Promise<IssueRead>>();
const getIssue =
  vi.fn<(workspaceId: string, id: string) => Promise<IssueRead>>();

vi.mock('../api/issues', () => ({
  getIssueByKey: (workspaceId: string, key: string) =>
    getIssueByKey(workspaceId, key),
  getIssue: (workspaceId: string, id: string) => getIssue(workspaceId, id),
}));

const listed: IssueRead = {
  id: 'iss-1',
  workspace_id: 'ws-1',
  team_id: 'team-1',
  key: 'ENG-1',
  number: 1,
  title: 'From the list',
  body: null,
  status_id: 'st-todo',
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
  created_at: '2026-09-18T00:00:00Z',
  updated_at: '2026-09-18T00:00:00Z',
};

const read: IssueRead = { ...listed, title: 'From the read' };

/**
 * A read that stays in flight until `settle` is called.
 *
 * @returns The pending read and its resolver.
 */
const pendingRead = (): {
  promise: Promise<IssueRead>;
  settle: () => void;
} => {
  let settle = (): void => undefined;
  const promise = new Promise<IssueRead>((resolve) => {
    settle = () => {
      resolve(read);
    };
  });
  return { promise, settle };
};

describe('useIssueRead', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    forgetOpenedIssues();
  });

  it('paints an issue opened from a list before its read lands', async () => {
    const pending = pendingRead();
    getIssueByKey.mockReturnValue(pending.promise);
    rememberOpenedIssue('ws-1', listed);

    const { result } = renderHook(() =>
      useIssueRead('ws-1', 'ENG-1', 'key', { intervalMs: 60000 })
    );

    expect(result.current.data?.title).toBe('From the list');
    expect(result.current.isLoading).toBe(false);
    await waitFor(() => {
      expect(getIssueByKey).toHaveBeenCalledWith('ws-1', 'ENG-1');
    });

    await act(async () => {
      pending.settle();
      await pending.promise;
    });
    await waitFor(() => {
      expect(result.current.data?.title).toBe('From the read');
    });
  });

  it('paints a row peeked by id', async () => {
    getIssue.mockReturnValue(pendingRead().promise);
    rememberOpenedIssue('ws-1', listed);

    const { result } = renderHook(() =>
      useIssueRead('ws-1', 'iss-1', 'id', { intervalMs: 60000 })
    );

    expect(result.current.data?.title).toBe('From the list');
    await waitFor(() => {
      expect(getIssue).toHaveBeenCalledWith('ws-1', 'iss-1');
    });
  });

  it('waits on the read for an issue no list opened', async () => {
    getIssueByKey.mockReturnValue(pendingRead().promise);

    const { result } = renderHook(() =>
      useIssueRead('ws-1', 'ENG-1', 'key', { intervalMs: 60000 })
    );

    expect(result.current.data).toBeNull();
    expect(result.current.isLoading).toBe(true);
    await waitFor(() => {
      expect(getIssueByKey).toHaveBeenCalled();
    });
  });
});

/**
 * The newest unread rows, read on a change in the unread count. Covers that
 * only the changes the filter wants count, that nothing is read before the
 * first wanted change, and that each wanted change reads once more.
 */

import { renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { NotificationRead } from '../types/Api';
import {
  type UnreadChangeFilter,
  useNewestUnread,
  useUnreadChangeRead,
} from './useNewestUnread';

const listInbox =
  vi.fn<
    (
      workspaceId: string,
      query: unknown
    ) => Promise<{ notifications: NotificationRead[]; next_cursor: null }>
  >();

vi.mock('@webbpulse/auth/react', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  useQueryAuth: () => ({}),
}));

vi.mock('../api/views', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  listInbox: (workspaceId: string, query: unknown) =>
    listInbox(workspaceId, query),
}));

/**
 * An unread inbox row with the id given.
 *
 * @param id - The notification id.
 * @returns The row.
 */
const row = (id: string): NotificationRead => ({
  notification_id: id,
  workspace_id: 'ws',
  kind: 'commented',
  issue_id: `issue-${id}`,
  issue_key: 'ENG-1',
  issue_title: 'Fix the login page',
  team_id: 'team',
  comment_id: null,
  actor_id: 'u-2',
  actor_name: 'Olive',
  unread: true,
  summary: 'Olive commented',
  created_at: '2026-12-16T00:00:00Z',
  expires_at: 1798761600,
});

/**
 * A filter that wants a read whenever the count rises.
 *
 * @param before - The count before the change, or null before the first.
 * @param count - The count after it.
 * @returns Whether the count rose from a known value.
 */
const rose: UnreadChangeFilter = (before, count) =>
  before !== null && count > before;

beforeEach(() => {
  listInbox.mockReset();
});

describe('useUnreadChangeRead', () => {
  it('counts only the changes the filter wants', () => {
    const { result, rerender } = renderHook<number, { count: number | null }>(
      ({ count }) => useUnreadChangeRead(count, rose),
      { initialProps: { count: null } }
    );
    expect(result.current).toBe(0);

    rerender({ count: 2 });
    expect(result.current).toBe(0);

    rerender({ count: 3 });
    expect(result.current).toBe(1);

    rerender({ count: 1 });
    expect(result.current).toBe(1);

    rerender({ count: 4 });
    expect(result.current).toBe(2);
  });
});

describe('useNewestUnread', () => {
  it('reads nothing before the first wanted change', () => {
    const { result } = renderHook(() => useNewestUnread('ws', 0, 5));

    expect(result.current).toBeNull();
    expect(listInbox).not.toHaveBeenCalled();
  });

  it('reads nothing without a workspace', () => {
    renderHook(() => useNewestUnread('', 1, 5));

    expect(listInbox).not.toHaveBeenCalled();
  });

  it('reads the newest unread rows once for each wanted change', async () => {
    listInbox.mockResolvedValueOnce({
      notifications: [row('n-1')],
      next_cursor: null,
    });
    listInbox.mockResolvedValueOnce({
      notifications: [row('n-2'), row('n-1')],
      next_cursor: null,
    });
    const { result, rerender } = renderHook(
      ({ read }: { read: number }) => useNewestUnread('ws', read, 5),
      { initialProps: { read: 1 } }
    );

    await waitFor(() => {
      expect(result.current?.map((item) => item.notification_id)).toEqual([
        'n-1',
      ]);
    });
    expect(listInbox).toHaveBeenCalledWith('ws', { unread: true, limit: 5 });

    rerender({ read: 2 });

    await waitFor(() => {
      expect(result.current?.map((item) => item.notification_id)).toEqual([
        'n-2',
        'n-1',
      ]);
    });
    expect(listInbox).toHaveBeenCalledTimes(2);
  });
});

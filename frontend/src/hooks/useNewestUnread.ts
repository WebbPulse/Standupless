/**
 * The newest unread inbox rows, read when the polled unread count changes in
 * a way the caller cares about. The count is the trigger, so these rows are
 * not polled on their own: each wanted change starts one read under a new
 * key. The rows count as stale at once and a key nobody holds is dropped, so
 * a remount reads again rather than painting an answer to an earlier change,
 * and focus, visibility and reconnect never read them.
 */

import { useState } from 'react';
import { usePolledQuery } from '@webbpulse/api-client/react';
import { useQueryAuth } from '@webbpulse/auth/react';
import { listInbox } from '../api/views';
import { InboxListReadSchema } from '../api/schemas.generated';
import { READ_ON_MOUNT } from '../lib/polling';
import { newestUnreadKey } from '../lib/queryKeys';
import type { NotificationRead } from '../types/Api';

/** Decides whether a change in the unread count calls for a read. */
export type UnreadChangeFilter = (
  before: number | null,
  count: number
) => boolean;

/** The count a {@link useUnreadChangeRead} last saw, and how many reads it asked for. */
interface SeenCount {
  count: number | null;
  read: number;
}

/**
 * Counts the changes in the unread count that call for a read.
 *
 * @param count - The polled unread count, or null before it loads.
 * @param wants - Whether a change from `before` to `count` calls for a read.
 * @returns How many changes so far called for a read; 0 until the first.
 */
export const useUnreadChangeRead = (
  count: number | null,
  wants: UnreadChangeFilter
): number => {
  const [seen, setSeen] = useState<SeenCount>(() => ({
    count,
    read: count !== null && wants(null, count) ? 1 : 0,
  }));
  if (seen.count === count) return seen.read;
  const read =
    count !== null && wants(seen.count, count) ? seen.read + 1 : seen.read;
  setSeen({ count, read });
  return read;
};

/**
 * Reads the newest unread inbox rows once for each change `read` counts.
 *
 * @param workspaceId - The workspace whose inbox to read, or empty for none.
 * @param read - Which change this read answers, from {@link useUnreadChangeRead}; 0 reads nothing.
 * @param limit - How many of the newest unread rows to read.
 * @returns The rows, newest first, or null until the read for `read` lands.
 */
export const useNewestUnread = (
  workspaceId: string,
  read: number,
  limit: number
): NotificationRead[] | null => {
  const auth = useQueryAuth();
  const { data } = usePolledQuery(
    ({ signal }) => listInbox(workspaceId, { unread: true, limit }, signal),
    {
      parse: InboxListReadSchema,
      ...READ_ON_MOUNT,
      enabled: workspaceId !== '' && read > 0,
      queryKey: newestUnreadKey(workspaceId, limit, read),
      auth,
    }
  );
  return data?.notifications ?? null;
};

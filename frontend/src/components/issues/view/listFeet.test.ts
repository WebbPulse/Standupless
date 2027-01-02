/**
 * The feet of a list read as one query stand in the open groups with rows to
 * read, and a trailing one reaches rows no drawn group holds.
 */

import { describe, expect, it } from 'vitest';
import type { StatusGroupLoad } from '../../../lib/statusGroupLoading';
import { placeListFeet, type ListFeet } from './listFeet';

/**
 * Places the feet of a list grouped by assignee.
 *
 * @param unread - The counts still unread.
 * @param open - The open groups, of `u1`, `u2` and `none`.
 * @param groupBy - The view's grouping.
 * @param hasMore - Whether the list has a page left.
 * @returns The feet.
 */
const place = (
  unread: Record<string, number> | null,
  open: readonly string[],
  groupBy: 'assignee' | 'priority' = 'assignee',
  hasMore = true
): ListFeet => {
  const load: StatusGroupLoad = {
    requested: true,
    total: null,
    totalIsLowerBound: false,
    unread,
    loadedCount: 1,
    hasMore,
    isFetching: false,
    error: null,
    fetchNext: () => undefined,
  };
  return placeListFeet(
    load,
    { layout: 'list', groupBy },
    [],
    ['u1', 'u2', 'none'],
    open
  );
};

describe('placeListFeet', () => {
  it('gives each open group with rows to read a foot and one the retry', () => {
    expect(place({ u1: 0, u2: 3, none: 2 }, ['u1', 'u2', 'none'])).toEqual({
      keys: new Set(['u2', 'none']),
      retryKey: 'u2',
      trailing: false,
    });
  });

  it('reads nothing for rows that all belong to collapsed groups', () => {
    expect(place({ u1: 0, u2: 3 }, ['u1'])).toEqual({
      keys: new Set(),
      retryKey: null,
      trailing: false,
    });
  });

  it('trails the list for a group with no row read yet', () => {
    expect(place({ u1: 0, u9: 3 }, ['u1']).trailing).toBe(true);
  });

  it('trails the list when pages outlast the counts', () => {
    expect(place({ u1: 0, u2: 0 }, ['u1']).trailing).toBe(true);
  });

  it('uses the last open group for a grouping page one does not count', () => {
    expect(place({ 'st-todo': 9 }, ['u1', 'u2'], 'priority')).toEqual({
      keys: new Set(['u2']),
      retryKey: 'u2',
      trailing: false,
    });
    expect(place(null, []).retryKey).toBeNull();
  });

  it('places none once the list has ended', () => {
    expect(place({ u1: 2 }, ['u1'], 'assignee', false).keys.size).toBe(0);
  });
});

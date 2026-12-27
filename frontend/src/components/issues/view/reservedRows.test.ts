/**
 * How many unread rows a group holds space for, and the block that holds it.
 */

import { describe, expect, it, vi } from 'vitest';
import type { StatusGroupLoad } from '../../../lib/statusGroupLoading';
import {
  reservedRowsStyle,
  unreadInGroup,
  unreadInListGroup,
} from './reservedRows';

/**
 * A paging state.
 *
 * @param overrides - The fields to set.
 * @returns The paging.
 */
const paging = (overrides: Partial<StatusGroupLoad>): StatusGroupLoad => ({
  requested: true,
  total: 100,
  totalIsLowerBound: false,
  loadedCount: 30,
  hasMore: true,
  isFetching: false,
  error: null,
  fetchNext: vi.fn(),
  ...overrides,
});

const STATUSES = [
  { id: 'a', name: 'Todo', category: 'unstarted' as const, position: 0 },
  { id: 'b', name: 'Todo', category: 'unstarted' as const, position: 0 },
];

describe('unreadInGroup', () => {
  it('holds the rows an exact total has left', () => {
    expect(unreadInGroup(paging({}))).toBe(70);
  });

  it('holds nothing for a floor, an unknown total or an ended group', () => {
    expect(unreadInGroup(paging({ totalIsLowerBound: true }))).toBe(0);
    expect(unreadInGroup(paging({ total: null }))).toBe(0);
    expect(unreadInGroup(paging({ hasMore: false }))).toBe(0);
    expect(unreadInGroup(paging({ loadedCount: 120 }))).toBe(0);
  });
});

describe('unreadInListGroup', () => {
  const list = { layout: 'list' as const, groupBy: 'status' as const };

  it('sums the unread counts of every key the group covers', () => {
    expect(
      unreadInListGroup(
        paging({ unread: { a: 4, b: 6 } }),
        list,
        'unstarted:todo',
        STATUSES
      )
    ).toBe(10);
  });

  it('holds nothing without counts, for an uncounted grouping or at the end', () => {
    expect(
      unreadInListGroup(paging({}), list, 'unstarted:todo', STATUSES)
    ).toBe(0);
    expect(
      unreadInListGroup(
        paging({ unread: { a: 4 } }),
        { layout: 'list', groupBy: 'priority' },
        'high',
        STATUSES
      )
    ).toBe(0);
    expect(
      unreadInListGroup(
        paging({ unread: { a: 4 }, hasMore: false }),
        list,
        'unstarted:todo',
        STATUSES
      )
    ).toBe(0);
  });
});

describe('reservedRowsStyle', () => {
  it('is as tall as the rows it stands for', () => {
    expect(reservedRowsStyle(12).height).toBe('calc(var(--spacing-row) * 12)');
  });
});

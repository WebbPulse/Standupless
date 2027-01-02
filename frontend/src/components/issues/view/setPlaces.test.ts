/**
 * A row's place counts the rows its group still has to read, is unknown when
 * the server has not counted them, and follows the parent in a nested list.
 */

import { describe, expect, it, vi } from 'vitest';
import type { TreeRow } from '../../../lib/issueTree';
import type { StatusGroupLoad } from '../../../lib/statusGroupLoading';
import {
  knownUnread,
  rowPlaces,
  setSize,
  unreadInPart,
  unreadToShow,
  type GroupPaging,
} from './setPlaces';

/** A row as the tree lists it. */
type Row = TreeRow<{ id: string; parent_id: string | null }>;

/**
 * A row under the given parent.
 *
 * @param id - The row's id.
 * @param parentId - The parent row's id, or null at the top level.
 * @returns The row.
 */
const row = (id: string, parentId: string | null = null): Row => ({
  issue: { id, parent_id: parentId },
  depth: parentId === null ? 0 : 1,
  parentId,
  childCount: 0,
});

/**
 * A paging state with 70 of 100 rows left.
 *
 * @param overrides - The fields to set.
 * @returns The paging.
 */
const load = (overrides: Partial<StatusGroupLoad> = {}): StatusGroupLoad => ({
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

/** A list grouped by status whose display options hide nothing. */
const SHOWS_ALL: GroupPaging['state'] = {
  layout: 'list',
  groupBy: 'status',
  showSubIssues: true,
  completed: 'all',
};

/**
 * How a list grouped by status is read.
 *
 * @param overrides - The fields to set.
 * @returns The paging.
 */
const paging = (overrides: Partial<GroupPaging> = {}): GroupPaging => ({
  load: undefined,
  listLoad: undefined,
  state: SHOWS_ALL,
  statuses: [{ id: 'a', name: 'Todo', category: 'unstarted', position: 0 }],
  ...overrides,
});

const TODO = { key: 'unstarted:todo', field: 'status' } as const;
const ALL = { key: 'all', field: 'none' } as const;

describe('knownUnread', () => {
  it('is zero for a list read in full', () => {
    expect(knownUnread(TODO, paging())).toBe(0);
  });

  it("takes the group's own paging first", () => {
    expect(
      knownUnread(
        TODO,
        paging({ load: load(), listLoad: load({ unread: { a: 4 } }) })
      )
    ).toBe(70);
  });

  it("takes the group's share of a list read as one query", () => {
    expect(
      knownUnread(TODO, paging({ listLoad: load({ unread: { a: 4 } }) }))
    ).toBe(4);
    expect(knownUnread(ALL, paging({ listLoad: load() }))).toBe(70);
  });

  it('is unknown while an uncounted list has more to read', () => {
    expect(knownUnread(TODO, paging({ listLoad: load() }))).toBeNull();
    expect(
      knownUnread(TODO, paging({ load: load({ totalIsLowerBound: true }) }))
    ).toBeNull();
    expect(
      knownUnread(TODO, paging({ listLoad: load({ hasMore: false }) }))
    ).toBe(0);
  });
});

describe('unreadToShow', () => {
  const OPEN = { ...TODO, category: 'unstarted' } as const;
  const DONE = {
    key: 'completed:done',
    field: 'status',
    category: 'completed',
  } as const;
  const CANCELLED = { ...DONE, category: 'cancelled' } as const;
  const noSubs = { ...SHOWS_ALL, showSubIssues: false };
  const recent = { ...SHOWS_ALL, completed: 'past_week' } as const;

  it('is the unread count while nothing is hidden', () => {
    expect(unreadToShow(DONE, paging({ load: load() }))).toBe(70);
  });

  it('is unknown in every group while sub-issues are hidden', () => {
    for (const group of [OPEN, DONE, ALL]) {
      expect(
        unreadToShow(group, paging({ load: load(), state: noSubs }))
      ).toBeNull();
    }
  });

  it('is unknown where the completed window can hide rows', () => {
    const windowed = paging({ load: load(), state: recent });

    expect(unreadToShow(DONE, windowed)).toBeNull();
    expect(unreadToShow(CANCELLED, windowed)).toBeNull();
    expect(unreadToShow(ALL, windowed)).toBeNull();
    expect(
      unreadToShow({ key: 'high', field: 'priority' }, windowed)
    ).toBeNull();
    expect(unreadToShow(OPEN, windowed)).toBe(70);
  });

  it('is zero once the group is read, whatever is hidden', () => {
    const read = load({ hasMore: false });

    expect(unreadToShow(DONE, paging({ load: read, state: noSubs }))).toBe(0);
    expect(unreadToShow(DONE, paging({ load: read, state: recent }))).toBe(0);
  });
});

describe('setSize', () => {
  it('adds the unread rows to the ones held, or answers -1', () => {
    expect(setSize(30, 70)).toBe(100);
    expect(setSize(30, null)).toBe(-1);
  });

  it('knows the size of part of a group only once the group is read', () => {
    expect(setSize(3, unreadInPart(0))).toBe(3);
    expect(setSize(3, unreadInPart(70))).toBe(-1);
    expect(setSize(3, unreadInPart(null))).toBe(-1);
  });
});

describe('rowPlaces', () => {
  it('numbers a flat list through to its full size', () => {
    expect(rowPlaces([row('a'), row('b')], false, 3)).toEqual([
      { position: 1, size: 5 },
      { position: 2, size: 5 },
    ]);
  });

  it('places a nested row among the rows under the same parent', () => {
    const rows = [row('a'), row('a1', 'a'), row('a2', 'a'), row('b')];

    expect(rowPlaces(rows, true, 0)).toEqual([
      { position: 1, size: 2 },
      { position: 1, size: 2 },
      { position: 2, size: 2 },
      { position: 2, size: 2 },
    ]);
  });

  it('leaves nested sizes unknown while rows are still to be read', () => {
    expect(rowPlaces([row('a'), row('a1', 'a')], true, 3)).toEqual([
      { position: 1, size: -1 },
      { position: 1, size: -1 },
    ]);
  });
});

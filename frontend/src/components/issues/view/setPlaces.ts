/**
 * Where a row or card stands in its group, for `aria-posinset` and
 * `aria-setsize`. Only the rows near the viewport are in the page, so a screen
 * reader that counted them would announce a long group as a short one.
 */

import type {
  IssueContext,
  IssueGroup,
  ViewState,
} from '../../../lib/issueView';
import type { TreeIssue, TreeRow } from '../../../lib/issueTree';
import type { StatusGroupLoad } from '../../../lib/statusGroupLoading';
import { knownUnreadInGroup, knownUnreadInListGroup } from './reservedRows';

/** A row's place among the rows it is listed with. */
export interface SetPlace {
  /** Its position, from one. */
  position: number;
  /** How many there are, or -1 when that is not known. */
  size: number;
}

/** What a group's unread rows are worked out from. */
export interface GroupPaging {
  /** The group's own paging, when it is read a page at a time. */
  load: StatusGroupLoad | undefined;
  /** The whole list's paging, when it is read as one query. */
  listLoad: StatusGroupLoad | undefined;
  /** The view's layout, grouping and the options that hide rows. */
  state: Pick<ViewState, 'layout' | 'groupBy' | 'showSubIssues' | 'completed'>;
  /** Every status the view knows. */
  statuses: IssueContext['statuses'];
}

/** The `aria-setsize` of a set whose size is not known. */
const UNKNOWN_SIZE = -1;

/**
 * How many rows a group still has to read.
 *
 * @param group - The group.
 * @param paging - How the group and its list are read.
 * @returns The rows left, zero once all are read, or null when not known.
 */
export const knownUnread = (
  group: Pick<IssueGroup, 'key' | 'field'>,
  { load, listLoad, state, statuses }: GroupPaging
): number | null => {
  if (load !== undefined) return knownUnreadInGroup(load);
  if (listLoad === undefined) return 0;
  return group.field === 'none'
    ? knownUnreadInGroup(listLoad)
    : knownUnreadInListGroup(listLoad, state, group.key, statuses);
};

/**
 * Whether the display options can hide rows of a group once they are read. The
 * server's totals count those rows, so they say nothing exact about how many
 * will show. The completed window hides closed issues only, so it leaves a
 * group of an open status alone.
 *
 * @param group - The group.
 * @param state - The options that hide rows.
 * @returns True when a row still to be read may never show.
 */
const mayHideRows = (
  { field, category }: Pick<IssueGroup, 'field' | 'category'>,
  { showSubIssues, completed }: GroupPaging['state']
): boolean => {
  if (!showSubIssues) return true;
  if (completed === 'all') return false;
  return (
    field !== 'status' ||
    category === undefined ||
    category === 'completed' ||
    category === 'cancelled'
  );
};

/**
 * How many rows a group will show beyond the ones already read.
 *
 * @param group - The group.
 * @param paging - How the group and its list are read.
 * @returns The rows left to show, zero once all are read, or null when not
 *   known or when the display options may hide some of them.
 */
export const unreadToShow = (
  group: Pick<IssueGroup, 'key' | 'field' | 'category'>,
  paging: GroupPaging
): number | null => {
  const unread = knownUnread(group, paging);
  return unread !== 0 && mayHideRows(group, paging.state) ? null : unread;
};

/**
 * How many rows one part of a group holds or will hold, where the part is a
 * sub-group, a swimlane or the sub-issues of one parent. The server counts
 * groups, not their parts, so a part's size is known only once its group has
 * been read to the end.
 *
 * @param unread - How many rows the group still has to read, or null.
 * @returns Zero once the group is read, otherwise null.
 */
export const unreadInPart = (unread: number | null): number | null =>
  unread === 0 ? 0 : null;

/**
 * The size of a set of rows.
 *
 * @param held - How many of its rows are read.
 * @param unread - How many are not read yet, or null when not known.
 * @returns Its full size, or -1 when not known.
 */
export const setSize = (held: number, unread: number | null): number =>
  unread === null ? UNKNOWN_SIZE : held + unread;

/**
 * The place of each row of a flat or nested list. A nested row is placed among
 * the rows under the same parent, as its `aria-level` has it.
 *
 * @param rows - The rows, in the order they are listed.
 * @param nest - True when sub-issues are nested under their parents.
 * @param unread - How many rows the list still has to read, or null.
 * @returns Each row's place, in the same order.
 */
export const rowPlaces = <T extends TreeIssue>(
  rows: readonly TreeRow<T>[],
  nest: boolean,
  unread: number | null
): SetPlace[] => {
  if (!nest) {
    const size = setSize(rows.length, unread);
    return rows.map((_, index) => ({ position: index + 1, size }));
  }
  const counts = new Map<string | null, number>();
  const positions = rows.map(({ parentId }) => {
    const position = (counts.get(parentId) ?? 0) + 1;
    counts.set(parentId, position);
    return position;
  });
  const left = unreadInPart(unread);
  return rows.map(({ parentId }, index) => ({
    position: positions[index] ?? 1,
    size: setSize(counts.get(parentId) ?? 1, left),
  }));
};

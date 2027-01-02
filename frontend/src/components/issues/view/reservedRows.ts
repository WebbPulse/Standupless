/**
 * The space a list group holds for rows it will draw later: rows read but
 * not drawn yet by the progressive fill, and rows the server counted but no
 * page has read yet. Holding that space up front keeps every group's height,
 * and so the position of every group below it, fixed while pages land, so a
 * group already scrolled past never grows above the reader. A group whose
 * total is only a floor holds nothing for its unread rows, since its real
 * size is unknown.
 */

import type { CSSProperties } from 'react';
import { countedKeysOf, topGroupField } from '../../../lib/groupTotals';
import type { IssueContext, ViewState } from '../../../lib/issueView';
import type { StatusGroupLoad } from '../../../lib/statusGroupLoading';

/**
 * How many rows a status group read one page at a time, or a whole list read
 * as one query, still has to read.
 *
 * @param load - The group's or the list's paging.
 * @returns The rows left, zero once it has ended, or null when its total is a
 *   floor or unknown.
 */
export const knownUnreadInGroup = (load: StatusGroupLoad): number | null => {
  if (!load.hasMore) return 0;
  return load.total === null || load.totalIsLowerBound
    ? null
    : Math.max(0, load.total - load.loadedCount);
};

/**
 * How many rows a status group read one page at a time holds space for.
 *
 * @param load - The group's paging.
 * @returns The rows to hold space for, zero when the total is a floor or
 *   unknown, or the group has ended.
 */
export const unreadInGroup = (load: StatusGroupLoad): number =>
  knownUnreadInGroup(load) ?? 0;

/**
 * How many rows one group of a list read as one query still has to read,
 * from page one's per-group counts.
 *
 * @param load - The list's paging.
 * @param state - The view's layout and grouping.
 * @param groupKey - The group's key.
 * @param statuses - Every status the view knows.
 * @returns The rows left, zero once the list has ended, or null when page one
 *   did not count the grouping.
 */
export const knownUnreadInListGroup = (
  load: StatusGroupLoad,
  state: Pick<ViewState, 'layout' | 'groupBy'>,
  groupKey: string,
  statuses: IssueContext['statuses']
): number | null => {
  if (!load.hasMore) return 0;
  const unread = load.unread ?? null;
  if (unread === null) return null;
  const keys = countedKeysOf(topGroupField(state), groupKey, statuses);
  if (keys === null) return null;
  return keys.reduce((sum, key) => sum + (unread[key] ?? 0), 0);
};

/**
 * How many rows one group of a list read as one query holds space for.
 *
 * @param load - The list's paging.
 * @param state - The view's layout and grouping.
 * @param groupKey - The group's key.
 * @param statuses - Every status the view knows.
 * @returns The rows to hold space for, zero when page one did not count the
 *   grouping or the list has ended.
 */
export const unreadInListGroup = (
  load: StatusGroupLoad,
  state: Pick<ViewState, 'layout' | 'groupBy'>,
  groupKey: string,
  statuses: IssueContext['statuses']
): number => knownUnreadInListGroup(load, state, groupKey, statuses) ?? 0;

/**
 * The style of a block holding space for rows not drawn yet: as tall as that
 * many list rows at the current row height, faintly ruled like the rows it
 * stands for.
 *
 * @param rows - How many rows the block stands for.
 * @returns The block's inline style.
 */
export const reservedRowsStyle = (rows: number): CSSProperties => ({
  height: `calc(var(--spacing-row) * ${rows})`,
  backgroundImage:
    'repeating-linear-gradient(to bottom, transparent 0, transparent calc(var(--spacing-row) - 1px), color-mix(in srgb, var(--color-line) 60%, transparent) calc(var(--spacing-row) - 1px), color-mix(in srgb, var(--color-line) 60%, transparent) var(--spacing-row))',
});

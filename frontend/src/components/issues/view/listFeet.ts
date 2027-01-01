/**
 * Where a list read as one query draws its paging feet. A page can bring rows
 * to any group, so the loading row belongs inside each open group that still
 * has rows to read, never under a collapsed one, where it reads as that
 * group loading. When page one did not count the grouping there is no telling
 * which group a page fills, so the last open group stands for the list.
 */

import { countedKeysOf, topGroupField } from '../../../lib/groupTotals';
import type { IssueContext, ViewState } from '../../../lib/issueView';
import type { StatusGroupLoad } from '../../../lib/statusGroupLoading';

/** The feet of a list read as one query. */
export interface ListFeet {
  /** The groups that draw a foot. */
  keys: ReadonlySet<string>;
  /** The one group whose foot offers the retry, or null when none has a foot. */
  retryKey: string | null;
  /**
   * True when rows still to read belong to no group the list draws, or the
   * counts have run out before the pages have, so a foot with no placeholder
   * has to ask for them after the last group.
   */
  trailing: boolean;
}

/**
 * Places the feet of a list read as one query.
 *
 * @param load - The list's paging.
 * @param state - The view's layout and grouping.
 * @param statuses - Every status the view knows.
 * @param keys - Every group the list has, including the ones hidden from it.
 * @param open - The groups drawn and not collapsed, in order.
 * @returns The groups that draw a foot and whether one trails the list.
 */
export const placeListFeet = (
  load: StatusGroupLoad,
  state: Pick<ViewState, 'layout' | 'groupBy'>,
  statuses: IssueContext['statuses'],
  keys: readonly string[],
  open: readonly string[]
): ListFeet => {
  if (!load.hasMore)
    return { keys: new Set(), retryKey: null, trailing: false };
  const unread = load.unread ?? null;
  const field = topGroupField(state);
  const counted = new Map(
    keys.map((key) => [key, countedKeysOf(field, key, statuses)])
  );
  if (unread === null || [...counted.values()].includes(null)) {
    const last = open.at(-1) ?? null;
    return {
      keys: new Set(last === null ? [] : [last]),
      retryKey: last,
      trailing: false,
    };
  }
  const filling = open.filter((key) =>
    (counted.get(key) ?? []).some((id) => (unread[id] ?? 0) > 0)
  );
  const placed = new Set([...counted.values()].flatMap((ids) => ids ?? []));
  const waiting = Object.keys(unread).filter((id) => (unread[id] ?? 0) > 0);
  return {
    keys: new Set(filling),
    retryKey: filling[0] ?? null,
    trailing: waiting.length === 0 || waiting.some((id) => !placed.has(id)),
  };
};

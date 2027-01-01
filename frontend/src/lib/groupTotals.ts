/**
 * The real count a group header shows on a list read as one query. Page one
 * carries the list's exact count per status, and per assignee or project
 * when the read asks for that grouping, and the paging keeps how many of each
 * are not read yet. A group then counts the rows it holds now plus the ones
 * still unread, so its header neither grows as pages land nor lags a row
 * moved between groups. A grouping page one cannot count shows the rows held
 * and "+" while more pages remain.
 */

import type { CountState } from '@webbpulse/api-client';
import {
  ME,
  NONE,
  type IssueListFilters,
  type ListGroupTotalsBy,
} from '../api/issues';
import type { StatusRead } from '../types/Api';
import { FOCUS_FIELD } from './focusGrouping';
import { statusGroupKey, type GroupField, type ViewState } from './issueView';
import type { StatusGroupLoad } from './statusGroupLoading';
import { TRIAGE_GROUP_KEY } from './triageStatus';
import { TRIAGE_STATUS_ID } from './statusAppearance';

/**
 * The field a view's top-level groups are drawn by: a board with no grouping
 * draws status columns.
 *
 * @param state - The view's layout and grouping.
 * @returns The field each top-level group is one value of.
 */
export const topGroupField = (
  state: Pick<ViewState, 'layout' | 'groupBy'>
): GroupField =>
  state.layout === 'board' && state.groupBy === 'none'
    ? 'status'
    : state.groupBy;

/**
 * The grouping a list's page one is asked to count per group, for the
 * groupings the server counts beyond status: assignee and project from its
 * count slices, and Focus, which the server also pages section by section so
 * rows only ever arrive in or below the section being read.
 *
 * @param field - The field the view's top-level groups are drawn by.
 * @returns The grouping to ask for, or undefined for none.
 */
export const groupTotalsBy = (
  field: GroupField
): ListGroupTotalsBy | undefined => {
  if (field === 'assignee' || field === 'project') return field;
  return field === FOCUS_FIELD ? 'focus' : undefined;
};

/**
 * Whether a list is one person's assigned, created or subscribed issues across
 * teams, the lists the server can page by status group because it reads that
 * person's rows together.
 *
 * @param query - The list's filters.
 * @returns True when one person keys the list and no team narrows it.
 */
const listsOnePerson = (query: IssueListFilters): boolean => {
  const named = (value: string | string[] | undefined): boolean => {
    const values = value === undefined ? [] : [value].flat();
    return values.length === 1 && values[0] !== NONE;
  };
  if (query.team_id !== undefined || query.match === 'any') return false;
  return (
    query.subscriber_id === ME ||
    named(query.assignee_id) ||
    named(query.creator_id)
  );
};

/**
 * A list's query with its page one asked to count the view's groups. A list
 * of one person's issues grouped by status is also paged in group order, so
 * rows only ever arrive in or below the group being read; a board keeps its
 * own order, since its columns sit side by side and all show at once.
 *
 *
 * @param query - The list's filters and sort.
 * @param state - The view's layout and grouping.
 * @returns The query, naming `totals_by` when the grouping can be counted.
 */
export const withGroupTotals = (
  query: IssueListFilters,
  state: Pick<ViewState, 'layout' | 'groupBy'>
): IssueListFilters => {
  const field = topGroupField(state);
  if (field === 'status' && state.layout === 'list' && listsOnePerson(query))
    return { ...query, totals_by: 'status' };
  const by = groupTotalsBy(field);
  return by === undefined ? query : { ...query, totals_by: by };
};

/**
 * The keys page one's counts hold one group's issues under: the status ids
 * a status group merges, or the assignee or project id a group stands for.
 * Each key is named once: a workspace status is listed under every team that
 * uses it, and page one already counts it across all of them.
 *
 * @param field - The field the view's top-level groups are drawn by.
 * @param groupKey - The group's key.
 * @param statuses - Every status the view knows.
 * @returns The keys, or null when page one does not count this grouping.
 */
export const countedKeysOf = (
  field: GroupField,
  groupKey: string,
  statuses: readonly StatusRead[]
): readonly string[] | null => {
  if (groupTotalsBy(field) !== undefined) return [groupKey];
  if (field !== 'status') return null;
  if (groupKey === TRIAGE_GROUP_KEY) return [TRIAGE_STATUS_ID];
  return [
    ...new Set(
      statuses
        .filter((status) => statusGroupKey(status) === groupKey)
        .map((status) => status.id)
    ),
  ];
};

/**
 * The count one group of a list read as one query shows: its rows held plus
 * its rows not read yet while pages remain and page one counted the
 * grouping, the rows held as a floor while pages remain and it did not, and
 * the rows held once the whole list is read.
 *
 * @param load - The list's paging.
 * @param keys - The keys page one counted the group under, or null.
 * @param loadedCount - How many rows the group holds now.
 * @returns The count state to format.
 */
export const listGroupCount = (
  load: Pick<StatusGroupLoad, 'unread' | 'hasMore'>,
  keys: readonly string[] | null,
  loadedCount: number
): CountState => {
  const unread = load.unread ?? null;
  const total =
    unread === null || keys === null || !load.hasMore
      ? null
      : keys.reduce((sum, key) => sum + (unread[key] ?? 0), loadedCount);
  return {
    total,
    totalIsLowerBound: false,
    loadedCount,
    hasMore: load.hasMore,
  };
};

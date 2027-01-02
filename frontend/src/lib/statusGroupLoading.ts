/**
 * Which status groups of a grouped issue list are read, and in what order. A
 * list of one team grouped by status reads each status as its own paged
 * query, so the server pages every group off its own sort index: the active
 * groups first, started, then unstarted, then backlog, and the closed groups
 * only once they are opened or scrolled into view.
 */

import { formatCount } from '@webbpulse/api-client';
import type { IssueListFilters } from '../api/issues';
import type { StatusCategory } from '../types/Api';
import type { ViewState } from './issueView';

/** The categories read at once, in the order their groups are asked for. */
export const ACTIVE_LOAD_ORDER: readonly StatusCategory[] = [
  'started',
  'unstarted',
  'backlog',
];

/** The categories whose groups wait until they are opened or scrolled to. */
export const DEFERRED_CATEGORIES: readonly StatusCategory[] = [
  'completed',
  'cancelled',
];

/** One status as a group plan needs it. */
export interface PlannedStatus {
  id: string;
  category: StatusCategory;
  position: number;
}

/** The status groups a grouped list reads, each in load order. */
export interface StatusGroupPlan {
  /** Groups read as soon as the list mounts. */
  active: readonly string[];
  /** Groups read only once opened or scrolled into view. */
  deferred: readonly string[];
}

/** The filter keys that narrow a list by status, which a group read replaces. */
const STATUS_KEYS = [
  'status_id',
  'status_id_not',
  'status_category',
  'status_category_not',
] as const;

/** The filter keys that keep a list from paging one status at a time. */
const SPANNING_KEYS = [
  'team_id_in',
  'team_id_not',
  'groups',
  'include_archived',
  'archived_only',
  'include_triage',
  'include_sub_teams',
  'issue_id',
  'key',
] as const;

/**
 * The values of one filter key as a list.
 *
 * @param value - The filter's value, a single value or a list.
 * @returns The values.
 */
const valuesOf = (value: string | readonly string[] | undefined): string[] =>
  value === undefined ? [] : typeof value === 'string' ? [value] : [...value];

/**
 * A status category as a status reads it. The list route spells the closed
 * category `canceled`, statuses spell it `cancelled`.
 *
 * @param category - The category as a filter names it.
 * @returns The category as a status carries it.
 */
const statusCategoryOf = (category: string): string =>
  category === 'canceled' ? 'cancelled' : category;

/**
 * Whether a list can read its status groups one at a time: one team, matched
 * on every condition, with nothing that spans the archive, triage or other
 * teams, since each of those lives outside a status's own partition.
 *
 * @param query - The list's filters.
 * @returns True when every status group can be its own paged read.
 */
export const pagesByStatusGroup = (query: IssueListFilters): boolean =>
  typeof query.team_id === 'string' &&
  query.team_id !== '' &&
  query.match !== 'any' &&
  SPANNING_KEYS.every((key) => {
    const value = query[key];
    return value === undefined || value === false;
  });

/**
 * The status groups a grouped list reads: every status the list's own status
 * filters admit, active categories first in load order and each category in
 * position order, then the closed ones.
 *
 * @param query - The list's filters.
 * @param statuses - The team's statuses.
 * @returns The plan, or null when the list cannot page by status group.
 */
export const statusGroupPlan = (
  query: IssueListFilters,
  statuses: readonly PlannedStatus[]
): StatusGroupPlan | null => {
  if (!pagesByStatusGroup(query)) return null;
  const only = new Set(valuesOf(query.status_id));
  const not = new Set(valuesOf(query.status_id_not));
  const categories = new Set(
    valuesOf(query.status_category).map(statusCategoryOf)
  );
  const notCategories = new Set(
    valuesOf(query.status_category_not).map(statusCategoryOf)
  );
  const admitted = statuses
    .filter(
      (status) =>
        (only.size === 0 || only.has(status.id)) &&
        !not.has(status.id) &&
        (categories.size === 0 || categories.has(status.category)) &&
        !notCategories.has(status.category)
    )
    .sort((a, b) => a.position - b.position);
  const inCategories = (order: readonly StatusCategory[]): string[] =>
    order.flatMap((category) =>
      admitted
        .filter((status) => status.category === category)
        .map((status) => status.id)
    );
  return {
    active: inCategories(ACTIVE_LOAD_ORDER),
    deferred: inCategories(DEFERRED_CATEGORIES),
  };
};

/**
 * The query one status group is read with: the list's filters, its status
 * filters replaced by the group's one status. An open group drops the
 * closed-by-recency order, which reorders only closed rows, so the server
 * can still page it off the group's index.
 *
 * @param query - The list's filters.
 * @param statusId - The group's status.
 * @param closed - True for a completed or canceled group.
 * @returns The group's query.
 */
export const statusGroupQuery = (
  query: IssueListFilters,
  statusId: string,
  closed: boolean
): IssueListFilters => {
  const rest: IssueListFilters = { ...query };
  for (const key of STATUS_KEYS) delete rest[key];
  if (!closed) delete rest.completed_by_recency;
  return { ...rest, status_id: statusId };
};

/** The filter keys that order or count a list without changing what it holds. */
const UNNARROWING_KEYS: ReadonlySet<string> = new Set([
  ...STATUS_KEYS,
  'team_id',
  'sort',
  'reverse',
  'completed_by_recency',
  'totals_by',
  'limit',
]);

/**
 * The query that counts one closed group without reading its rows, or null
 * when the list is narrowed by anything beyond its team and its statuses. The
 * server answers a team's status from counts it maintains and pages one row
 * off that status's index, so the read stays cheap however large the group
 * is. Any other filter would have to be weighed row by row.
 *
 * @param query - The list's filters.
 * @param statusId - The closed group's status.
 * @returns The one-row query whose total counts the group, or null.
 */
export const closedGroupTotalQuery = (
  query: IssueListFilters,
  statusId: string
): IssueListFilters | null => {
  const { team_id: teamId } = query;
  if (teamId === undefined || !pagesByStatusGroup(query)) return null;
  const narrowed = Object.entries(query).some(
    ([key, value]) =>
      !UNNARROWING_KEYS.has(key) &&
      value !== undefined &&
      value !== false &&
      !(key === 'match' && value === 'all')
  );
  return narrowed ? null : { team_id: teamId, status_id: statusId, limit: 1 };
};

/**
 * Whether a view draws its rows in status groups: a list grouped by status,
 * or a board whose columns are statuses.
 *
 * @param state - The view's layout and grouping.
 * @returns True when every top-level group is one status.
 */
export const viewGroupsByStatus = (
  state: Pick<ViewState, 'layout' | 'groupBy'>
): boolean =>
  state.groupBy === 'status' ||
  (state.layout === 'board' && state.groupBy === 'none');

/** Where one status group of a grouped list stands, for its header and its foot. */
export interface StatusGroupLoad {
  /** True once the group's page one has been asked for. */
  requested: boolean;
  /**
   * The group's count, from its page one or, for a closed group not opened
   * yet, from a read of its count alone; null when not counted.
   */
  total: number | null;
  /** True when `total` is a floor rather than the exact count. */
  totalIsLowerBound: boolean;
  /**
   * For a list read as one query, how many issues are not read yet by status
   * id, or by the assignee or project id it was grouped by; null or absent
   * when page one counted no groups.
   */
  unread?: Readonly<Record<string, number>> | null;
  /** How many of the group's rows are loaded. */
  loadedCount: number;
  /** True while the group has a page left to read, or has not been read. */
  hasMore: boolean;
  /** True while one of the group's pages is being read. */
  isFetching: boolean;
  /** The last failure reading the group, or null. */
  error: unknown;
  /** Reads the group's next page, or its page one when it has not been read. */
  fetchNext: () => void;
}

/**
 * The count a status group's header shows: the group's total or its floor
 * once either is known, the rows loaded and a "+" while more remain
 * otherwise, and nothing for a group neither read nor counted.
 *
 * @param load - The group's paging.
 * @returns The count to show, or null to show none.
 */
export const groupLoadCount = (load: StatusGroupLoad): string | null =>
  load.requested || load.loadedCount > 0 || load.total !== null
    ? formatCount(load)
    : null;

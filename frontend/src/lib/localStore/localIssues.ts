/**
 * Answers an issue list's query from the local store's mirror, so a list
 * regroups and resorts without the network. Only a query the client can
 * decide exactly is answered: one scoped to named teams the store holds, with
 * filters on the fields every stored row carries. Anything else, such as a
 * text search, a relative cycle, a customer filter or ordering, archived work,
 * which the store never holds, or `any` matching, answers null and the list
 * reads from the server as before.
 *
 * A team's closed work is stored only once a view asks for it, so the answer
 * names the closed statuses still unread. A list must not present those as
 * complete.
 */

import type {
  FilterValues,
  IssueListFilters,
  OrderedIssueRead,
} from '../../api/issues';
import type { LocalMirror } from './mirror';
import type { SyncIssue } from './types';

/** A query's rows as the store holds them. */
export interface LocalIssueRead {
  /**
   * The rows the query matches, by id in the direction the query's sort breaks
   * its ties, so a stable sort of them lists ties as the server does.
   */
  issues: OrderedIssueRead[];
  /** The teams whose closed work the query can match but the store has not read. */
  closedPendingTeams: readonly string[];
  /** The closed statuses of those teams, whose groups are incomplete. */
  closedPendingStatuses: ReadonlySet<string>;
}

/** The filter keys the store decides, and the paging and order keys it ignores. */
const DECIDED_KEYS: ReadonlySet<string> = new Set([
  'team_id',
  'team_id_in',
  'status_id',
  'status_id_not',
  'status_category',
  'status_category_not',
  'assignee_id',
  'assignee_id_not',
  'creator_id',
  'creator_id_not',
  'priority',
  'priority_not',
  'label_id',
  'label_id_not',
  'label_id_all',
  'project_id',
  'project_id_not',
  'project_milestone_id',
  'project_milestone_id_not',
  'estimate',
  'estimate_not',
  'parent_id',
  'parent_id_not',
  'cycle_id',
  'cycle_id_not',
  'include_triage',
  'match',
  'sort',
  'reverse',
  'completed_by_recency',
  'cursor',
  'limit',
  'updated_since',
  'totals_by',
]);

/** The sorts that read customer requests, which no stored row carries. */
const SERVER_SORTS: ReadonlySet<string> = new Set([
  'customer_requests_desc',
  'customer_important_desc',
  'customer_revenue_desc',
]);

/** The sorts the server reads lowest first, breaking ties by the lower id. */
const CLIMBING_SORTS: ReadonlySet<string> = new Set([
  'key_asc',
  'due_asc',
  'sla_asc',
  'manual',
  'status_asc',
  'start_asc',
]);

/** Values the server resolves against the caller or a schedule, which the store cannot. */
const SERVER_RESOLVED: ReadonlySet<string> = new Set([
  'me',
  'my_teams',
  'current',
  'next',
  'previous',
  'triage',
]);

/** The value a filter's `none` matches. */
const NONE = 'none';

/** What a status filter compares an issue waiting in triage as. */
const TRIAGE = 'triage';

/** The status categories whose issues are closed work. */
const CLOSED_CATEGORIES: ReadonlySet<string> = new Set([
  'completed',
  'cancelled',
]);

/**
 * A filter's values as a list, splitting comma separated text.
 *
 * @param value - The filter's value.
 * @returns The values, or null when the filter is not set.
 */
const valuesOf = (value: FilterValues | undefined): string[] | null => {
  if (value === undefined) return null;
  const values = (Array.isArray(value) ? value : value.split(','))
    .map((item) => item.trim())
    .filter((item) => item !== '');
  return values.length === 0 ? null : values;
};

/**
 * A status category filter's values, reading the `canceled` spelling as `cancelled`.
 *
 * @param value - The filter's value.
 * @returns The categories, or null when the filter is not set.
 */
const categoriesOf = (value: FilterValues | undefined): string[] | null =>
  valuesOf(value)?.map((item) => (item === 'canceled' ? 'cancelled' : item)) ??
  null;

/**
 * The value a single-valued field matches as, `none` when it is unset.
 *
 * @param value - The row's value.
 * @returns The value to compare.
 */
const held = (value: string | null): string => value ?? NONE;

/**
 * Whether a single-valued field passes an `is any of` and an `is none of` filter.
 *
 * @param value - The row's value.
 * @param wanted - The values it must be one of, or null.
 * @param refused - The values it must not be, or null.
 * @returns True when it passes both.
 */
const passes = (
  value: string | null,
  wanted: readonly string[] | null,
  refused: readonly string[] | null
): boolean =>
  (wanted === null || wanted.includes(held(value))) &&
  (refused === null || !refused.includes(held(value)));

/**
 * Whether a query is one the store can decide exactly.
 *
 * @param query - The list's query.
 * @returns True when every set key is decided here and no value needs the server.
 */
const decidable = (query: IssueListFilters): boolean => {
  for (const [key, value] of Object.entries(query)) {
    if (value === undefined || value === false || value === '') continue;
    if (!DECIDED_KEYS.has(key)) return false;
    if (typeof value === 'string' || Array.isArray(value)) {
      const values = valuesOf(value) ?? [];
      if (values.some((item) => SERVER_RESOLVED.has(item))) return false;
    }
  }
  return (
    query.match !== 'any' &&
    (query.sort === undefined || !SERVER_SORTS.has(query.sort))
  );
};

/**
 * Orders rows by id the way the server breaks a sort's ties: the lower id
 * first in a climbing sort, the higher first in any other, and the other way
 * round when the sort is reversed.
 *
 * @param rows - The rows, ordered in place.
 * @param query - The list's query.
 * @returns The same rows.
 */
const inTieOrder = (
  rows: OrderedIssueRead[],
  query: IssueListFilters
): OrderedIssueRead[] => {
  const climbs =
    CLIMBING_SORTS.has(query.sort ?? '') !== (query.reverse === true);
  const before = climbs ? -1 : 1;
  return rows.sort((left, right) =>
    left.id === right.id ? 0 : left.id < right.id ? before : -before
  );
};

/**
 * An estimate as the server compares it, so `m` finds a t-shirt `M` and a
 * blank one counts as unset.
 *
 * @param value - The row's estimate or a filter's value.
 * @returns The value to compare, or null when unset.
 */
const estimateValue = (value: string | null): string | null => {
  const text = value?.trim() ?? '';
  if (text === '') return null;
  return text === NONE ? NONE : text.toUpperCase();
};

/**
 * An estimate filter's values, each as {@link estimateValue} reads a row's.
 *
 * @param value - The filter's value.
 * @returns The values, or null when the filter is not set.
 */
const estimatesOf = (value: FilterValues | undefined): string[] | null =>
  valuesOf(value)?.map((item) => estimateValue(item) ?? NONE) ?? null;

/**
 * The teams a query is scoped to.
 *
 * @param query - The list's query.
 * @returns The team ids, or null for a list not scoped to named teams.
 */
const scopedTeams = (query: IssueListFilters): string[] | null => {
  if (query.team_id !== undefined && query.team_id !== '') {
    return [query.team_id];
  }
  return valuesOf(query.team_id_in);
};

/**
 * Builds a row test for a query, given each status's category.
 *
 * @param query - The list's query.
 * @param categoryOf - A status id's category, or undefined when unknown.
 * @returns Whether a row matches the query, ignoring its team.
 */
const rowTest = (
  query: IssueListFilters,
  categoryOf: (statusId: string) => string | undefined
): ((issue: SyncIssue) => boolean) => {
  const statusIds = valuesOf(query.status_id);
  const statusIdsNot = valuesOf(query.status_id_not);
  const categories = categoriesOf(query.status_category);
  const categoriesNot = categoriesOf(query.status_category_not);
  const assignees = valuesOf(query.assignee_id);
  const assigneesNot = valuesOf(query.assignee_id_not);
  const creators = valuesOf(query.creator_id);
  const creatorsNot = valuesOf(query.creator_id_not);
  const priorities = valuesOf(query.priority);
  const prioritiesNot = valuesOf(query.priority_not);
  const labels = valuesOf(query.label_id);
  const labelsNot = valuesOf(query.label_id_not);
  const labelsAll = valuesOf(query.label_id_all);
  const projects = valuesOf(query.project_id);
  const projectsNot = valuesOf(query.project_id_not);
  const milestones = valuesOf(query.project_milestone_id);
  const milestonesNot = valuesOf(query.project_milestone_id_not);
  const estimates = estimatesOf(query.estimate);
  const estimatesNot = estimatesOf(query.estimate_not);
  const parents = valuesOf(query.parent_id);
  const parentsNot = valuesOf(query.parent_id_not);
  const cycles = valuesOf(query.cycle_id);
  const cyclesNot = valuesOf(query.cycle_id_not);

  return (issue) => {
    if (issue.deleted_at !== null) return false;
    if (issue.archived_at !== null) return false;
    if (query.include_triage !== true && issue.in_triage) return false;
    const shownStatus = issue.in_triage ? TRIAGE : issue.status_id;
    if (!passes(shownStatus, statusIds, statusIdsNot)) {
      return false;
    }
    const category = categoryOf(issue.status_id) ?? null;
    if (!passes(category, categories, categoriesNot)) {
      return false;
    }
    if (!passes(issue.assignee_id, assignees, assigneesNot)) return false;
    if (!passes(issue.created_by, creators, creatorsNot)) return false;
    if (!passes(issue.priority, priorities, prioritiesNot)) return false;
    if (!passes(issue.project_id, projects, projectsNot)) return false;
    if (!passes(issue.project_milestone_id, milestones, milestonesNot)) {
      return false;
    }
    if (!passes(estimateValue(issue.estimate), estimates, estimatesNot)) {
      return false;
    }
    if (!passes(issue.parent_id, parents, parentsNot)) return false;
    if (!passes(issue.cycle_id, cycles, cyclesNot)) return false;
    const carried = issue.label_ids;
    if (
      labels !== null &&
      !labels.some((label) =>
        label === NONE ? carried.length === 0 : carried.includes(label)
      )
    ) {
      return false;
    }
    if (
      labelsNot?.some((label) =>
        label === NONE ? carried.length === 0 : carried.includes(label)
      ) === true
    ) {
      return false;
    }
    if (labelsAll?.some((label) => !carried.includes(label)) === true) {
      return false;
    }
    return true;
  };
};

/** The list row made from each stored row, which is replaced and never changed in place. */
const listRows = new WeakMap<SyncIssue, OrderedIssueRead>();

/**
 * A stored row as the list route answers it, with no description: a list
 * never shows one, and the store keeps descriptions apart. The same stored row
 * answers with the same list row, so a list that regroups or sorts again does
 * not compare every issue field by field to find that none changed.
 *
 * @param issue - The stored row.
 * @returns The list row.
 */
const listRow = (issue: SyncIssue): OrderedIssueRead => {
  const made = listRows.get(issue);
  if (made !== undefined) return made;
  const { revision: _revision, ...row } = issue;
  const next = { ...row, body: null };
  listRows.set(issue, next);
  return next;
};

/**
 * Answers a list's query from the mirror, with this tab's pending edits laid
 * over the rows.
 *
 * @param mirror - The store's in-memory copy.
 * @param query - The list's query.
 * @returns The rows and what is still unread, or null when the store cannot
 *   answer this query exactly and the list must read from the server.
 */
export const readLocalIssues = (
  mirror: LocalMirror,
  query: IssueListFilters
): LocalIssueRead | null => {
  const reference = mirror.reference;
  if (reference === null || !decidable(query)) return null;
  const teams = scopedTeams(query);
  if (teams === null) return null;
  const categories = new Map<string, string>();
  for (const teamId of teams) {
    const meta = mirror.teams.get(teamId);
    const statuses = reference.team_statuses[teamId];
    if (meta?.cursor === undefined || meta.cursor === null) return null;
    if (statuses === undefined) return null;
    for (const status of statuses) categories.set(status.id, status.category);
  }
  const test = rowTest(query, (statusId) => categories.get(statusId));

  const closedPendingTeams: string[] = [];
  const closedPendingStatuses = new Set<string>();
  for (const teamId of teams) {
    if (mirror.teams.get(teamId)?.completeness === 'full') continue;
    const closed = (reference.team_statuses[teamId] ?? []).filter(
      (status) =>
        CLOSED_CATEGORIES.has(status.category) &&
        passes(
          status.id,
          valuesOf(query.status_id),
          valuesOf(query.status_id_not)
        ) &&
        passes(
          status.category,
          categoriesOf(query.status_category),
          categoriesOf(query.status_category_not)
        )
    );
    if (closed.length === 0) continue;
    closedPendingTeams.push(teamId);
    for (const status of closed) closedPendingStatuses.add(status.id);
  }

  const issues = teams.flatMap((teamId) =>
    mirror.visibleIssuesOfTeam(teamId).filter(test).map(listRow)
  );
  return {
    issues: inTieOrder(issues, query),
    closedPendingTeams,
    closedPendingStatuses,
  };
};

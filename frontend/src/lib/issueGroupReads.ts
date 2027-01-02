/**
 * Reading a grouped issue list one status group at a time. Each group is its
 * own cursor paged read of the list route, narrowed to its one status, so the
 * server pages it off that status's sort index and counts it on page one. A
 * group's cursor, page count and total travel with the rows, so a later page
 * of one group appends to the rows held without touching the others, and a
 * delta that the held rows can place moves the totals with it.
 */

import {
  NONE,
  listIssues,
  type IssueListFilters,
  type OrderedIssueRead,
} from '../api/issues';
import type { IssueListRead } from '../types/Api';
import { TRIAGE_STATUS_ID } from './statusAppearance';
import { closedGroupTotalQuery, statusGroupQuery } from './statusGroupLoading';

/** Where one status group's paging stands. */
export interface GroupCursor {
  /** The cursor of the group's next page, or null once it has ended. */
  cursor: string | null;
  /** How many pages of the group have been read. */
  pages: number;
  /** How many issues the group holds, from its page one; null when not counted. */
  total: number | null;
  /** True when `total` is a floor rather than the exact count. */
  totalIsLowerBound: boolean;
  /**
   * How many of the list's issues are not read yet, by the status id, or the
   * assignee or project id the read was grouped by, from page one's exact
   * per-group counts less the rows read since; null or absent when page one
   * counted no groups.
   */
  unread?: Readonly<Record<string, number>> | null;
  /**
   * Page one's counts as the server gave them, kept for a list counted by
   * Focus section: the rows held do not carry their section, so only equal
   * counts tell that nothing in the list moved.
   */
  counted?: Readonly<Record<string, number>>;
}

/** Every requested group's paging, by status id. */
export type GroupCursors = Readonly<Record<string, GroupCursor>>;

/** How many issues one closed group holds, counted without reading its rows. */
export type GroupTotal = Pick<GroupCursor, 'total' | 'totalIsLowerBound'>;

/** The counts of closed groups whose rows are not read, by status id. */
export type ClosedTotals = Readonly<Record<string, GroupTotal>>;

/** The rows of a grouped read and where each group's paging stands. */
export interface GroupedRows {
  issues: OrderedIssueRead[];
  groups: GroupCursors;
  /** The counts of the closed groups not read yet; absent when not counted. */
  closedTotals?: ClosedTotals | undefined;
}

/** A run of one group's pages. */
export interface GroupRun {
  statusId: string;
  issues: OrderedIssueRead[];
  group: GroupCursor;
  /** The delta cursor page one answered, or null for a later page. */
  syncedAt: string | null;
}

/** What one group's read starts from. */
export interface GroupStart {
  statusId: string;
  /** The paging held for the group, or null to read from page one. */
  from: GroupCursor | null;
  /** How many pages to read. */
  pages: number;
  /** True for a completed or canceled group. */
  closed: boolean;
}

/** A whole grouped read, with the delta cursor its polls resume from. */
export interface GroupsRead extends GroupedRows {
  /** The earliest delta cursor of the groups' page ones, or null. */
  syncedAt: string | null;
}

/** A run of pages of one list read, from page one or from a held cursor. */
export interface PageRun {
  issues: OrderedIssueRead[];
  /** The list's paging after the run. */
  paging: GroupCursor;
  /** The delta cursor page one answered, or null when the run began later. */
  syncedAt: string | null;
  /** The Focus section of each issue read, for a list counted by Focus. */
  focusSections?: Readonly<Record<string, string>>;
}

/**
 * The value a list's per-group counts are keyed by for one issue: its
 * assignee or project id when the read was grouped by one, `none` when the
 * issue has neither, the Focus section the server placed it in when the read
 * was grouped by Focus, and otherwise `triage` for an issue waiting in triage
 * and its status id for any other.
 *
 * @param issue - The issue.
 * @param query - The list's filters, naming the grouping counted.
 * @param sections - The Focus section of each issue on the page read, by id.
 * @returns The key its group is counted under.
 */
export const unreadKeyOf = (
  issue: OrderedIssueRead,
  query: IssueListFilters,
  sections?: Readonly<Record<string, string>> | null
): string => {
  switch (query.totals_by) {
    case 'focus':
      return sections?.[issue.id] ?? NONE;
    case 'assignee':
      return issue.assignee_id ?? NONE;
    case 'project':
      return issue.project_id ?? NONE;
    default:
      return issue.in_triage === true ? TRIAGE_STATUS_ID : issue.status_id;
  }
};

/**
 * Page one's exact per-group counts for a read: its group totals when it was
 * grouped by assignee, project or Focus, its status totals otherwise.
 *
 * @param page - The list's page one.
 * @param query - The list's filters, naming the grouping counted.
 * @returns The counts by key, or null when page one counted no groups.
 */
const pageGroupTotals = (
  page: IssueListRead,
  query: IssueListFilters
): Record<string, number> | null =>
  (query.totals_by === undefined || query.totals_by === 'status'
    ? page.status_totals
    : page.group_totals) ?? null;

/**
 * Takes a page's rows off the counts still unread, never below zero. A row
 * already held was taken off when it was first read, so it is passed over.
 *
 * @param unread - The counts still unread, by key.
 * @param page - The page read, its rows and the Focus section of each.
 * @param query - The list's filters, naming the grouping counted.
 * @param heldIds - The issues already held.
 * @returns The counts left unread.
 */
const readOff = (
  unread: Readonly<Record<string, number>>,
  page: Pick<IssueListRead, 'issues' | 'focus_sections'>,
  query: IssueListFilters,
  heldIds: ReadonlySet<string>
): Record<string, number> => {
  const left: Record<string, number> = { ...unread };
  for (const issue of page.issues) {
    if (heldIds.has(issue.id)) continue;
    const key = unreadKeyOf(issue, query, page.focus_sections);
    const held = left[key];
    if (held !== undefined) left[key] = Math.max(0, held - 1);
  }
  return left;
};

/**
 * Reads a run of a list's pages, from page one or from the cursor held,
 * stopping at the run's page count or the list's end. Page one's count is
 * kept for the pages after it, which the server does not count.
 *
 * @param workspaceId - The workspace the issues belong to.
 * @param query - The list's filters and sort.
 * @param from - The paging held, or null to read from page one.
 * @param pages - How many pages to read.
 * @param pageSize - The rows a page reads.
 * @param signal - Aborts the read.
 * @param onPage - Told the rows read so far after each page but the last.
 * @param heldIds - The issues already held, when the run resumes a list.
 * @returns The rows read and the list's paging after them.
 */
export const readPageRun = async (
  workspaceId: string,
  query: IssueListFilters,
  from: GroupCursor | null,
  pages: number,
  pageSize: number,
  signal: AbortSignal,
  onPage?: (partial: PageRun) => void,
  heldIds: ReadonlySet<string> = new Set()
): Promise<PageRun> => {
  const issues: OrderedIssueRead[] = [];
  let cursor = from === null ? null : from.cursor;
  let read = from === null ? 0 : from.pages;
  let total = from?.total ?? null;
  let totalIsLowerBound = from?.totalIsLowerBound ?? false;
  let unread = from?.unread ?? null;
  let counted = from?.counted;
  let syncedAt: string | null = null;
  let focusSections: Readonly<Record<string, string>> | undefined;
  const run = (): PageRun => ({
    issues: [...issues],
    paging: {
      cursor,
      pages: read,
      total,
      totalIsLowerBound,
      ...(unread === null ? {} : { unread }),
      ...(counted === undefined ? {} : { counted }),
    },
    syncedAt,
    ...(focusSections === undefined ? {} : { focusSections }),
  });
  // eslint-disable-next-line webbpulse-perf/no-full-drain -- bounded: reads one page when paging on, and on a resync only as many pages as the list already showed, so the rows scrolled to stay (STUP-1143, STUP-1134)
  for (let count = 0; count < pages; count += 1) {
    const first = read === 0;
    if (!first && cursor === null) break;
    if (count > 0) onPage?.(run());
    const page = await listIssues(
      workspaceId,
      {
        ...query,
        limit: pageSize,
        ...(cursor === null ? {} : { cursor }),
      },
      signal
    );
    issues.push(...page.issues);
    if (page.focus_sections != null)
      focusSections = { ...focusSections, ...page.focus_sections };
    cursor = page.next_cursor;
    read += 1;
    if (first) {
      total = page.total ?? null;
      totalIsLowerBound = page.total_is_lower_bound === true;
      syncedAt = page.synced_at ?? null;
      unread = pageGroupTotals(page, query);
      counted =
        query.totals_by === 'focus' && unread !== null ? unread : undefined;
    }
    if (unread !== null) unread = readOff(unread, page, query, heldIds);
  }
  return run();
};

/**
 * Reads a run of one status group's pages, from page one or from the cursor
 * held, stopping at the run's page count or the group's end.
 *
 * @param workspaceId - The workspace the issues belong to.
 * @param query - The list's filters and sort.
 * @param start - The group, where it resumes and how many pages to read.
 * @param pageSize - The rows a page reads.
 * @param signal - Aborts the read.
 * @returns The rows read and the group's paging after them.
 */
export const readGroupRun = async (
  workspaceId: string,
  query: IssueListFilters,
  start: GroupStart,
  pageSize: number,
  signal: AbortSignal
): Promise<GroupRun> => {
  const run = await readPageRun(
    workspaceId,
    statusGroupQuery(query, start.statusId, start.closed),
    start.from,
    start.pages,
    pageSize,
    signal
  );
  return {
    statusId: start.statusId,
    issues: run.issues,
    group: run.paging,
    syncedAt: run.syncedAt,
  };
};

/**
 * Appends a later page run to the rows held: its rows replace any held under
 * the same id, the rest go after the held rows, in the order read.
 *
 * @param held - The rows held.
 * @param more - The rows just read.
 * @returns The combined rows.
 */
export const withMoreRows = (
  held: readonly OrderedIssueRead[],
  more: readonly OrderedIssueRead[]
): OrderedIssueRead[] => {
  const fresh = new Map(more.map((issue) => [issue.id, issue]));
  const kept = held.filter((issue) => !fresh.has(issue.id));
  return [...kept, ...fresh.values()];
};

/**
 * Lays a later page of a list read as one query over the rows held when it
 * lands. A poll can count the list again while the page is on its way, so the
 * page's rows are taken off the counts held now, not the ones it set out with.
 *
 * @param held - The rows and paging held now.
 * @param run - The page just read.
 * @param query - The list's filters, naming the grouping counted.
 * @returns The combined rows, and the paging with the page's cursor.
 */
export const withListPage = (
  held: { issues: readonly OrderedIssueRead[]; more: GroupCursor },
  run: PageRun,
  query: IssueListFilters
): { issues: OrderedIssueRead[]; more: GroupCursor } => {
  const { cursor, pages } = run.paging;
  const unread = held.more.unread ?? null;
  return {
    issues: withMoreRows(held.issues, run.issues),
    more: {
      ...held.more,
      cursor,
      pages,
      ...(unread === null
        ? {}
        : {
            unread: readOff(
              unread,
              { issues: run.issues, focus_sections: run.focusSections ?? null },
              query,
              new Set(held.issues.map((issue) => issue.id))
            ),
          }),
    },
  };
};

/**
 * The earlier of two delta cursors, so a poll resumes from the oldest group
 * and misses no change any group could have.
 *
 * @param a - One cursor, or null.
 * @param b - The other, or null.
 * @returns The earlier cursor, or whichever is set.
 */
const earlier = (a: string | null, b: string | null): string | null => {
  if (a === null) return b;
  if (b === null) return a;
  return Date.parse(b) < Date.parse(a) ? b : a;
};

/**
 * Lays one group's run over the rows held: its rows replace any held under
 * the same id, the rest are appended, and its paging replaces the group's.
 *
 * @param held - The rows and paging held.
 * @param run - The run just read.
 * @returns The combined rows and paging.
 */
export const withGroupRun = (
  held: GroupedRows,
  run: GroupRun
): GroupedRows => ({
  issues: withMoreRows(held.issues, run.issues),
  groups: { ...held.groups, [run.statusId]: run.group },
});

/**
 * Reads every named group at once, the requests sent in the order named, and
 * hands each group's rows to `onGroup` as it lands while others are still
 * being read, so the first groups draw before the last answer.
 *
 * @param workspaceId - The workspace the issues belong to.
 * @param query - The list's filters and sort.
 * @param starts - The groups to read, in load order.
 * @param pageSize - The rows a page reads.
 * @param signal - Aborts the read.
 * @param onGroup - Told the rows read so far while groups are still pending.
 * @returns Every group's rows and paging, and the delta cursor to poll from.
 */
export const readGroups = async (
  workspaceId: string,
  query: IssueListFilters,
  starts: readonly GroupStart[],
  pageSize: number,
  signal: AbortSignal,
  onGroup?: (partial: GroupsRead) => void
): Promise<GroupsRead> => {
  const landed = new Map<string, GroupRun>();
  const assemble = (): GroupsRead => {
    let rows: GroupedRows = { issues: [], groups: {} };
    let syncedAt: string | null = null;
    for (const start of starts) {
      const run = landed.get(start.statusId);
      if (run === undefined) continue;
      rows = withGroupRun(rows, run);
      syncedAt = earlier(syncedAt, run.syncedAt);
    }
    return { ...rows, syncedAt };
  };
  await Promise.all(
    starts.map(async (start) => {
      const run = await readGroupRun(
        workspaceId,
        query,
        start,
        pageSize,
        signal
      );
      landed.set(start.statusId, run);
      if (landed.size < starts.length && !signal.aborted) {
        onGroup?.(assemble());
      }
    })
  );
  return assemble();
};

/**
 * Counts closed groups without reading their rows, one bounded read each. A
 * group whose count fails or cannot be had cheaply is left out, so its header
 * shows no count and the list itself never fails for it.
 *
 * @param workspaceId - The workspace the issues belong to.
 * @param query - The list's filters.
 * @param statusIds - The closed groups to count.
 * @param signal - Aborts the reads.
 * @returns The counts by status id.
 */
export const readClosedTotals = async (
  workspaceId: string,
  query: IssueListFilters,
  statusIds: readonly string[],
  signal: AbortSignal
): Promise<ClosedTotals> => {
  const totals: Record<string, GroupTotal> = {};
  await Promise.all(
    statusIds.map(async (statusId) => {
      const counted = closedGroupTotalQuery(query, statusId);
      if (counted === null) return;
      try {
        const page = await listIssues(workspaceId, counted, signal);
        if (page.total === undefined || page.total === null) return;
        totals[statusId] = {
          total: page.total,
          totalIsLowerBound: page.total_is_lower_bound === true,
        };
      } catch {
        return;
      }
    })
  );
  return totals;
};

/**
 * Moves an exact total by one row, leaving a floor or an uncounted group as
 * it is.
 *
 * @param group - The group's paging or count.
 * @param by - The change, +1 or -1.
 * @returns The group with its total moved.
 */
const shiftTotal = <T extends GroupTotal>(group: T, by: number): T =>
  group.total === null || group.totalIsLowerBound
    ? group
    : { ...group, total: Math.max(0, group.total + by) };

/**
 * What a delta asks of a list read with one query whose issues not read yet
 * are counted by group: `fold` when every count still holds, `recount` when
 * only the counts may be wrong, and `reread` when the rows may be too.
 */
export type DeltaEffect = 'fold' | 'recount' | 'reread';

/**
 * Works out what a delta does to a list whose pages are not all read and
 * whose unread issues are counted by group. A changed issue not held may now
 * sort among the rows held, so the list is read again. An id that left and is
 * not held may have been counted, or may never have matched the list, so the
 * rows stand and only the counts are read again.
 *
 * @param held - The rows held and the list's paging.
 * @param changed - The changed rows the delta answered.
 * @param removedIds - The ids that left the list.
 * @returns What the list has to read beyond the delta.
 */
export const deltaEffect = (
  held: {
    issues: readonly OrderedIssueRead[];
    more: GroupCursor | null;
  },
  changed: readonly OrderedIssueRead[],
  removedIds: readonly string[]
): DeltaEffect => {
  const more = held.more;
  if (more === null || more.cursor === null || (more.unread ?? null) === null)
    return 'fold';
  const ids = new Set(held.issues.map((issue) => issue.id));
  if (changed.some((issue) => !ids.has(issue.id))) return 'reread';
  return removedIds.some((id) => !ids.has(id)) ? 'recount' : 'fold';
};

/**
 * Whether two sets of counts agree, a group missing from one holding none.
 *
 * @param a - One set of counts, by key.
 * @param b - The other.
 * @returns True when every group holds as many in both.
 */
const sameCounts = (
  a: Readonly<Record<string, number>>,
  b: Readonly<Record<string, number>>
): boolean =>
  [...Object.keys(a), ...Object.keys(b)].every(
    (key) => (a[key] ?? 0) === (b[key] ?? 0)
  );

/**
 * Counts a part-read list again in one request of a single row, however many
 * pages are held, and takes the rows held off the new counts. The rows held
 * do not carry their Focus section, so a list counted by Focus keeps its
 * paging when the counts are the same as before and is read again otherwise.
 *
 * @param workspaceId - The workspace the issues belong to.
 * @param query - The list's filters and sort.
 * @param issues - The rows held, with the delta folded in.
 * @param more - The list's paging.
 * @param signal - Aborts the read.
 * @returns The paging with its counts replaced, or null when the list must be
 *   read again: its Focus counts moved, or the server no longer counts it by
 *   group.
 */
export const recountUnread = async (
  workspaceId: string,
  query: IssueListFilters,
  issues: readonly OrderedIssueRead[],
  more: GroupCursor,
  signal: AbortSignal
): Promise<GroupCursor | null> => {
  const page = await listIssues(workspaceId, { ...query, limit: 1 }, signal);
  const totals = pageGroupTotals(page, query);
  if (totals === null) return null;
  if (query.totals_by === 'focus')
    return more.counted !== undefined && sameCounts(more.counted, totals)
      ? more
      : null;
  return {
    ...more,
    total: page.total ?? null,
    totalIsLowerBound: page.total_is_lower_bound === true,
    unread: readOff(totals, { issues: [...issues] }, query, new Set()),
  };
};

/**
 * Folds a delta into grouped rows when the rows held can place every change:
 * each changed or removed issue is held, so its old group is known. A row
 * that moves to a group not read leaves the rows; a row moving between read
 * groups moves its count with it, as does one moving to or from a closed group
 * that is only counted. Answers null when the delta names an issue
 * not held, whose old group cannot be told, so the caller reads the groups
 * again rather than show a count the rows do not back.
 *
 * @param held - The rows and paging held.
 * @param changed - The changed rows the delta answered.
 * @param removedIds - The ids that left the list.
 * @returns The folded rows and paging, or null to read again.
 */
export const foldGroupDelta = (
  held: GroupedRows,
  changed: readonly OrderedIssueRead[],
  removedIds: readonly string[]
): GroupedRows | null => {
  const byId = new Map(held.issues.map((issue) => [issue.id, issue]));
  const groups: Record<string, GroupCursor> = { ...held.groups };
  const closedTotals: Record<string, GroupTotal> = { ...held.closedTotals };
  const shift = (statusId: string, by: number): void => {
    const group = groups[statusId];
    const counted = closedTotals[statusId];
    if (group !== undefined) groups[statusId] = shiftTotal(group, by);
    else if (counted !== undefined)
      closedTotals[statusId] = shiftTotal(counted, by);
  };
  const gone = new Set<string>();
  for (const id of removedIds) {
    const old = byId.get(id);
    if (old === undefined) return null;
    shift(old.status_id, -1);
    gone.add(id);
  }
  const fresh = new Map<string, OrderedIssueRead>();
  for (const issue of changed) {
    if (gone.has(issue.id)) continue;
    const old = byId.get(issue.id);
    if (old === undefined) return null;
    if (old.status_id !== issue.status_id) {
      shift(old.status_id, -1);
      shift(issue.status_id, 1);
    }
    if (groups[issue.status_id] === undefined) gone.add(issue.id);
    else fresh.set(issue.id, issue);
  }
  return {
    issues: held.issues
      .filter((issue) => !gone.has(issue.id))
      .map((issue) => fresh.get(issue.id) ?? issue),
    groups,
    ...(held.closedTotals === undefined ? {} : { closedTotals }),
  };
};

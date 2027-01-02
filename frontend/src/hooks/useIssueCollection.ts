/**
 * The rows an issue list or board is drawn from, and the one way they are
 * written. Reading pages through the list route up to a ceiling, because a
 * grouped view has to see every row to count and place them, and a board
 * column that stopped at the first page would hide cards without saying so.
 *
 * Only the first read, and a resync every few minutes, reads every page.
 * Between them a poll asks the list route for what changed since its cursor
 * and folds that into the rows held, which is most of the list's read cost
 * saved on a quiet workspace. Each delta sends back the ETag of the last one,
 * so a poll that finds nothing is a bodiless 304. The server asks for a full
 * read when a delta cannot be trusted, and a failed delta falls back to one.
 *
 * Writes are optimistic, through useOptimisticIssues. The changed rows are
 * laid over the read at once and stay there until the list re-reads a newer
 * version of the issue, so a row never flickers back to its old value between
 * the write landing and the next poll. A failed write drops its overlay and says so in a toast. A date
 * is written issue by issue, because the bulk route never takes dates.
 * Deleting hides the rows at once and puts back any the server refuses.
 * Archiving goes through the bulk route and does the same when the view
 * leaves archived issues out, as restoring does in the archive view. Every
 * landed change and archive is recorded for undo, and an undo lays the old
 * values over the rows the same way until the re-read catches up.
 *
 * With the local store open and holding the list's teams, a query it can
 * decide exactly is answered from the store instead, with no network read at
 * all: regrouping and resorting are then instant, and closed groups the store
 * has not read yet are marked incomplete until they load.
 */

import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
} from 'react';
import { useQueryAuth } from '@webbpulse/auth/react';
import {
  getPolledQueryData,
  invalidateQueries,
  prefetchPolledQuery,
  setPolledQueryData,
  usePolledQuery,
} from '@webbpulse/api-client/react';
import {
  BULK_MAX_ISSUES,
  bulkUpdateIssues,
  deleteIssue,
  listIssueDelta,
  type IssueListFilters,
  type OrderedIssueRead,
} from '../api/issues';
import { z } from 'zod';
import { IssueReadSchema } from '../api/schemas.generated';
import { errorMessage } from '../lib/errors';
import { mergeIssueDelta } from '../lib/issueDelta';
import {
  deltaEffect,
  foldGroupDelta,
  readClosedTotals,
  readGroupRun,
  readGroups,
  readPageRun,
  recountUnread,
  withListPage,
  withGroupRun,
  type ClosedTotals,
  type GroupCursor,
  type GroupCursors,
  type GroupStart,
  type GroupsRead,
  type PageRun,
} from '../lib/issueGroupReads';
import {
  closedGroupTotalQuery,
  type StatusGroupLoad,
  type StatusGroupPlan,
} from '../lib/statusGroupLoading';

export type { StatusGroupLoad } from '../lib/statusGroupLoading';
import { useRealtimePollMs } from '../lib/polling';
import { useLiveQueryKey } from '../lib/realtime';
import {
  useLocalIssues,
  type LocalIssues,
} from '../lib/localStore/useLocalIssues';
import { recordArchive, recordDelete } from '../lib/issueUndo';
import { showErrorToast } from '../lib/toast';
import {
  chunks,
  useOptimisticIssues,
  type IssueWrite,
} from './useOptimisticIssues';

/** How many rows one page reads, the list route's cap. */
export const PAGE_SIZE = 100;

/** The activity key of a list read as one query, apart from any status id. */
const WHOLE_LIST = '';

/** How often the rows are re-read. */
const POLL_MS = 30000;

/** How long deltas run before the rows are read in full again, as a safety net. */
export const RESYNC_MS = 10 * 60 * 1000;

/** The pages of the list route read so far, and where the list's paging stands. */
interface CollectionRead {
  issues: OrderedIssueRead[];
  /**
   * The paging of a list read as one query, or null for a list read one
   * status group at a time, whose groups page apart.
   */
  more: GroupCursor | null;
  /** The cursor the next delta sends, or null when the server gave none. */
  syncedAt: string | null;
  /** When the rows were last read in full, in epoch milliseconds. */
  fullAt: number;
  /** The ETag of the last delta answered for `syncedAt`, sent back next poll. */
  etag: string | undefined;
  /** Each status group's paging, for a list read one status group at a time. */
  groups?: GroupCursors | undefined;
  /** The counts of the closed groups not read yet, by status id. */
  closedTotals?: ClosedTotals | undefined;
  /** The `fullAt` of the read `closedTotals` were counted for. */
  closedTotalsFor?: number | undefined;
}

/** The shape of a {@link GroupCursor} as the polled cache hands it back. */
const GroupCursorShape = z.object({
  cursor: z.string().nullable(),
  pages: z.number(),
  total: z.number().nullable(),
  totalIsLowerBound: z.boolean(),
  unread: z.record(z.string(), z.number()).nullable().optional(),
  counted: z.record(z.string(), z.number()).optional(),
});

/** The shape of a {@link CollectionRead} as the polled cache hands it back. */
const CollectionReadShape = z.object({
  issues: z.array(IssueReadSchema),
  more: GroupCursorShape.nullable(),
  syncedAt: z.string().nullable(),
  fullAt: z.number(),
  etag: z.union([z.string(), z.undefined()]),
  groups: z.record(z.string(), GroupCursorShape).optional(),
  closedTotals: z
    .record(
      z.string(),
      GroupCursorShape.pick({ total: true, totalIsLowerBound: true })
    )
    .optional(),
  closedTotalsFor: z.number().optional(),
});

/**
 * Checks a {@link CollectionRead} without copying it, so a 304 that keeps the
 * held read hands back the same rows and nothing downstream re-renders.
 */
const CollectionReadSchema = z.custom<CollectionRead>(
  (value) => CollectionReadShape.safeParse(value).success
);

/** The rows a delta builds on, and the query they were read for. */
interface HeldRead {
  key: string;
  read: CollectionRead;
}

/** What {@link useIssueCollection} hands back. */
export interface IssueCollection {
  /** The rows with every pending and confirmed write applied. */
  issues: OrderedIssueRead[];
  isLoading: boolean;
  error: unknown;
  /**
   * The paging of a list read as one query: its count, and the next page to
   * read when its foot nears the viewport. Absent for a list read one status
   * group at a time.
   */
  more?: StatusGroupLoad | undefined;
  /**
   * True while the first page is shown and the pages after it are still
   * being read.
   */
  loadingMore?: boolean;
  /** The key the rows are read under, for a caller that wants to refresh them. */
  queryKey: readonly string[];
  /**
   * Writes a change to the given issues. `change` is one change for all of
   * them, or a function answering each issue's own change, or null to leave
   * that issue alone.
   */
  update: IssueWrite;
  /** Deletes the given issues, hiding them until the server answers. */
  remove?: (ids: readonly string[]) => Promise<void>;
  /**
   * Archives the given issues, or restores them with `restore`. Archived rows
   * leave a view that does not list archived issues at once.
   */
  archive?: (ids: readonly string[], restore?: boolean) => Promise<void>;
  /** True when the rows are the archive alone, so a restore hides them. */
  archivedOnly?: boolean;
  /**
   * Each status group's paging by status id, for a list read one status group
   * at a time. Absent for a list read as one query.
   */
  groups?: ReadonlyMap<string, StatusGroupLoad> | undefined;
}

/** Hands over the rows read so far while later pages are still being read. */
type FirstPageListener = (read: CollectionRead) => void;

/**
 * A run of the list's pages as the rows a poll holds.
 *
 * @param run - The pages read.
 * @returns The rows, the list's paging and the delta cursor.
 */
const runRead = (run: PageRun): CollectionRead => ({
  issues: run.issues,
  more: run.paging,
  syncedAt: run.syncedAt,
  fullAt: Date.now(),
  etag: undefined,
});

/**
 * Reads a list as one query: page one, or on a resync as many pages as the
 * rows held had read, so the rows scrolled to stay. Later pages are read as
 * the list's foot nears the viewport.
 *
 * @param workspaceId - The workspace the issues belong to.
 * @param query - The list filters and sort.
 * @param held - The rows read last for this query, or null.
 * @param signal - Aborts the read.
 * @param onFirstPage - Called with the rows read so far when more pages of a
 *   resync follow, so a view can draw them before the rest land.
 * @returns The rows read and the list's paging.
 */
const readAll = async (
  workspaceId: string,
  query: IssueListFilters,
  held: CollectionRead | null,
  signal: AbortSignal,
  onFirstPage?: FirstPageListener
): Promise<CollectionRead> =>
  runRead(
    await readPageRun(
      workspaceId,
      query,
      null,
      Math.max(1, held?.more?.pages ?? 1),
      PAGE_SIZE,
      signal,
      onFirstPage === undefined
        ? undefined
        : (partial) => {
            onFirstPage(runRead(partial));
          }
    )
  );

/**
 * Folds what changed since `held` into it, or answers null when the server
 * asks for a full read or the change may belong among the rows held. A change
 * that can only leave the group counts wrong reads the counts alone again. An
 * unchanged answer, a 304 included, hands back `held` itself, so a quiet poll
 * renders nothing.
 */
const readDelta = async (
  workspaceId: string,
  query: IssueListFilters,
  held: CollectionRead,
  since: string,
  signal: AbortSignal
): Promise<CollectionRead | null> => {
  const { page, etag } = await listIssueDelta(
    workspaceId,
    { ...query, updated_since: since },
    held.etag,
    signal
  );
  if (page === null) return held;
  if (page.resync_required === true) return null;
  const removedIds = page.removed_ids ?? [];
  const syncedAt = page.synced_at ?? since;
  if (page.issues.length === 0 && removedIds.length === 0) {
    return syncedAt === held.syncedAt && etag === held.etag
      ? held
      : { ...held, syncedAt, etag };
  }
  const effect = deltaEffect(held, page.issues, removedIds);
  if (effect === 'reread') return null;
  const issues = mergeIssueDelta(
    held.issues,
    { issues: page.issues, removedIds },
    query.sort ?? 'updated_desc',
    held.more !== null && held.more.cursor !== null
      ? held.issues.length
      : undefined,
    {
      reverse: query.reverse === true,
      completedByRecency: query.completed_by_recency === true,
    }
  );
  if (effect === 'fold' || held.more === null)
    return { ...held, syncedAt, etag, issues };
  const more = await recountUnread(
    workspaceId,
    query,
    issues,
    held.more,
    signal
  );
  return more === null ? null : { ...held, syncedAt, etag, issues, more };
};

/**
 * Folds a delta into rows read by status group, or answers null when the
 * held rows cannot place it or the server asks for a full read. An unchanged
 * answer hands back `held` itself.
 */
const readGroupDelta = async (
  workspaceId: string,
  query: IssueListFilters,
  held: CollectionRead & { groups: GroupCursors },
  since: string,
  signal: AbortSignal
): Promise<CollectionRead | null> => {
  const { page, etag } = await listIssueDelta(
    workspaceId,
    { ...query, updated_since: since },
    held.etag,
    signal
  );
  if (page === null) return held;
  if (page.resync_required === true) return null;
  const removedIds = page.removed_ids ?? [];
  const syncedAt = page.synced_at ?? since;
  if (page.issues.length === 0 && removedIds.length === 0) {
    return syncedAt === held.syncedAt && etag === held.etag
      ? held
      : { ...held, syncedAt, etag };
  }
  const folded = foldGroupDelta(held, page.issues, removedIds);
  return folded === null ? null : { ...held, ...folded, syncedAt, etag };
};

/**
 * The groups a full grouped read asks for: the plan's active groups, then any
 * other group already read, each for as many pages as it held.
 *
 * @param plan - The list's status groups.
 * @param held - The rows read last, or null.
 * @param opened - Deferred groups opened since, not yet in `held`.
 * @returns The groups to read, in load order.
 */
const groupStarts = (
  plan: StatusGroupPlan,
  held: CollectionRead | null,
  opened: ReadonlySet<string>
): GroupStart[] => {
  const known = new Set([...plan.active, ...plan.deferred]);
  const read = held?.groups ?? {};
  const ids = [
    ...plan.active,
    ...plan.deferred.filter((id) => id in read || opened.has(id)),
  ].filter((id, index, all) => known.has(id) && all.indexOf(id) === index);
  return ids.map((statusId) => ({
    statusId,
    from: null,
    pages: Math.max(1, read[statusId]?.pages ?? 1),
    closed: plan.deferred.includes(statusId),
  }));
};

/** Counts of closed groups that have landed, and the read they belong to. */
interface LandedTotals {
  /** The `fullAt` of the read they were counted for. */
  fullAt: number;
  totals: ClosedTotals;
}

/** How many lists' landed counts are held for the hook that folds them in. */
const LANDED_TOTALS_HELD = 8;

/** The latest counts of closed groups landed for each list, by serialized key. */
const landedTotals = new Map<string, LandedTotals>();

/**
 * Holds counts that landed after their list's rows, and tells every hook.
 *
 * @param key - The list's serialized query key.
 * @param landed - The counts and the read they belong to.
 */
const holdLandedTotals = (key: string, landed: LandedTotals): void => {
  landedTotals.delete(key);
  landedTotals.set(key, landed);
  while (landedTotals.size > LANDED_TOTALS_HELD) {
    const oldest = landedTotals.keys().next().value;
    if (oldest === undefined) break;
    landedTotals.delete(oldest);
  }
  notifyReads();
};

/**
 * Folds landed counts into the read they were counted for, keeping every row
 * and page that read has gained since.
 *
 * @param read - The read held now.
 * @param landed - The counts.
 * @returns The read with its counts, or null when they belong to another read
 *   or are already in it.
 */
const withLandedTotals = (
  read: CollectionRead,
  landed: LandedTotals
): CollectionRead | null =>
  read.fullAt !== landed.fullAt || read.closedTotalsFor === landed.fullAt
    ? null
    : {
        ...read,
        closedTotals: { ...read.closedTotals, ...landed.totals },
        closedTotalsFor: landed.fullAt,
      };

/**
 * One poll of a list read by status group: a delta over the rows held when
 * they are fresh and can place it, otherwise every group read again. The
 * closed groups left unread are counted beside that read and never waited on:
 * their counts go to {@link holdLandedTotals} when they land, so a slow count
 * holds up neither a row nor the next page. Until then the counts held before
 * stand.
 */
const readGroupedCollection = async (
  key: string,
  workspaceId: string,
  query: IssueListFilters,
  plan: StatusGroupPlan,
  held: CollectionRead | null,
  opened: ReadonlySet<string>,
  signal: AbortSignal,
  onFirstPage?: FirstPageListener
): Promise<CollectionRead> => {
  const syncedAt = held?.syncedAt ?? null;
  const groups = held?.groups;
  if (
    held !== null &&
    groups !== undefined &&
    syncedAt !== null &&
    Date.now() - held.fullAt < RESYNC_MS
  ) {
    try {
      const next = await readGroupDelta(
        workspaceId,
        query,
        { ...held, groups },
        syncedAt,
        signal
      );
      if (next !== null) return next;
    } catch (cause) {
      if (signal.aborted) throw cause;
    }
  }
  const starts = groupStarts(plan, groups === undefined ? null : held, opened);
  const asked = new Set(starts.map((start) => start.statusId));
  const uncounted = plan.deferred.filter(
    (id) => !asked.has(id) && closedGroupTotalQuery(query, id) !== null
  );
  const fullAt = Date.now();
  landedTotals.delete(key);
  if (uncounted.length > 0) {
    void readClosedTotals(workspaceId, query, uncounted, signal).then(
      (totals) => {
        if (!signal.aborted) holdLandedTotals(key, { fullAt, totals });
      }
    );
  }
  const asRead = (rows: GroupsRead): CollectionRead => ({
    ...rows,
    more: null,
    fullAt,
    etag: undefined,
    ...(held?.closedTotals === undefined
      ? {}
      : {
          closedTotals: held.closedTotals,
          closedTotalsFor: held.closedTotalsFor,
        }),
  });
  const read = await readGroups(
    workspaceId,
    query,
    starts,
    PAGE_SIZE,
    signal,
    onFirstPage === undefined
      ? undefined
      : (partial) => {
          onFirstPage(asRead(partial));
        }
  );
  return asRead(read);
};

/**
 * One poll: a delta over the rows held when they are fresh enough and read
 * for the same query, otherwise every page.
 *
 * @param workspaceId - The workspace the issues belong to.
 * @param query - The list filters and sort.
 * @param held - The rows read last for this query, or null.
 * @param signal - Aborts the read.
 * @param onFirstPage - Called with the first page of a full read when more
 *   pages follow.
 * @returns The rows for this poll.
 */
const readCollection = async (
  workspaceId: string,
  query: IssueListFilters,
  held: CollectionRead | null,
  signal: AbortSignal,
  onFirstPage?: FirstPageListener
): Promise<CollectionRead> => {
  const syncedAt = held?.syncedAt ?? null;
  if (
    held !== null &&
    syncedAt !== null &&
    Date.now() - held.fullAt < RESYNC_MS
  ) {
    try {
      const next = await readDelta(workspaceId, query, held, syncedAt, signal);
      if (next !== null) return next;
    } catch (cause) {
      if (signal.aborted) throw cause;
    }
  }
  return readAll(workspaceId, query, held, signal, onFirstPage);
};

/**
 * The key an issue collection is read under, shared by the hook and
 * {@link prefetchIssueCollection} so a prefetch lands where the hook reads.
 *
 * @param workspaceId - The workspace the issues belong to.
 * @param scope - What the rows belong to, such as a team.
 * @param query - The list filters and sort.
 * @param byStatusGroup - True for a list read one status group at a time,
 *   whose rows are held apart from the same query read whole.
 * @returns The query key.
 */
export const issueCollectionKey = (
  workspaceId: string,
  scope: string,
  query: IssueListFilters,
  byStatusGroup = false
): readonly string[] =>
  byStatusGroup
    ? ['issue-collection', workspaceId, scope, JSON.stringify(query), 'groups']
    : ['issue-collection', workspaceId, scope, JSON.stringify(query)];

/** How many finished prefetched reads are held for a hook's first delta. */
const PREFETCHED_READS_HELD = 8;

/** First pages of prefetches still reading their later pages, by serialized key. */
const prefetchedFirstPages = new Map<string, CollectionRead>();

/** Finished prefetched reads not yet taken over by a hook, by serialized key. */
const prefetchedReads = new Map<string, CollectionRead>();

/** Hooks waiting on a prefetched first page or on counts still landing. */
const readListeners = new Set<() => void>();

/** Tells every waiting hook that a first page came or went, or counts landed. */
const notifyReads = (): void => {
  for (const listener of readListeners) listener();
};

/**
 * Subscribes to prefetched first pages and landed counts.
 *
 * @param listener - Called when one arrives or is dropped.
 * @returns The unsubscribe call.
 */
const subscribeReads = (listener: () => void): (() => void) => {
  readListeners.add(listener);
  return () => {
    readListeners.delete(listener);
  };
};

/**
 * Holds a finished prefetched read for the hook that mounts on its key, so the
 * hook's next poll asks for a delta instead of every page again.
 */
const holdPrefetchedRead = (key: string, read: CollectionRead): void => {
  prefetchedReads.delete(key);
  prefetchedReads.set(key, read);
  while (prefetchedReads.size > PREFETCHED_READS_HELD) {
    const oldest = prefetchedReads.keys().next().value;
    if (oldest === undefined) break;
    prefetchedReads.delete(oldest);
  }
};

/**
 * Hands over the prefetched read held for a key, once.
 *
 * @param key - The serialized query key.
 * @returns The read, or null when none is held.
 */
const takePrefetchedRead = (key: string): CollectionRead | null => {
  const read = prefetchedReads.get(key) ?? null;
  prefetchedReads.delete(key);
  return read;
};

/**
 * Starts the read {@link useIssueCollection} makes for the same arguments,
 * under the same key, before the hook mounts. A hook that mounts while it
 * runs joins it rather than reading again, draws its first page as soon as
 * that lands, and polls for deltas from it afterwards. A cached read fresher
 * than the poll interval is left alone. Never rejects.
 *
 * @param workspaceId - The workspace the issues belong to.
 * @param scope - What the rows belong to, such as a team.
 * @param query - The list filters and sort.
 * @param statusGroups - The status groups a list read one group at a time
 *   reads, as the hook will be given them; null or absent reads it whole.
 * @returns A promise that settles once the read has.
 */
export const prefetchIssueCollection = (
  workspaceId: string,
  scope: string,
  query: IssueListFilters,
  statusGroups: StatusGroupPlan | null = null
): Promise<void> => {
  if (workspaceId === '') return Promise.resolve();
  const queryKey = issueCollectionKey(
    workspaceId,
    scope,
    query,
    statusGroups !== null
  );
  const key = JSON.stringify(queryKey);
  return prefetchPolledQuery(
    queryKey,
    async ({ signal }) => {
      const onPartial = (partial: CollectionRead): void => {
        if (signal.aborted) return;
        prefetchedFirstPages.set(key, partial);
        notifyReads();
      };
      const read =
        statusGroups === null
          ? await readAll(workspaceId, query, null, signal, onPartial)
          : await readGroupedCollection(
              key,
              workspaceId,
              query,
              statusGroups,
              null,
              new Set(),
              signal,
              onPartial
            );
      holdPrefetchedRead(key, read);
      return read;
    },
    { staleTimeMs: POLL_MS }
  ).finally(() => {
    if (prefetchedFirstPages.delete(key)) notifyReads();
  });
};

/** How {@link useIssueCollection} behaves beyond its query. */
export interface IssueCollectionOptions {
  /**
   * Keeps showing the last rows read while a changed query reads, rather than
   * dropping back to loading, for a list whose query grows as it pages.
   */
  holdRows?: boolean;
  /**
   * Reads the list one status group at a time, under a key of its own: the
   * active groups at once, each deferred group once its `fetchNext` is
   * called. Null or absent reads the list as one query.
   */
  statusGroups?: StatusGroupPlan | null | undefined;
}

/** A status group's read in flight or failed, by status id. */
interface GroupActivity {
  fetching: ReadonlySet<string>;
  errors: ReadonlyMap<string, unknown>;
}

/**
 * Groups whose next page was asked for while the list's first read was still
 * landing, to read once it has.
 */
interface AwaitedGroups {
  /** The serialized key of the list they were asked for on. */
  key: string;
  statusIds: ReadonlySet<string>;
}

/**
 * Counts the rows of each status.
 *
 * @param issues - The rows.
 * @returns How many rows carry each status id.
 */
const countByStatus = (
  issues: readonly OrderedIssueRead[]
): Map<string, number> => {
  const counts = new Map<string, number>();
  for (const issue of issues) {
    counts.set(issue.status_id, (counts.get(issue.status_id) ?? 0) + 1);
  }
  return counts;
};

/**
 * Each status group's load for a list answered by the local store: every
 * group is loaded except a closed one the store has not read yet, which
 * reports no count and more to load until it lands.
 *
 * @param plan - The list's status groups.
 * @param local - The store's answer.
 * @param issues - The rows shown.
 * @returns The loads by status id.
 */
const localGroupLoads = (
  plan: StatusGroupPlan,
  local: LocalIssues,
  issues: readonly OrderedIssueRead[]
): Map<string, StatusGroupLoad> => {
  const counts = countByStatus(issues);
  const loads = new Map<string, StatusGroupLoad>();
  for (const statusId of [...plan.active, ...plan.deferred]) {
    const pending = local.closedPendingStatuses.has(statusId);
    const loadedCount = counts.get(statusId) ?? 0;
    loads.set(statusId, {
      requested: !pending || local.loadingStatuses.has(statusId),
      total: pending ? null : loadedCount,
      totalIsLowerBound: false,
      loadedCount,
      hasMore: pending,
      isFetching: local.loadingStatuses.has(statusId),
      error: null,
      fetchNext: () => {
        if (pending) local.loadClosed(statusId);
      },
    });
  }
  return loads;
};

/**
 * Reads the issues a query matches and writes changes to them optimistically.
 * `scope` names what the rows belong to, such as a team or a view, and is
 * part of the read's key.
 */
export const useIssueCollection = (
  workspaceId: string,
  scope: string,
  query: IssueListFilters,
  enabled = true,
  options: IssueCollectionOptions = {}
): IssueCollection => {
  const auth = useQueryAuth();
  const queryJson = JSON.stringify(query);
  const plan = options.statusGroups ?? null;
  const byStatusGroup = plan !== null;
  const queryKey = useMemo(
    () =>
      issueCollectionKey(
        workspaceId,
        scope,
        JSON.parse(queryJson) as IssueListFilters,
        byStatusGroup
      ),
    [workspaceId, scope, queryJson, byStatusGroup]
  );
  const planRef = useRef(plan);
  planRef.current = plan;
  const openedRef = useRef<Set<string>>(new Set());
  const serializedKey = JSON.stringify(queryKey);
  const prefetchedFirstPage = useSyncExternalStore(subscribeReads, () =>
    prefetchedFirstPages.get(serializedKey)
  );
  const counted = useSyncExternalStore(subscribeReads, () =>
    landedTotals.get(serializedKey)
  );
  const [hidden, setHidden] = useState<ReadonlySet<string>>(() => new Set());
  const heldRef = useRef<HeldRead | null>(null);
  const [firstPage, setFirstPage] = useState<HeldRead | null>(null);
  const intervalMs = useRealtimePollMs(POLL_MS);
  const local = useLocalIssues(workspaceId, query, enabled, byStatusGroup);
  const fromServer = enabled && workspaceId !== '' && local === null;
  useLiveQueryKey(queryKey, fromServer);

  const { data, isLoading, error } = usePolledQuery(
    async ({ signal }) => {
      const key = JSON.stringify(queryKey);
      const held =
        heldRef.current?.key === key
          ? heldRef.current.read
          : takePrefetchedRead(key);
      const onFirstPage =
        held === null
          ? (partial: CollectionRead): void => {
              if (!signal.aborted) setFirstPage({ key, read: partial });
            }
          : undefined;
      const parsed = JSON.parse(queryJson) as IssueListFilters;
      const groupPlan = planRef.current;
      const read =
        groupPlan === null
          ? await readCollection(workspaceId, parsed, held, signal, onFirstPage)
          : await readGroupedCollection(
              key,
              workspaceId,
              parsed,
              groupPlan,
              held,
              openedRef.current,
              signal,
              onFirstPage
            );
      heldRef.current = { key, read };
      return read;
    },
    {
      parse: CollectionReadSchema,
      intervalMs,
      enabled: fromServer,
      queryKey,
      auth,
    }
  );

  const [last, setLast] = useState<CollectionRead | null | undefined>(data);
  if (data !== undefined && data !== null && data !== last) setLast(data);
  const landed = data !== undefined && data !== null;
  if (landed && firstPage !== null) setFirstPage(null);
  const early =
    firstPage?.key === serializedKey ? firstPage.read : prefetchedFirstPage;
  const shown = data ?? early ?? (options.holdRows === true ? last : undefined);
  const loadingMore = local === null && !landed && early !== undefined;
  const read = local?.issues ?? shown?.issues;
  const {
    issues: overlaid,
    update,
    layOver,
  } = useOptimisticIssues(workspaceId, read, queryKey, local?.store ?? null);
  const issues = useMemo(
    () => overlaid.filter((issue) => !hidden.has(issue.id)),
    [overlaid, hidden]
  );

  const [activity, setActivity] = useState<GroupActivity>(() => ({
    fetching: new Set(),
    errors: new Map(),
  }));
  const fetchingRef = useRef<Set<string>>(new Set());
  const markActivity = useCallback(
    (statusId: string, fetching: boolean, failure: unknown): void => {
      if (fetching) fetchingRef.current.add(statusId);
      else fetchingRef.current.delete(statusId);
      setActivity((current) => {
        const nextFetching = new Set(current.fetching);
        if (fetching) nextFetching.add(statusId);
        else nextFetching.delete(statusId);
        const errors = new Map(current.errors);
        if (failure === null) errors.delete(statusId);
        else errors.set(statusId, failure);
        return { fetching: nextFetching, errors };
      });
    },
    []
  );

  const fetchGroup = useCallback(
    async (statusId: string): Promise<void> => {
      const groupPlan = planRef.current;
      if (groupPlan === null) return;
      openedRef.current.add(statusId);
      const key = JSON.stringify(queryKey);
      const held =
        heldRef.current?.key === key
          ? heldRef.current.read
          : (getPolledQueryData(queryKey, CollectionReadSchema) ?? null);
      if (held === null || fetchingRef.current.has(statusId)) return;
      const from: GroupCursor | null = held.groups?.[statusId] ?? null;
      if (from !== null && from.cursor === null) return;
      markActivity(statusId, true, null);
      try {
        const run = await readGroupRun(
          workspaceId,
          JSON.parse(queryJson) as IssueListFilters,
          {
            statusId,
            from,
            pages: 1,
            closed: groupPlan.deferred.includes(statusId),
          },
          PAGE_SIZE,
          new AbortController().signal
        );
        const current =
          heldRef.current?.key === key
            ? heldRef.current.read
            : getPolledQueryData(queryKey, CollectionReadSchema);
        if (current === undefined || current === null) {
          markActivity(statusId, false, null);
          return;
        }
        const next: CollectionRead = {
          ...current,
          ...withGroupRun(
            { issues: current.issues, groups: current.groups ?? {} },
            run
          ),
        };
        heldRef.current = { key, read: next };
        setPolledQueryData(queryKey, next);
        markActivity(statusId, false, null);
      } catch (cause) {
        markActivity(statusId, false, cause);
      }
    },
    [workspaceId, queryJson, queryKey, markActivity]
  );

  useEffect(() => {
    if (!landed || counted === undefined) return;
    const held = heldRef.current;
    const next = withLandedTotals(
      held?.key === serializedKey ? held.read : data,
      counted
    );
    if (next === null) return;
    heldRef.current = { key: serializedKey, read: next };
    setPolledQueryData(queryKey, next);
  }, [landed, data, counted, serializedKey, queryKey]);

  const awaitedRef = useRef<AwaitedGroups | null>(null);
  const awaitGroup = useCallback(
    (statusId: string): void => {
      const held = awaitedRef.current;
      const statusIds = held?.key === serializedKey ? held.statusIds : [];
      awaitedRef.current = {
        key: serializedKey,
        statusIds: new Set([...statusIds, statusId]),
      };
    },
    [serializedKey]
  );
  useEffect(() => {
    if (!landed) return;
    const awaited = awaitedRef.current;
    awaitedRef.current = null;
    if (awaited?.key !== serializedKey) return;
    for (const statusId of awaited.statusIds) void fetchGroup(statusId);
  }, [landed, serializedKey, fetchGroup]);

  const fetchMore = useCallback(async (): Promise<void> => {
    const key = JSON.stringify(queryKey);
    const held =
      heldRef.current?.key === key
        ? heldRef.current.read
        : (getPolledQueryData(queryKey, CollectionReadSchema) ?? null);
    const from = held?.more ?? null;
    if (from === null || from.cursor === null) return;
    if (fetchingRef.current.has(WHOLE_LIST)) return;
    markActivity(WHOLE_LIST, true, null);
    try {
      const query = JSON.parse(queryJson) as IssueListFilters;
      const run = await readPageRun(
        workspaceId,
        query,
        from,
        1,
        PAGE_SIZE,
        new AbortController().signal,
        undefined,
        new Set(held?.issues.map((issue) => issue.id))
      );
      const current =
        heldRef.current?.key === key
          ? heldRef.current.read
          : getPolledQueryData(queryKey, CollectionReadSchema);
      if (current?.more === null || current?.more === undefined) {
        markActivity(WHOLE_LIST, false, null);
        return;
      }
      const next: CollectionRead = {
        ...current,
        ...withListPage(
          { issues: current.issues, more: current.more },
          run,
          query
        ),
      };
      heldRef.current = { key, read: next };
      setPolledQueryData(queryKey, next);
      markActivity(WHOLE_LIST, false, null);
    } catch (cause) {
      markActivity(WHOLE_LIST, false, cause);
    }
  }, [workspaceId, queryJson, queryKey, markActivity]);

  const paging = shown?.more ?? null;
  const more = useMemo((): StatusGroupLoad | undefined => {
    if (local !== null || plan !== null || paging === null) return undefined;
    return {
      requested: true,
      total: paging.total,
      totalIsLowerBound: paging.totalIsLowerBound,
      unread: paging.unread ?? null,
      loadedCount: issues.length,
      hasMore: paging.cursor !== null,
      isFetching: activity.fetching.has(WHOLE_LIST),
      error: activity.errors.get(WHOLE_LIST) ?? null,
      fetchNext: () => {
        void fetchMore();
      },
    };
  }, [local, plan, paging, issues.length, activity, fetchMore]);

  const heldGroups = shown?.groups;
  const closedTotals = shown?.closedTotals;
  useEffect(() => {
    if (heldGroups === undefined) return;
    for (const statusId of openedRef.current) {
      if (!(statusId in heldGroups)) void fetchGroup(statusId);
    }
  }, [landed, heldGroups, fetchGroup]);

  const groups = useMemo(():
    ReadonlyMap<string, StatusGroupLoad> | undefined => {
    if (plan === null) return undefined;
    if (local !== null) return localGroupLoads(plan, local, issues);
    const counts = countByStatus(issues);
    const loads = new Map<string, StatusGroupLoad>();
    for (const statusId of [...plan.active, ...plan.deferred]) {
      const group = heldGroups?.[statusId];
      const counted = group ?? closedTotals?.[statusId];
      const requested =
        group !== undefined ||
        plan.active.includes(statusId) ||
        activity.fetching.has(statusId);
      loads.set(statusId, {
        requested,
        total: counted?.total ?? null,
        totalIsLowerBound: counted?.totalIsLowerBound ?? false,
        loadedCount: counts.get(statusId) ?? 0,
        hasMore: group === undefined || group.cursor !== null,
        isFetching: activity.fetching.has(statusId),
        error: activity.errors.get(statusId) ?? null,
        fetchNext: () => {
          if (loadingMore && group !== undefined) awaitGroup(statusId);
          else void fetchGroup(statusId);
        },
      });
    }
    return loads;
  }, [
    plan,
    local,
    issues,
    heldGroups,
    closedTotals,
    activity,
    loadingMore,
    awaitGroup,
    fetchGroup,
  ]);

  const remove = useCallback(
    async (ids: readonly string[]): Promise<void> => {
      const targets = [...new Set(ids)];
      if (targets.length === 0) return;
      setHidden((held) => new Set([...held, ...targets]));
      const results = await Promise.allSettled(
        targets.map((id) => deleteIssue(workspaceId, id))
      );
      const failed = targets.filter(
        (_id, index) => results[index]?.status === 'rejected'
      );
      const deleted = targets.length - failed.length;
      if (failed.length > 0) {
        setHidden((held) => {
          const next = new Set(held);
          for (const id of failed) next.delete(id);
          return next;
        });
        const first = results.find(
          (result): result is PromiseRejectedResult =>
            result.status === 'rejected'
        );
        showErrorToast(
          errorMessage(
            first?.reason,
            failed.length === 1
              ? 'Could not delete that issue.'
              : `Could not delete ${String(failed.length)} issues.`
          )
        );
      }
      if (deleted > 0) {
        const byId = new Map(issues.map((issue) => [issue.id, issue]));
        const gone = targets.filter((id) => !failed.includes(id));
        recordDelete(
          workspaceId,
          gone.map((id) => ({ id, key: byId.get(id)?.key ?? 'issue' })),
          {
            invalidate: [queryKey],
            onReverted: (written) => {
              setHidden((held) => {
                const next = new Set(held);
                for (const id of gone) next.delete(id);
                return next;
              });
              layOver(written);
            },
          }
        );
      }
      invalidateQueries(queryKey);
    },
    [workspaceId, queryKey, issues, layOver]
  );

  const archivedOnly = query.archived_only === true;
  const listsArchived = query.include_archived === true;
  const archive = useCallback(
    async (ids: readonly string[], restore = false): Promise<void> => {
      const targets = [...new Set(ids)];
      if (targets.length === 0) return;
      const hides = archivedOnly ? restore : !restore && !listsArchived;
      if (hides) setHidden((held) => new Set([...held, ...targets]));
      const parts = chunks(targets, BULK_MAX_ISSUES);
      const results = await Promise.allSettled(
        parts.map((part) =>
          bulkUpdateIssues(workspaceId, {
            issue_ids: part,
            patch: { archived: !restore },
          })
        )
      );
      const failed = parts.flatMap((part, index) =>
        results[index]?.status === 'rejected' ? part : []
      );
      const done = targets.length - failed.length;
      if (failed.length > 0) {
        if (hides) {
          setHidden((held) => {
            const next = new Set(held);
            for (const id of failed) next.delete(id);
            return next;
          });
        }
        const first = results.find(
          (result): result is PromiseRejectedResult =>
            result.status === 'rejected'
        );
        const verb = restore ? 'restore' : 'archive';
        showErrorToast(
          errorMessage(
            first?.reason,
            failed.length === 1
              ? `Could not ${verb} that issue.`
              : `Could not ${verb} ${String(failed.length)} issues.`
          )
        );
      }
      if (done > 0) {
        const byId = new Map(issues.map((issue) => [issue.id, issue]));
        const unhide = (): void => {
          if (!hides) return;
          setHidden((held) => {
            const next = new Set(held);
            for (const id of targets) next.delete(id);
            return next;
          });
        };
        recordArchive(
          workspaceId,
          targets
            .filter((id) => !failed.includes(id))
            .map((id) => ({ id, key: byId.get(id)?.key ?? 'issue' })),
          restore,
          {
            invalidate: [queryKey],
            onReverted: (written) => {
              unhide();
              layOver(written);
            },
          }
        );
      }
      invalidateQueries(queryKey);
    },
    [workspaceId, queryKey, listsArchived, archivedOnly, issues, layOver]
  );

  return {
    issues,
    isLoading: local === null && isLoading && shown === undefined,
    error: local === null ? error : null,
    more,
    loadingMore,
    queryKey,
    update,
    remove,
    archive,
    archivedOnly,
    groups,
  };
};

export default useIssueCollection;

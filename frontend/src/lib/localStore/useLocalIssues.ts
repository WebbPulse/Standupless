/**
 * An issue list's rows from the local store, kept current as the mirror
 * changes, for {@link useIssueCollection} to use in place of the server read.
 */

import {
  useCallback,
  useEffect,
  useMemo,
  useState,
  useSyncExternalStore,
} from 'react';
import type { IssueListFilters } from '../../api/issues';
import { useCurrentLocalStore } from './current';
import { readLocalIssues, type LocalIssueRead } from './localIssues';
import type { LocalStore } from './store';

/** What {@link useLocalIssues} answers when the store can serve the list. */
export interface LocalIssues extends LocalIssueRead {
  /** The open store the rows came from. */
  store: LocalStore;
  /** The closed statuses a view has asked for and that are still loading. */
  loadingStatuses: ReadonlySet<string>;
  /** Asks the store to read the closed work behind one pending status. */
  loadClosed: (statusId: string) => void;
}

/**
 * The team a status belongs to, by the store's reference data.
 *
 * @param store - The store.
 * @param statusId - The status.
 * @returns The team id, or null when no stored team has the status.
 */
const teamOfStatus = (store: LocalStore, statusId: string): string | null => {
  const statuses = store.mirror.reference?.team_statuses ?? {};
  for (const [teamId, held] of Object.entries(statuses)) {
    if (held.some((status) => status.id === statusId)) return teamId;
  }
  return null;
};

/** A store answer that React reads as an external store. */
interface ReadSource {
  subscribe: (listener: () => void) => () => void;
  snapshot: () => LocalIssueRead | null;
}

/** The source used while there is no store: it never changes and answers null. */
const NO_SOURCE: ReadSource = {
  subscribe: () => () => undefined,
  snapshot: () => null,
};

/**
 * A query's answer from the store, read again on every mirror change.
 *
 * @param store - The store, or null.
 * @param queryJson - The query as JSON.
 * @returns The answer, or null while there is no store or it cannot answer.
 */
const useStoreRead = (
  store: LocalStore | null,
  queryJson: string
): LocalIssueRead | null => {
  const source = useMemo((): ReadSource => {
    if (store === null) return NO_SOURCE;
    const query = JSON.parse(queryJson) as IssueListFilters;
    let answer = readLocalIssues(store.mirror, query);
    return {
      subscribe: (listener) => {
        answer = readLocalIssues(store.mirror, query);
        return store.mirror.subscribe(() => {
          answer = readLocalIssues(store.mirror, query);
          listener();
        });
      },
      snapshot: () => answer,
    };
  }, [store, queryJson]);
  return useSyncExternalStore(source.subscribe, source.snapshot);
};

/**
 * The rows a list's query matches, from the local store.
 *
 * A list read as one query cannot show a closed group as incomplete, so while
 * closed work it can match is unread it answers null, asks the store to read
 * that work, and leaves the list on the server read until it lands. A list
 * read by status group gets the rows at once, with the unread closed groups
 * named so it can show them as incomplete and load them when opened.
 *
 * @param workspaceId - The workspace.
 * @param query - The list's query.
 * @param enabled - False to answer null.
 * @param byStatusGroup - True when the list is read one status group at a time.
 * @returns The rows, or null when the store is closed or cannot answer the query.
 */
export const useLocalIssues = (
  workspaceId: string,
  query: IssueListFilters,
  enabled: boolean,
  byStatusGroup: boolean
): LocalIssues | null => {
  const store = useCurrentLocalStore(enabled ? workspaceId : '');
  const read = useStoreRead(store, JSON.stringify(query));
  const [loading, setLoading] = useState<ReadonlySet<string>>(() => new Set());

  const pendingTeams = read?.closedPendingTeams.join(',') ?? '';
  useEffect(() => {
    if (byStatusGroup || store === null || pendingTeams === '') return;
    for (const teamId of pendingTeams.split(',')) {
      void store.requestClosed(teamId);
    }
  }, [byStatusGroup, store, pendingTeams]);

  const loadClosed = useCallback(
    (statusId: string): void => {
      if (store === null) return;
      const teamId = teamOfStatus(store, statusId);
      if (teamId === null) return;
      setLoading((held) => new Set([...held, statusId]));
      void store.requestClosed(teamId).finally(() => {
        setLoading((held) => {
          const next = new Set(held);
          next.delete(statusId);
          return next;
        });
      });
    },
    [store]
  );

  if (store === null || read === null) return null;
  if (!byStatusGroup && read.closedPendingTeams.length > 0) return null;
  return { ...read, store, loadingStatuses: loading, loadClosed };
};

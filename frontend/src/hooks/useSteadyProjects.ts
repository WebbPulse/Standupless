/**
 * Keeps a paged project list whole while its pages are read again. The pages
 * after the first are dropped whenever the first one is re-read, by a poll or
 * after a write, so a list drawn straight from them would shrink to one page
 * and grow back. Once every page has been seen, the rows from that read stand
 * in for the ones still to come, and the rest are read at once rather than at
 * the list end, so what stands in lasts only as long as those reads.
 */

import { useEffect, useMemo, useRef } from 'react';
import { serializeQueryKey, type QueryKey } from '@webbpulse/api-client/react';
import type { ProjectRead } from '../types/Api';

/** What {@link useSteadyProjects} reads of the paged list. */
export interface PagedProjects {
  /** Every row loaded so far. */
  projects: ProjectRead[];
  /** The key the list reads under; a new key starts over. */
  queryKey: QueryKey;
  /** Whether another page exists to load. */
  hasMore: boolean;
  /** Why the last later page failed, or null. */
  pageError: unknown;
  /** True while a later page is in flight. */
  isPaging: boolean;
  /** Reads the next page. */
  loadMore: () => void;
}

/** What {@link useSteadyProjects} hands back. */
export interface SteadyProjects {
  /** The rows to draw. */
  projects: ProjectRead[];
  /** True while later pages are still to come and nothing stands in for them. */
  isArriving: boolean;
}

/** The rows of the last complete read, and the key they were read under. */
interface CompleteRead {
  key: string;
  projects: ProjectRead[];
}

/**
 * The fresh rows laid over the last complete read: each held row in its newest
 * form, then the rows the held read did not have.
 *
 * @param held - The rows of the last complete read.
 * @param fresh - The rows read again so far.
 * @returns Every row either read holds, once each.
 */
const overlay = (held: ProjectRead[], fresh: ProjectRead[]): ProjectRead[] => {
  const newest = new Map(fresh.map((row) => [row.project_id, row]));
  const known = new Set(held.map((row) => row.project_id));
  return [
    ...held.map((row) => newest.get(row.project_id) ?? row),
    ...fresh.filter((row) => !known.has(row.project_id)),
  ];
};

/**
 * Draws a paged list from its last complete read while later pages are read
 * again, reading the rest without waiting for a scroll. A deleted project
 * leaves once the last page has been read. When a page fails the reading
 * stops, and the rows that did load are handed back as they are.
 *
 * @param paged - The paged list.
 * @returns The rows to draw, and whether unseen pages are still arriving.
 */
export const useSteadyProjects = ({
  projects,
  queryKey,
  hasMore,
  pageError,
  isPaging,
  loadMore,
}: PagedProjects): SteadyProjects => {
  const key = serializeQueryKey(queryKey);
  const complete = useRef<CompleteRead | null>(null);
  if (!hasMore && projects.length > 0) complete.current = { key, projects };
  const waiting = hasMore && (pageError === null || pageError === undefined);
  const held =
    waiting && complete.current?.key === key ? complete.current.projects : null;
  const standsIn = held !== null;
  useEffect(() => {
    if (standsIn && !isPaging) loadMore();
  }, [standsIn, isPaging, loadMore]);
  const drawn = useMemo(
    () => (held === null ? projects : overlay(held, projects)),
    [held, projects]
  );
  return { projects: drawn, isArriving: waiting && !standsIn };
};

export default useSteadyProjects;

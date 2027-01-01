/**
 * The projects the caller can see, or the projects of one team. The roadmap
 * and the pickers group and filter the whole set at once, so
 * {@link useWorkspaceProjects} reads it to the end of the cursor in the
 * largest pages the server serves. The projects page draws its first page
 * after one request and loads the rest as the person scrolls, through
 * {@link usePagedWorkspaceProjects}.
 */

import { useCallback, useEffect, useMemo } from 'react';
import { useQueryAuth } from '@webbpulse/auth/react';
import {
  getPolledQueryData,
  invalidateQueries,
  serializeQueryKey,
  subscribeToRefetch,
  usePolledQuery,
  type QueryKey,
} from '@webbpulse/api-client/react';
import { listProjects } from '../api/planning';
import { projectsKey } from '../lib/queryKeys';
import { useLiveQueryKey } from '../lib/realtime';
import type {
  ProjectListQuery,
  ProjectRead,
  ProjectSortField,
} from '../types/Api';
import { ProjectReadArraySchema } from '../api/derivedSchemas';
import { ProjectReadSchema } from '../api/schemas.generated';
import {
  cursorPageParser,
  useCursorPages,
  type CursorPage,
} from './useCursorPages';

/** How often the projects re-read. */
const POLL_MS = 60000;

/** The largest page the projects list serves, so a workspace reads in one request. */
export const PROJECTS_PAGE_LIMIT = 100;

/** The customer filter and sort the server applies, which only the projects page asks for. */
export type ProjectNarrowing = Pick<
  ProjectListQuery,
  'customer_id' | 'customer_id_not' | 'sort' | 'include_archived'
>;

/** What {@link useWorkspaceProjects} hands back. */
export interface WorkspaceProjects {
  projects: ProjectRead[];
  error: unknown;
  isLoading: boolean;
  /** The key the read runs under, for a write to invalidate. */
  queryKey: QueryKey;
  /** Reads the projects again now, for a retry after a failed read. */
  refetch: () => void;
}

/**
 * Reads pages from `start` to the end of the cursor, stopping on a repeated
 * cursor rather than looping on it.
 *
 * @param workspaceId - The workspace to read.
 * @param teamId - One team to narrow to, or empty for the whole workspace.
 * @param start - The cursor to start from, or null for the first page.
 * @param signal - Aborts the reads.
 * @param includeSubTeams - Also reads the team's visible sub-teams' projects.
 * @param narrowing - The customer filter and sort the server applies.
 * @returns Every project from `start` on.
 */
const drainProjects = async (
  workspaceId: string,
  teamId: string,
  start: string | null,
  signal: AbortSignal | undefined,
  includeSubTeams: boolean,
  narrowing: ProjectNarrowing
): Promise<ProjectRead[]> => {
  const projects: ProjectRead[] = [];
  let cursor: string | null = start;
  // eslint-disable-next-line webbpulse-perf/no-full-drain -- completeness-critical: the shared workspace project read feeds every project picker (PLAT-756)
  do {
    const page = await listProjects(
      workspaceId,
      {
        ...narrowing,
        limit: PROJECTS_PAGE_LIMIT,
        ...(teamId === '' ? {} : { team_id: teamId }),
        ...(teamId !== '' && includeSubTeams
          ? { include_sub_teams: true }
          : {}),
        ...(cursor === null ? {} : { cursor }),
      },
      signal
    );
    projects.push(...page.projects);
    if (page.next_cursor !== null && page.next_cursor === cursor) break;
    cursor = page.next_cursor;
  } while (cursor !== null);
  return projects;
};

/**
 * Reads every project in pages of the largest size the server serves, so a
 * workspace of up to a hundred projects is one request, following the cursor
 * only when more remain. Narrowed to one team when `teamId` is not empty, and
 * to that team with its visible sub-teams when `includeSubTeams` is set. Stops
 * on a repeated cursor rather than looping on it.
 * The workspace wide read is the one every surface shares, so callers that
 * need several teams' projects filter it rather than reading per team.
 */
export const listAllProjects = async (
  workspaceId: string,
  teamId: string,
  signal?: AbortSignal,
  includeSubTeams = false,
  narrowing: ProjectNarrowing = {}
): Promise<ProjectRead[]> =>
  drainProjects(workspaceId, teamId, null, signal, includeSubTeams, narrowing);

/**
 * Reads the projects that follow `cursor` to the end, for a caller that has
 * already drawn the first page and fills in the rest behind it.
 *
 * @param workspaceId - The workspace to read.
 * @param teamId - One team to narrow to, or empty for the whole workspace.
 * @param cursor - The cursor the first page handed back.
 * @param signal - Aborts the reads.
 * @returns Every project after the first page.
 */
export const listProjectsAfter = async (
  workspaceId: string,
  teamId: string,
  cursor: string,
  signal?: AbortSignal
): Promise<ProjectRead[]> =>
  drainProjects(workspaceId, teamId, cursor, signal, false, {});

/** The key a projects read runs under, and the narrowing it carries. */
interface ProjectsReadKey {
  queryKey: QueryKey;
  rollUp: boolean;
  narrowingKey: string;
}

/**
 * The key for a projects read: the team, whether its sub-teams roll up, and
 * the narrowing serialised so an inline object does not restart the read.
 *
 * @param workspaceId - The workspace read.
 * @param teamId - One team to narrow to, or empty for the whole workspace.
 * @param includeSubTeams - Whether the team's sub-teams roll up.
 * @param narrowing - The customer filter and sort the server applies.
 * @returns The key and the parts the read rebuilds its query from.
 */
const projectsReadKey = (
  workspaceId: string,
  teamId: string,
  includeSubTeams: boolean,
  narrowing: ProjectNarrowing
): ProjectsReadKey => {
  const rollUp = teamId !== '' && includeSubTeams;
  const narrowingKey = JSON.stringify([
    narrowing.customer_id ?? [],
    narrowing.customer_id_not ?? [],
    narrowing.sort ?? '',
    narrowing.include_archived === true,
  ]);
  const queryKey = projectsKey(
    workspaceId,
    rollUp ? `${teamId}:sub-teams` : teamId,
    narrowingKey === '[[],[],"",false]' ? '' : narrowingKey
  );
  return { queryKey, rollUp, narrowingKey };
};

/**
 * Rebuilds the narrowing from its serialised key.
 *
 * @param narrowingKey - The key {@link projectsReadKey} serialised.
 * @returns The narrowing, leaving out every part that is not set.
 */
const narrowingFromKey = (narrowingKey: string): ProjectNarrowing => {
  const [customerIds, customerIdsNot, sort, includeArchived] = JSON.parse(
    narrowingKey
  ) as [string[], string[], string, boolean];
  return {
    ...(customerIds.length === 0 ? {} : { customer_id: customerIds }),
    ...(customerIdsNot.length === 0 ? {} : { customer_id_not: customerIdsNot }),
    ...(sort === '' ? {} : { sort: sort as ProjectSortField }),
    ...(includeArchived ? { include_archived: true } : {}),
  };
};

/**
 * Reads the projects, narrowed to one team when `teamId` is not empty, with
 * its visible sub-teams' projects too when `includeSubTeams` is set, and by
 * customer or in customer order when `narrowing` asks.
 */
export const useWorkspaceProjects = (
  workspaceId: string,
  teamId: string,
  enabled = true,
  includeSubTeams = false,
  narrowing: ProjectNarrowing = {}
): WorkspaceProjects => {
  const auth = useQueryAuth();
  const { queryKey, rollUp, narrowingKey } = projectsReadKey(
    workspaceId,
    teamId,
    includeSubTeams,
    narrowing
  );

  const read = useCallback(
    ({ signal }: { signal?: AbortSignal }) =>
      listAllProjects(
        workspaceId,
        teamId,
        signal,
        rollUp,
        narrowingFromKey(narrowingKey)
      ),
    [workspaceId, teamId, rollUp, narrowingKey]
  );

  useLiveQueryKey(queryKey, enabled && workspaceId !== '');
  const { data, error, isLoading, refetch } = usePolledQuery(read, {
    parse: ProjectReadArraySchema,
    intervalMs: POLL_MS,
    enabled: enabled && workspaceId !== '',
    queryKey,
    auth,
  });

  const retry = useCallback(() => {
    void refetch();
  }, [refetch]);

  return { projects: data ?? [], error, isLoading, queryKey, refetch: retry };
};

/**
 * The key the first page of a projects list is held under.
 *
 * @param listKey - The whole list's key, serialised.
 * @returns The first page's key.
 */
const projectPagesKey = (listKey: string): QueryKey => [
  'projects-pages',
  listKey,
];

/**
 * A project as a workspace wide list already read holds it, without a request,
 * so a page opened from a list paints at once.
 *
 * @param workspaceId - The project's workspace.
 * @param projectId - The project wanted.
 * @returns The held row, or undefined when no list holds it.
 */
export const heldProject = (
  workspaceId: string,
  projectId: string
): ProjectRead | undefined => {
  const listKey = projectsKey(workspaceId, '', '');
  const isWanted = (project: ProjectRead): boolean =>
    project.project_id === projectId;
  return (
    getPolledQueryData(listKey, ProjectReadArraySchema)?.find(isWanted) ??
    getPolledQueryData(
      projectPagesKey(serializeQueryKey(listKey)),
      cursorPageParser(ProjectReadSchema)
    )?.rows.find(isWanted)
  );
};

/** What {@link usePagedWorkspaceProjects} hands back. */
export interface PagedWorkspaceProjects extends WorkspaceProjects {
  /** True while a later page is being fetched. */
  isPaging: boolean;
  /** Whether another page exists to load. */
  hasMore: boolean;
  /** Fetches the next page and appends it. */
  loadMore: () => void;
  /** Why the last later page failed, or null. */
  pageError: unknown;
}

/**
 * Joins a later page to the projects already held, each project once, so a
 * cursor that repeats a row does not draw it twice.
 *
 * @param held - The projects loaded so far.
 * @param incoming - The page that just arrived.
 * @returns The held projects followed by the new ones.
 */
const mergeProjects = (
  held: ProjectRead[],
  incoming: ProjectRead[]
): ProjectRead[] => {
  const seen = new Set(held.map((project) => project.project_id));
  return [
    ...held,
    ...incoming.filter((project) => !seen.has(project.project_id)),
  ];
};

/**
 * Reads the projects a page at a time: the first page on the poll, the rest
 * on request, with the same team and narrowing as {@link useWorkspaceProjects}.
 * A filter or sort change restarts from the first page.
 *
 * The pages run under their own key, since the cache holds a page rather than
 * the whole list there, and are re-read whenever the whole list's key is
 * invalidated, so every write that refreshes the projects refreshes these too.
 * The key handed back is the whole list's, for writes to invalidate.
 */
export const usePagedWorkspaceProjects = (
  workspaceId: string,
  teamId: string,
  enabled = true,
  includeSubTeams = false,
  narrowing: ProjectNarrowing = {}
): PagedWorkspaceProjects => {
  const { queryKey, rollUp, narrowingKey } = projectsReadKey(
    workspaceId,
    teamId,
    includeSubTeams,
    narrowing
  );
  const listKey = serializeQueryKey(queryKey);
  const pagesKey = useMemo(() => projectPagesKey(listKey), [listKey]);
  const live = enabled && workspaceId !== '';

  const read = useCallback(
    async (
      cursor: string | undefined,
      signal?: AbortSignal
    ): Promise<CursorPage<ProjectRead>> => {
      const page = await listProjects(
        workspaceId,
        {
          ...narrowingFromKey(narrowingKey),
          limit: PROJECTS_PAGE_LIMIT,
          ...(teamId === '' ? {} : { team_id: teamId }),
          ...(rollUp ? { include_sub_teams: true } : {}),
          ...(cursor === undefined ? {} : { cursor }),
        },
        signal
      );
      return { rows: page.projects, nextCursor: page.next_cursor };
    },
    [workspaceId, teamId, rollUp, narrowingKey]
  );

  useLiveQueryKey(queryKey, live);
  useEffect(
    () =>
      subscribeToRefetch(listKey, () => {
        invalidateQueries(pagesKey);
      }),
    [listKey, pagesKey]
  );

  const { rows, error, isLoading, isPaging, hasMore, loadMore, pageError } =
    useCursorPages(read, mergeProjects, {
      row: ProjectReadSchema,
      queryKey: pagesKey,
      enabled: live,
      intervalMs: POLL_MS,
    });

  const refetch = useCallback(() => {
    invalidateQueries(pagesKey);
  }, [pagesKey]);

  return {
    projects: rows,
    error,
    isLoading,
    queryKey,
    refetch,
    isPaging,
    hasMore,
    loadMore,
    pageError,
  };
};

export default useWorkspaceProjects;

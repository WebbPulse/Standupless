/**
 * The projects an issue view needs beyond the first page its context holds:
 * the ones its rows or filters name, read by id in one bounded request, and
 * the ones a picker's search finds by name through the server. Nothing here
 * reads every project in the workspace.
 */

import { usePolledQuery } from '@webbpulse/api-client/react';
import { useContext, useEffect, useMemo, useState } from 'react';
import { listProjects } from '../api/planning';
import { ProjectListReadSchema } from '../api/schemas.generated';
import { LOOKUP_POLL_MS, READ_ON_MOUNT } from '../lib/polling';
import { WorkspaceContext } from '../contexts/WorkspaceContextDefinition';
import type { IssueContext } from '../lib/issueView';
import type { ProjectRead } from '../types/Api';

/** The most projects one by-id read names, the route's own bound. */
export const PROJECTS_BY_ID_LIMIT = 100;

/** How many projects a picker's search answers. */
export const PROJECT_SEARCH_LIMIT = 20;

/** How long a typed search waits for the next key before it reads. */
export const PROJECT_SEARCH_DELAY_MS = 200;

/** No projects, held once so its identity is stable. */
const NO_PROJECTS: ProjectRead[] = [];

/** No named projects, held once so its identity is stable. */
const NO_IDS: readonly string[] = [];

/** How long a project read by id stays fresh. */
const PROJECT_READ_TTL_MS = 60000;

/** Each project read by id, shared by every reader within the freshness window. */
const projectReads = new Map<
  string,
  { at: number; read: Promise<ProjectRead | null> }
>();

/** The last answer for each project read by id, shown while a read is in flight. */
const projectsRead = new Map<string, ProjectRead>();

/** Forgets every project read by id, for tests that start clean. */
export const clearProjectReads = (): void => {
  projectReads.clear();
  projectsRead.clear();
};

/**
 * The projects an earlier read by id already answered, without a request.
 *
 * @param workspaceId - The workspace the projects belong to.
 * @param ids - The projects wanted.
 * @returns The ones read before, in the order named.
 */
const projectsReadBefore = (
  workspaceId: string,
  ids: readonly string[]
): ProjectRead[] =>
  ids.flatMap((id) => {
    const row = projectsRead.get(readKey(workspaceId, id));
    return row === undefined ? [] : [row];
  });

/**
 * The cache key of one project.
 *
 * @param workspaceId - The project's workspace.
 * @param projectId - The project.
 * @returns The key its read is held under.
 */
const readKey = (workspaceId: string, projectId: string): string =>
  `${workspaceId}/${projectId}`;

/**
 * Splits ids into runs the route accepts in one read.
 *
 * @param ids - The ids to split.
 * @returns Runs of at most {@link PROJECTS_BY_ID_LIMIT} ids.
 */
const batches = (ids: readonly string[]): string[][] => {
  const runs: string[][] = [];
  for (let at = 0; at < ids.length; at += PROJECTS_BY_ID_LIMIT) {
    runs.push(ids.slice(at, at + PROJECTS_BY_ID_LIMIT));
  }
  return runs;
};

/**
 * Reads projects by id, reusing any read still fresh, so ids already asked
 * for cost no request and the rest cost one per hundred. A failed read is
 * forgotten, so the next caller asks again.
 *
 * @param workspaceId - The workspace the projects belong to.
 * @param ids - The projects to read.
 * @returns The projects found, in the order named, an unknown or hidden id left out.
 */
export const readProjectsById = async (
  workspaceId: string,
  ids: readonly string[]
): Promise<ProjectRead[]> => {
  const now = Date.now();
  const reads = new Map<string, Promise<ProjectRead | null>>();
  const stale: string[] = [];
  for (const id of new Set(ids)) {
    const held = projectReads.get(readKey(workspaceId, id));
    if (held !== undefined && now - held.at < PROJECT_READ_TTL_MS) {
      reads.set(id, held.read);
    } else {
      stale.push(id);
    }
  }
  for (const run of batches(stale)) {
    const page = listProjects(workspaceId, { ids: run }).then(
      (answer) => answer.projects,
      () => null
    );
    for (const id of run) {
      const key = readKey(workspaceId, id);
      const read = page.then((rows) => {
        if (rows === null) {
          projectReads.delete(key);
          return null;
        }
        const row = rows.find((project) => project.project_id === id) ?? null;
        if (row !== null) projectsRead.set(key, row);
        return row;
      });
      projectReads.set(key, { at: now, read });
      reads.set(id, read);
    }
  }
  const rows = await Promise.all(reads.values());
  return rows.filter((row): row is ProjectRead => row !== null);
};

/**
 * Joins projects to more of them, each once.
 *
 * @param projects - The projects already held, kept first.
 * @param more - Projects to add where not already held.
 * @returns The projects, unchanged when `more` adds none.
 */
export const withProjects = (
  projects: ProjectRead[],
  more: readonly ProjectRead[]
): ProjectRead[] => {
  const held = new Set(projects.map((project) => project.project_id));
  const added = more.filter((project) => !held.has(project.project_id));
  return added.length === 0 ? projects : [...projects, ...added];
};

/**
 * The named projects that `known` does not already hold, read by id in one
 * bounded request per hundred. While a new set of names is read, the ones an
 * earlier read answered stay on screen.
 *
 * @param workspaceId - The workspace to read; an empty id reads nothing.
 * @param ids - The projects wanted, such as the ones a page of rows carries.
 * @param known - The projects already held, which are never read again.
 * @returns The wanted projects found beyond `known`.
 */
export const useProjectsById = (
  workspaceId: string,
  ids: readonly (string | null | undefined)[],
  known: readonly ProjectRead[]
): ProjectRead[] => {
  const missing = useMemo(() => {
    const held = new Set(known.map((project) => project.project_id));
    const wanted = new Set<string>();
    for (const id of ids) {
      if (id !== null && id !== undefined && id !== '' && !held.has(id)) {
        wanted.add(id);
      }
    }
    return [...wanted].sort().join('\n');
  }, [ids, known]);
  const enabled = workspaceId !== '' && missing !== '';
  const readKeyOf = useMemo(
    () => ['projects-by-id', workspaceId, missing] as const,
    [workspaceId, missing]
  );
  const named = useMemo(
    () => (missing === '' ? [] : missing.split('\n')),
    [missing]
  );
  const found = usePolledQuery(() => readProjectsById(workspaceId, named), {
    intervalMs: LOOKUP_POLL_MS,
    refetchOnFocus: false,
    refetchOnVisible: false,
    refetchOnReconnect: false,
    enabled,
    queryKey: readKeyOf,
    placeholderData: projectsReadBefore(workspaceId, named),
  });
  return enabled ? (found.data ?? NO_PROJECTS) : NO_PROJECTS;
};

/** What {@link useProjectMatches} hands back. */
export interface ProjectMatches {
  /** The matches of the latest search, empty while the text is blank. */
  projects: ProjectRead[];
  /** Whether the search for the text now typed is still to land. */
  isSearching: boolean;
}

/**
 * The projects whose name contains the typed text, read through the server
 * once typing pauses, so a picker finds any project without holding them all.
 *
 * @param workspaceId - The workspace to search; an empty id searches nothing.
 * @param query - The typed text; blank searches nothing.
 * @param enabled - Whether the picker is a project picker at all.
 * @returns The matches and whether a search is pending.
 */
export const useProjectMatches = (
  workspaceId: string,
  query: string,
  enabled = true
): ProjectMatches => {
  const needle = enabled && workspaceId !== '' ? query.trim() : '';
  const [settled, setSettled] = useState('');
  useEffect(() => {
    const timer = setTimeout(() => {
      setSettled(needle);
    }, PROJECT_SEARCH_DELAY_MS);
    return () => {
      clearTimeout(timer);
    };
  }, [needle]);
  const searchKey = useMemo(
    () => ['project-search', workspaceId, settled] as const,
    [workspaceId, settled]
  );
  const search = usePolledQuery(
    ({ signal }) =>
      listProjects(
        workspaceId,
        { q: settled, limit: PROJECT_SEARCH_LIMIT },
        signal
      ),
    {
      ...READ_ON_MOUNT,
      parse: ProjectListReadSchema,
      enabled: needle !== '' && settled !== '',
      queryKey: searchKey,
    }
  );
  return {
    projects:
      needle === '' || settled === ''
        ? NO_PROJECTS
        : (search.data?.projects ?? NO_PROJECTS),
    isSearching: needle !== '' && (settled !== needle || search.isLoading),
  };
};

/**
 * The matches of {@link useProjectMatches} alone, for a picker that does not
 * say when a search is pending.
 *
 * @param workspaceId - The workspace to search; an empty id searches nothing.
 * @param query - The typed text; blank searches nothing.
 * @param enabled - Whether the picker is a project picker at all.
 * @returns The matches of the latest search, empty while the text is blank.
 */
export const useProjectSearch = (
  workspaceId: string,
  query: string,
  enabled = true
): ProjectRead[] => useProjectMatches(workspaceId, query, enabled).projects;

/**
 * The workspace the view is in, or an empty id outside one.
 *
 * @returns The current workspace's id.
 */
const useWorkspaceId = (): string =>
  useContext(WorkspaceContext)?.workspace?.id ?? '';

/**
 * An issue context whose projects also hold the ones a picker or a filter
 * needs: the matches of `query` and the projects `ids` names, both read only
 * when `wanted`. The context comes back as it is otherwise.
 *
 * @param context - The context the view already holds.
 * @param wanted - Whether this surface lists or names projects at all.
 * @param query - The text typed into the picker, blank for none.
 * @param ids - Projects the surface names, such as a filter's chosen values.
 * @returns The context with those projects added.
 */
export const useProjectChoices = <T extends IssueContext>(
  context: T,
  wanted: boolean,
  query = '',
  ids: readonly (string | null | undefined)[] = NO_IDS
): T => {
  const workspaceId = useWorkspaceId();
  const found = useProjectSearch(workspaceId, query, wanted);
  const named = useProjectsById(
    wanted ? workspaceId : '',
    ids,
    context.projects
  );
  return useMemo(() => {
    const projects = withProjects(withProjects(context.projects, named), found);
    return projects === context.projects ? context : { ...context, projects };
  }, [context, named, found]);
};

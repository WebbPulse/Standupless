/**
 * The lists an issue view resolves ids against, for one team or several. A
 * saved view can span every team the caller sees, and its groups, filters
 * and pickers need each team's statuses, labels, people and cycles, so they
 * come from the one workspace team config read rather than one hook per team,
 * which a changing team count could not call.
 *
 * Every status and label carries the team it came from, so a status column
 * that merges "In Progress" across teams still moves each card to its own
 * team's status.
 *
 * Projects are read once for the whole workspace and split by team, rather
 * than once per team. The first page resolves the context after one request,
 * and the pages after it fill in behind it, so nothing on the page waits on
 * every project in the workspace.
 */

import { useCallback, useMemo } from 'react';
import { useQueryAuth } from '@webbpulse/auth/react';
import { invalidateQueries, usePolledQuery } from '@webbpulse/api-client/react';
import { z } from 'zod';
import {
  ProjectListReadSchema,
  ProjectReadSchema,
} from '../api/schemas.generated';
import { listProjects } from '../api/planning';
import { useSharedValue } from './useSharedValue';
import { useTeamConfig } from './useTeamConfig';
import { createLabel as createTeamLabel } from '../api/teams';
import { errorMessage } from '../lib/errors';
import type { Assignable } from '../lib/issuePeople';
import type { IssueContext, ScopedLabel, ScopedStatus } from '../lib/issueView';
import type { ReadState } from '../lib/readState';
import { labelColorFor } from '../lib/propertyOptions';
import { withGroupNames } from '../lib/labelGroups';
import { labelsKey, teamConfigKey } from '../lib/queryKeys';
import { PROJECTS_PAGE_LIMIT, listProjectsAfter } from './useWorkspaceProjects';
import { showErrorToast } from '../lib/toast';
import type {
  CycleRead,
  LabelRead,
  ProjectListRead,
  ProjectRead,
  TeamConfigRead,
} from '../types/Api';

/** How often the lists are re-read. */
const POLL_MS = 60000;

/** Everything read for one team. */
interface TeamLists {
  teamId: string;
  statuses: ScopedStatus[];
  labels: ScopedLabel[];
  people: Assignable[];
  projects: ProjectRead[];
  cycles: CycleRead[];
}

/** Checks the polled projects after the first page. */
const ProjectReadArraySchema = z.array(ProjectReadSchema);

/** An empty first page, standing in for one whose read failed. */
const NO_PROJECTS: ProjectListRead = { projects: [], next_cursor: null };

/** What {@link useIssueContext} hands back. */
export interface IssueContextState {
  context: IssueContext;
  /** The lists of one team, for the pickers on that team's issues. */
  forTeam: (teamId: string) => IssueContext;
  /** True until every team's statuses and labels are known, cached or read. */
  isLoading: boolean;
  /**
   * The state of the team config read behind statuses, labels, people and
   * cycles, so a failed read shows as an error rather than as teams with none.
   */
  read: ReadState;
  /** Creates a label in a team and refreshes the lists. */
  createLabel: (teamId: string, name: string) => Promise<LabelRead | null>;
}

/** A settled read, or an empty list when that one read failed. */
const orEmpty = async <T>(read: Promise<T[]>): Promise<T[]> => {
  try {
    return await read;
  } catch {
    return [];
  }
};

/**
 * The first page of the workspace's projects, or an empty one when the read
 * failed, so a failed read leaves the pickers empty rather than the page
 * broken.
 *
 * @param workspaceId - The workspace to read.
 * @param signal - Aborts the read.
 * @returns The first page and the cursor after it.
 */
const firstProjectsPage = async (
  workspaceId: string,
  signal?: AbortSignal
): Promise<ProjectListRead> => {
  try {
    return await listProjects(
      workspaceId,
      { limit: PROJECTS_PAGE_LIMIT },
      signal
    );
  } catch {
    return NO_PROJECTS;
  }
};

/**
 * Joins the first page of projects to the ones read after it, each once.
 *
 * @param first - The first page's projects.
 * @param rest - The projects read after it.
 * @returns Every project, the first page first.
 */
const joinProjects = (
  first: readonly ProjectRead[],
  rest: readonly ProjectRead[]
): ProjectRead[] => {
  const seen = new Set(first.map((project) => project.project_id));
  return [...first, ...rest.filter((project) => !seen.has(project.project_id))];
};

/**
 * One team's lists from its config, each status and label tagged with the
 * team, and its projects picked out of the workspace's.
 */
const teamLists = (
  team: TeamConfigRead,
  workspaceProjects: readonly ProjectRead[]
): TeamLists => ({
  teamId: team.team_id,
  statuses: team.statuses.map((status) => ({
    ...status,
    team_id: team.team_id,
  })),
  labels: withGroupNames(team.labels).map((label) => ({
    ...label,
    team_id: team.team_id,
  })),
  people: team.members,
  projects: workspaceProjects.filter(
    (project) =>
      project.team_id === team.team_id ||
      project.team_ids.includes(team.team_id)
  ),
  cycles: team.cycles,
});

/** Joins several teams' lists, each person, project and cycle once. */
const merge = (
  teams: TeamLists[],
  currentUserId: string | undefined
): IssueContext => {
  const once = <T>(items: T[], id: (item: T) => string): T[] => {
    const seen = new Set<string>();
    return items.filter((item) => {
      const key = id(item);
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    });
  };
  return {
    statuses: teams.flatMap((team) => team.statuses),
    labels: teams.flatMap((team) => team.labels),
    people: once(
      teams.flatMap((team) => team.people),
      (person) => person.user_id
    ),
    projects: once(
      teams.flatMap((team) => team.projects),
      (project) => project.project_id
    ),
    cycles: once(
      teams.flatMap((team) => team.cycles),
      (cycle) => cycle.cycle_id
    ),
    ...(currentUserId === undefined ? {} : { currentUserId }),
  };
};

/**
 * Reads the lists for the given teams. Statuses, labels, people and cycles
 * come from the shared team config read and projects from the workspace's,
 * so the rows' appearance never waits on the projects. Both are kept in the
 * device copy of the workspace's reads, so a reload paints the last known
 * lists and the polls refresh them in place.
 */
export const useIssueContext = (
  workspaceId: string,
  teamIds: readonly string[],
  currentUserId?: string
): IssueContextState => {
  const auth = useQueryAuth();
  const ids = useMemo(() => [...new Set(teamIds)].sort(), [teamIds]);
  const idsJson = ids.join(',');
  const enabled = workspaceId !== '' && idsJson !== '';
  const firstKey = useMemo(
    () => ['issue-context', workspaceId, 'projects'] as const,
    [workspaceId]
  );

  const config = useTeamConfig(workspaceId, ids, { intervalMs: POLL_MS });

  const firstPage = usePolledQuery(
    ({ signal }) => firstProjectsPage(workspaceId, signal),
    {
      parse: ProjectListReadSchema,
      intervalMs: POLL_MS,
      enabled,
      queryKey: firstKey,
      auth,
    }
  );

  const restCursor = firstPage.data?.next_cursor ?? null;
  const restKey = useMemo(
    () =>
      [
        'issue-context',
        workspaceId,
        'projects-after',
        restCursor ?? '',
      ] as const,
    [workspaceId, restCursor]
  );
  const rest = usePolledQuery(
    ({ signal }) =>
      restCursor === null
        ? Promise.resolve([])
        : orEmpty(listProjectsAfter(workspaceId, '', restCursor, signal)),
    {
      parse: ProjectReadArraySchema,
      intervalMs: POLL_MS,
      enabled: enabled && restCursor !== null,
      queryKey: restKey,
      auth,
    }
  );

  const joined = useMemo(
    () =>
      firstPage.data === null
        ? null
        : joinProjects(
            firstPage.data.projects,
            restCursor === null ? [] : (rest.data ?? [])
          ),
    [firstPage.data, rest.data, restCursor]
  );
  const projectData = useSharedValue(joined);
  const data = useMemo(
    () =>
      config.teams.length === 0 && config.isLoading
        ? null
        : config.teams.map((team) => teamLists(team, projectData ?? [])),
    [config.teams, config.isLoading, projectData]
  );

  const context = useMemo(
    () => merge(data ?? [], currentUserId),
    [data, currentUserId]
  );

  const perTeam = useMemo(
    () =>
      new Map(
        (data ?? []).map((team) => [team.teamId, merge([team], currentUserId)])
      ),
    [data, currentUserId]
  );

  const forTeam = useCallback(
    (teamId: string): IssueContext =>
      perTeam.get(teamId) ?? merge([], currentUserId),
    [perTeam, currentUserId]
  );

  const createLabel = useCallback(
    (teamId: string, name: string): Promise<LabelRead | null> =>
      createTeamLabel(workspaceId, teamId, {
        name,
        color: labelColorFor(name),
      }).then(
        (label) => {
          invalidateQueries([teamConfigKey(workspaceId), labelsKey(teamId)]);
          return label;
        },
        (error: unknown) => {
          showErrorToast(errorMessage(error, 'Could not create that label.'));
          return null;
        }
      ),
    [workspaceId]
  );

  return {
    context,
    forTeam,
    isLoading: config.isLoading,
    read: config.read,
    createLabel,
  };
};

export default useIssueContext;

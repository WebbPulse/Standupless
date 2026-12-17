/**
 * The planning routes: a team's cycles, the workspace's projects, and the
 * workspace roadmap that reads across both. Every single-cycle route carries
 * `team_id` as a query parameter rather than a path segment, because a cycle
 * is filed under its team and a read without it would be a scan. A project is
 * workspace level and reached by its id alone; a `team_id` sent with it is
 * only checked against the project's teams.
 */

import type { QueryValue } from '@webbpulse/api-client';
import apiClient from './client';
import type {
  CycleCalendarFeedRead,
  CycleCreate,
  CycleHistoryRead,
  CycleListQuery,
  CycleListRead,
  CycleRead,
  CycleStartTodayRead,
  CycleUpdate,
  MilestoneConversionRead,
  MilestoneCreate,
  MilestoneListRead,
  MilestoneRead,
  MilestoneUpdate,
  ProjectCreate,
  ProjectHistoryRead,
  ProjectLinkCreate,
  ProjectLinkRead,
  ProjectLinkUpdate,
  ProjectListQuery,
  ProjectListRead,
  ProjectRead,
  ProjectRelationCreate,
  ProjectRelationListRead,
  ProjectRelationRead,
  ProjectUpdate,
  ProjectUpdateCreate,
  ProjectUpdateEdit,
  ProjectActivityListRead,
  ProjectUpdateListQuery,
  ProjectUpdateListRead,
  ProjectUpdateRead,
  RoadmapEntryRead,
  RoadmapListRead,
  RoadmapQuery,
  VelocityRead,
} from '../types/Api';
import {
  CycleCalendarFeedReadSchema,
  CycleHistoryReadSchema,
  CycleListReadSchema,
  CycleReadSchema,
  CycleStartTodayReadSchema,
  MilestoneConversionReadSchema,
  MilestoneListReadSchema,
  MilestoneReadSchema,
  ProjectActivityListReadSchema,
  ProjectHistoryReadSchema,
  ProjectLinkReadSchema,
  ProjectListReadSchema,
  ProjectReadSchema,
  ProjectRelationListReadSchema,
  ProjectRelationReadSchema,
  ProjectUpdateListReadSchema,
  ProjectUpdateReadSchema,
  RoadmapListReadSchema,
  VelocityReadSchema,
} from './schemas.generated';

/** The route cycles are listed and created on. */
export const cyclesPath = (workspaceId: string): string =>
  `/workspaces/${workspaceId}/cycles`;

/** The route one cycle is read, edited and deleted through. */
export const cyclePath = (workspaceId: string, cycleId: string): string =>
  `${cyclesPath(workspaceId)}/${cycleId}`;

/** The route projects are listed and created on. */
export const projectsPath = (workspaceId: string): string =>
  `/workspaces/${workspaceId}/projects`;

/** The route one project is read, edited and deleted through. */
export const projectPath = (workspaceId: string, projectId: string): string =>
  `${projectsPath(workspaceId)}/${projectId}`;

/** The route one project's milestones are listed and created on. */
export const milestonesPath = (
  workspaceId: string,
  projectId: string
): string => `${projectPath(workspaceId, projectId)}/milestones`;

/** The route one project's Resources links are listed and created on. */
export const projectLinksPath = (
  workspaceId: string,
  projectId: string
): string => `${projectPath(workspaceId, projectId)}/links`;

/** The route one Resources link is edited and deleted through. */
export const projectLinkPath = (
  workspaceId: string,
  projectId: string,
  linkId: string
): string => `${projectLinksPath(workspaceId, projectId)}/${linkId}`;

/** The route one milestone is edited and deleted through. */
export const milestonePath = (
  workspaceId: string,
  projectId: string,
  milestoneId: string
): string => `${milestonesPath(workspaceId, projectId)}/${milestoneId}`;

/** The route one project's dependencies are listed and added on. */
export const projectRelationsPath = (
  workspaceId: string,
  projectId: string
): string => `${projectPath(workspaceId, projectId)}/relations`;

/** The route one project's updates are listed and posted on. */
export const projectUpdatesPath = (
  workspaceId: string,
  projectId: string
): string => `${projectPath(workspaceId, projectId)}/updates`;

/** The route a project's activity feed is read through. */
export const projectActivityPath = (
  workspaceId: string,
  projectId: string
): string => `${projectPath(workspaceId, projectId)}/activity`;

/** The route one project update is edited and deleted through. */
export const projectUpdatePath = (
  workspaceId: string,
  projectId: string,
  updateId: string
): string => `${projectUpdatesPath(workspaceId, projectId)}/${updateId}`;

/** The route the roadmap is read from. */
export const roadmapPath = (workspaceId: string): string =>
  `/workspaces/${workspaceId}/roadmap`;

type QueryBag = Record<string, QueryValue>;

const listOptions = (
  query: QueryBag,
  signal?: AbortSignal
): { query: QueryBag; signal?: AbortSignal } =>
  signal === undefined ? { query } : { query, signal };

/**
 * Lists one team's cycles by start date ascending. The team is required
 * rather than optional: the list is a query under the team's own prefix, so
 * there is no workspace wide cycle read, and the roadmap is what answers the
 * cross-team question.
 */
export const listCycles = async (
  workspaceId: string,
  query: CycleListQuery,
  signal?: AbortSignal
): Promise<CycleListRead> => {
  const response = await apiClient.get<CycleListRead>(cyclesPath(workspaceId), {
    ...listOptions({ ...query }, signal),
    parse: CycleListReadSchema,
  });
  const body = response.data;
  return {
    cycles: Array.isArray(body?.cycles) ? body.cycles : [],
    next_cursor: body?.next_cursor ?? null,
  };
};

/**
 * Creates a cycle. `status` is derived from the dates on every read, so it is
 * absent from the body and there is nothing here to keep in step with them.
 */
export const createCycle = async (
  workspaceId: string,
  body: CycleCreate
): Promise<CycleRead> => {
  const response = await apiClient.post<CycleRead>(
    cyclesPath(workspaceId),
    body,
    { parse: CycleReadSchema }
  );
  return response.data;
};

/** Reads one cycle. */
export const getCycle = async (
  workspaceId: string,
  cycleId: string,
  teamId: string,
  signal?: AbortSignal
): Promise<CycleRead> => {
  const response = await apiClient.get<CycleRead>(
    cyclePath(workspaceId, cycleId),
    { ...listOptions({ team_id: teamId }, signal), parse: CycleReadSchema }
  );
  return response.data;
};

/**
 * Reads a cycle's daily burn-up history. One value per day from the first
 * day to today or the end, whichever is sooner; an upcoming cycle has none.
 */
export const getCycleHistory = async (
  workspaceId: string,
  cycleId: string,
  teamId: string,
  signal?: AbortSignal
): Promise<CycleHistoryRead> => {
  const response = await apiClient.get<CycleHistoryRead>(
    `${cyclePath(workspaceId, cycleId)}/history`,
    {
      ...listOptions({ team_id: teamId }, signal),
      parse: CycleHistoryReadSchema,
    }
  );
  const body = response.data;
  return { ...body, days: Array.isArray(body?.days) ? body.days : [] };
};

/**
 * Reads a team's velocity over its last `limit` closed cycles, with the
 * cycle being planned for capacity guidance.
 */
export const getVelocity = async (
  workspaceId: string,
  teamId: string,
  limit?: number,
  signal?: AbortSignal
): Promise<VelocityRead> => {
  const query: QueryBag =
    limit === undefined ? { team_id: teamId } : { team_id: teamId, limit };
  const response = await apiClient.get<VelocityRead>(
    `${cyclesPath(workspaceId)}/velocity`,
    { ...listOptions(query, signal), parse: VelocityReadSchema }
  );
  const body = response.data;
  return {
    ...body,
    cycles: Array.isArray(body?.cycles) ? body.cycles : [],
    upcoming: body?.upcoming ?? null,
  };
};

/**
 * Edits a cycle. The team is sent on every patch because it names the row
 * rather than being a field of it, and a cycle never moves between teams.
 */
export const updateCycle = async (
  workspaceId: string,
  cycleId: string,
  body: CycleUpdate
): Promise<CycleRead> => {
  const response = await apiClient.patch<CycleRead>(
    cyclePath(workspaceId, cycleId),
    body,
    { parse: CycleReadSchema }
  );
  return response.data;
};

const cycleCalendarFeedPath = (workspaceId: string): string =>
  `${cyclesPath(workspaceId)}/calendar-feed`;

/** Whether the caller holds a cycle calendar feed for a team, never its URL. */
export const getCycleCalendarFeed = async (
  workspaceId: string,
  teamId: string,
  signal?: AbortSignal
): Promise<CycleCalendarFeedRead> => {
  const response = await apiClient.get<CycleCalendarFeedRead>(
    cycleCalendarFeedPath(workspaceId),
    {
      ...(signal === undefined
        ? { query: { team_id: teamId } }
        : { query: { team_id: teamId }, signal }),
      parse: CycleCalendarFeedReadSchema,
    }
  );
  return response.data;
};

/**
 * Mints the caller's cycle calendar feed URL for a team. Minting again retires
 * the URL minted before, so this is also how a leaked URL is rotated.
 */
export const createCycleCalendarFeed = async (
  workspaceId: string,
  teamId: string
): Promise<CycleCalendarFeedRead> => {
  const response = await apiClient.post<CycleCalendarFeedRead>(
    cycleCalendarFeedPath(workspaceId),
    { team_id: teamId },
    { parse: CycleCalendarFeedReadSchema }
  );
  return response.data;
};

/** Revokes the caller's cycle calendar feed for a team. */
export const revokeCycleCalendarFeed = async (
  workspaceId: string,
  teamId: string
): Promise<void> => {
  await apiClient.delete(cycleCalendarFeedPath(workspaceId), {
    query: { team_id: teamId },
  });
};

/**
 * Starts a team's next upcoming cycle today. The current cycle ends yesterday
 * and its unfinished issues move into the started one.
 */
export const startCycleToday = async (
  workspaceId: string,
  cycleId: string,
  teamId: string
): Promise<CycleStartTodayRead> => {
  const response = await apiClient.post<CycleStartTodayRead>(
    `${cyclePath(workspaceId, cycleId)}/start-today`,
    { team_id: teamId },
    { parse: CycleStartTodayReadSchema }
  );
  return response.data;
};

/**
 * Ends a team's current cycle at the close of today, in the team's timezone.
 * The cycle close rolls its unfinished issues into the next cycle once today
 * is over; a cycle that is not current answers 409.
 */
export const endCycleToday = async (
  workspaceId: string,
  cycleId: string,
  teamId: string
): Promise<CycleRead> => {
  const response = await apiClient.post<CycleRead>(
    `${cyclePath(workspaceId, cycleId)}/end-today`,
    { team_id: teamId },
    { parse: CycleReadSchema }
  );
  return response.data;
};

/**
 * Deletes a cycle. Issues pointing at it keep their `cycle_id` until they are
 * next patched, and the pointer simply stops resolving.
 */
export const deleteCycle = async (
  workspaceId: string,
  cycleId: string,
  teamId: string
): Promise<void> => {
  await apiClient.delete(cyclePath(workspaceId, cycleId), {
    query: { team_id: teamId },
  });
};

/**
 * Lists the workspace's projects the caller can see, by target date
 * ascending, undated last. A `team_id` narrows it to projects on that team.
 */
export const listProjects = async (
  workspaceId: string,
  query: ProjectListQuery,
  signal?: AbortSignal
): Promise<ProjectListRead> => {
  const response = await apiClient.get<ProjectListRead>(
    projectsPath(workspaceId),
    { ...listOptions({ ...query }, signal), parse: ProjectListReadSchema }
  );
  const body = response.data;
  return {
    projects: Array.isArray(body?.projects) ? body.projects : [],
    next_cursor: body?.next_cursor ?? null,
  };
};

/**
 * Creates a project. Unlike a cycle its `status` is stored, because a target
 * date alone cannot say whether the work has begun.
 */
export const createProject = async (
  workspaceId: string,
  body: ProjectCreate
): Promise<ProjectRead> => {
  const response = await apiClient.post<ProjectRead>(
    projectsPath(workspaceId),
    body,
    { parse: ProjectReadSchema }
  );
  return response.data;
};

const teamQuery = (teamId?: string): QueryBag =>
  teamId === undefined ? {} : { team_id: teamId };

/**
 * Reads one project by its id. A `teamId`, when given, must be one of the
 * project's teams, so an older link carrying its team still resolves.
 */
export const getProject = async (
  workspaceId: string,
  projectId: string,
  teamId?: string,
  signal?: AbortSignal
): Promise<ProjectRead> => {
  const response = await apiClient.get<ProjectRead>(
    projectPath(workspaceId, projectId),
    { ...listOptions(teamQuery(teamId), signal), parse: ProjectReadSchema }
  );
  return response.data;
};

/** Edits a project. A null `target_date` clears it and leaves it undated. */
export const updateProject = async (
  workspaceId: string,
  projectId: string,
  body: ProjectUpdate
): Promise<ProjectRead> => {
  const response = await apiClient.patch<ProjectRead>(
    projectPath(workspaceId, projectId),
    body,
    { parse: ProjectReadSchema }
  );
  return response.data;
};

/** Archives a project, which hides it from the list until it is restored. */
export const archiveProject = async (
  workspaceId: string,
  projectId: string
): Promise<ProjectRead> => {
  const response = await apiClient.post<ProjectRead>(
    `${projectPath(workspaceId, projectId)}/archive`,
    undefined,
    { parse: ProjectReadSchema }
  );
  return response.data;
};

/** Restores an archived project to the list. */
export const unarchiveProject = async (
  workspaceId: string,
  projectId: string
): Promise<ProjectRead> => {
  const response = await apiClient.post<ProjectRead>(
    `${projectPath(workspaceId, projectId)}/unarchive`,
    undefined,
    { parse: ProjectReadSchema }
  );
  return response.data;
};

/** Deletes a project, which needs an admin of every one of its teams. */
export const deleteProject = async (
  workspaceId: string,
  projectId: string,
  teamId?: string
): Promise<void> => {
  await apiClient.delete(projectPath(workspaceId, projectId), {
    query: teamQuery(teamId),
  });
};

/**
 * Lists one project's dependencies from its own side, each either `blocks` or
 * `blocked_by`. A project holds few, so the answer is whole.
 */
export const listProjectRelations = async (
  workspaceId: string,
  projectId: string,
  signal?: AbortSignal
): Promise<ProjectRelationRead[]> => {
  const response = await apiClient.get<ProjectRelationListRead>(
    projectRelationsPath(workspaceId, projectId),
    { ...listOptions({}, signal), parse: ProjectRelationListReadSchema }
  );
  const body = response.data;
  return Array.isArray(body?.relations) ? body.relations : [];
};

/**
 * Makes a project block, or be blocked by, another. A pair already linked the
 * same way answers the stored link, and a loop is refused with a 422.
 */
export const createProjectRelation = async (
  workspaceId: string,
  projectId: string,
  body: ProjectRelationCreate
): Promise<ProjectRelationRead> => {
  const response = await apiClient.post<ProjectRelationRead>(
    projectRelationsPath(workspaceId, projectId),
    body,
    { parse: ProjectRelationReadSchema }
  );
  return response.data;
};

/** Removes one dependency of a project, from either side. */
export const deleteProjectRelation = async (
  workspaceId: string,
  projectId: string,
  relationId: string
): Promise<void> => {
  await apiClient.delete(
    `${projectRelationsPath(workspaceId, projectId)}/${relationId}`
  );
};

/**
 * Lists one project's milestones in their manual order. A project holds a
 * bounded set, so the answer is whole and there is no cursor to follow.
 */
export const listMilestones = async (
  workspaceId: string,
  projectId: string,
  signal?: AbortSignal
): Promise<MilestoneRead[]> => {
  const response = await apiClient.get<MilestoneListRead>(
    milestonesPath(workspaceId, projectId),
    { ...listOptions({}, signal), parse: MilestoneListReadSchema }
  );
  const body = response.data;
  return Array.isArray(body?.milestones) ? body.milestones : [];
};

/** Adds a milestone, after the last one unless a `sort_order` is given. */
export const createMilestone = async (
  workspaceId: string,
  projectId: string,
  body: MilestoneCreate
): Promise<MilestoneRead> => {
  const response = await apiClient.post<MilestoneRead>(
    milestonesPath(workspaceId, projectId),
    body,
    { parse: MilestoneReadSchema }
  );
  return response.data;
};

/**
 * Edits a milestone. A reorder is a patch of `sort_order` alone, so a drag
 * rewrites only the row that moved.
 */
export const updateMilestone = async (
  workspaceId: string,
  projectId: string,
  milestoneId: string,
  body: MilestoneUpdate
): Promise<MilestoneRead> => {
  const response = await apiClient.patch<MilestoneRead>(
    milestonePath(workspaceId, projectId, milestoneId),
    body,
    { parse: MilestoneReadSchema }
  );
  return response.data;
};

/**
 * Deletes a milestone. Its issues stay in the project, and the server clears
 * the milestone off them shortly after.
 */
export const deleteMilestone = async (
  workspaceId: string,
  projectId: string,
  milestoneId: string
): Promise<void> => {
  await apiClient.delete(milestonePath(workspaceId, projectId, milestoneId));
};

/**
 * Turns a milestone into its own project. Its issues move into the new
 * project and the milestone is deleted.
 */
export const convertMilestoneToProject = async (
  workspaceId: string,
  projectId: string,
  milestoneId: string
): Promise<MilestoneConversionRead> => {
  const response = await apiClient.post<MilestoneConversionRead>(
    `${milestonePath(workspaceId, projectId, milestoneId)}/convert-to-project`,
    undefined,
    { parse: MilestoneConversionReadSchema }
  );
  return response.data;
};

/** Adds a Resources link, after the last one unless a `sort_order` is given. */
export const createProjectLink = async (
  workspaceId: string,
  projectId: string,
  body: ProjectLinkCreate
): Promise<ProjectLinkRead> => {
  const response = await apiClient.post<ProjectLinkRead>(
    projectLinksPath(workspaceId, projectId),
    body,
    { parse: ProjectLinkReadSchema }
  );
  return response.data;
};

/**
 * Edits a Resources link. A reorder is a patch of `sort_order` alone, so a
 * move rewrites only the row that moved.
 */
export const updateProjectLink = async (
  workspaceId: string,
  projectId: string,
  linkId: string,
  body: ProjectLinkUpdate
): Promise<ProjectLinkRead> => {
  const response = await apiClient.patch<ProjectLinkRead>(
    projectLinkPath(workspaceId, projectId, linkId),
    body,
    { parse: ProjectLinkReadSchema }
  );
  return response.data;
};

/** Removes a Resources link from the project. */
export const deleteProjectLink = async (
  workspaceId: string,
  projectId: string,
  linkId: string
): Promise<void> => {
  await apiClient.delete(projectLinkPath(workspaceId, projectId, linkId));
};

/**
 * Reads a project's daily progress history and its projected finish. With
 * nothing recorded yet `recorded_since` is null and `days` holds today alone.
 */
export const getProjectHistory = async (
  workspaceId: string,
  projectId: string,
  signal?: AbortSignal
): Promise<ProjectHistoryRead> => {
  const response = await apiClient.get<ProjectHistoryRead>(
    `${projectPath(workspaceId, projectId)}/history`,
    { ...listOptions({}, signal), parse: ProjectHistoryReadSchema }
  );
  const body = response.data;
  return {
    ...body,
    days: Array.isArray(body?.days) ? body.days : [],
    projection: body?.projection ?? null,
  };
};

/** Lists one project's recorded changes, newest first, a cursor page at a time. */
export const listProjectActivity = async (
  workspaceId: string,
  projectId: string,
  query: ProjectUpdateListQuery = {},
  signal?: AbortSignal
): Promise<ProjectActivityListRead> => {
  const response = await apiClient.get<ProjectActivityListRead>(
    projectActivityPath(workspaceId, projectId),
    {
      ...listOptions({ ...query }, signal),
      parse: ProjectActivityListReadSchema,
    }
  );
  const body = response.data;
  return {
    activity: Array.isArray(body?.activity) ? body.activity : [],
    next_cursor: body?.next_cursor ?? null,
  };
};

/** Lists one project's updates, newest first, a cursor page at a time. */
export const listProjectUpdates = async (
  workspaceId: string,
  projectId: string,
  query: ProjectUpdateListQuery = {},
  signal?: AbortSignal
): Promise<ProjectUpdateListRead> => {
  const response = await apiClient.get<ProjectUpdateListRead>(
    projectUpdatesPath(workspaceId, projectId),
    { ...listOptions({ ...query }, signal), parse: ProjectUpdateListReadSchema }
  );
  const body = response.data;
  return {
    updates: Array.isArray(body?.updates) ? body.updates : [],
    next_cursor: body?.next_cursor ?? null,
  };
};

/**
 * Posts an update on a project. The server sets the project's health to the
 * update's, so the project is re-read after it rather than patched here.
 */
export const createProjectUpdate = async (
  workspaceId: string,
  projectId: string,
  body: ProjectUpdateCreate
): Promise<ProjectUpdateRead> => {
  const response = await apiClient.post<ProjectUpdateRead>(
    projectUpdatesPath(workspaceId, projectId),
    body,
    { parse: ProjectUpdateReadSchema }
  );
  return response.data;
};

/** Edits an update's body or health, which its author or an admin may do. */
export const updateProjectUpdate = async (
  workspaceId: string,
  projectId: string,
  updateId: string,
  body: ProjectUpdateEdit
): Promise<ProjectUpdateRead> => {
  const response = await apiClient.patch<ProjectUpdateRead>(
    projectUpdatePath(workspaceId, projectId, updateId),
    body,
    { parse: ProjectUpdateReadSchema }
  );
  return response.data;
};

/**
 * Deletes an update. Removing the newest one hands the project's health back
 * to the update before it.
 */
export const deleteProjectUpdate = async (
  workspaceId: string,
  projectId: string,
  updateId: string
): Promise<void> => {
  await apiClient.delete(projectUpdatePath(workspaceId, projectId, updateId));
};

/**
 * Reads the roadmap across every team the caller can see, by date ascending
 * with the undated entries last. There is no team list parameter: the
 * server fans out over exactly the teams the caller's own context allows,
 * so a wider read is not something a caller can ask for.
 */
export const listRoadmap = async (
  workspaceId: string,
  query: RoadmapQuery = {},
  signal?: AbortSignal
): Promise<RoadmapListRead> => {
  const response = await apiClient.get<RoadmapListRead>(
    roadmapPath(workspaceId),
    { ...listOptions({ ...query }, signal), parse: RoadmapListReadSchema }
  );
  const body = response.data;
  return {
    entries: Array.isArray(body?.entries) ? body.entries : [],
    next_cursor: body?.next_cursor ?? null,
  };
};

/** An empty roadmap page, for a query disabled before its ids are known. */
export const emptyRoadmapPage = (): RoadmapListRead => ({
  entries: [],
  next_cursor: null,
});

/**
 * Appends a cursor page of roadmap entries, dropping a repeated row. A merged
 * cursor can repeat an entry when a write lands between two pages, and the key
 * has to fold the kind in because a cycle and a project may share an id
 * space only by accident of both being ULIDs.
 */
export const appendRoadmapEntries = (
  held: RoadmapEntryRead[],
  incoming: RoadmapEntryRead[]
): RoadmapEntryRead[] => {
  const seen = new Set(held.map((row) => `${row.kind}:${row.id}`));
  return [
    ...held,
    ...incoming.filter((row) => !seen.has(`${row.kind}:${row.id}`)),
  ];
};

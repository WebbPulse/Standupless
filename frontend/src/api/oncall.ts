/**
 * The on-call schedule routes: a team's rotations in layers, the overrides that
 * put one person on call over a window ahead of every layer, and the timeline
 * that resolves both into who is on call. Any team member keeps them. A patch
 * that sends `layers` replaces them whole.
 */

import apiClient, { type RequestOptions } from './client';
import {
  OverrideListReadSchema,
  OverrideReadSchema,
  ScheduleListReadSchema,
  ScheduleReadSchema,
  TimelineReadSchema,
} from './schemas.generated';
import type {
  OncallOverrideCreate,
  OncallOverrideListRead,
  OncallOverrideRead,
  OncallScheduleCreate,
  OncallScheduleListRead,
  OncallScheduleRead,
  OncallScheduleUpdate,
  OncallTimelineRead,
} from '../types/Api';

/**
 * The route a team's on-call schedules are listed on and added to.
 *
 * @param workspaceId - The workspace.
 * @param teamId - The team.
 * @returns The path.
 */
export const oncallSchedulesPath = (
  workspaceId: string,
  teamId: string
): string => `/workspaces/${workspaceId}/teams/${teamId}/oncall-schedules`;

/**
 * The route one on-call schedule is read, patched and deleted on.
 *
 * @param workspaceId - The workspace.
 * @param teamId - The team.
 * @param scheduleId - The schedule.
 * @returns The path.
 */
export const oncallSchedulePath = (
  workspaceId: string,
  teamId: string,
  scheduleId: string
): string => `${oncallSchedulesPath(workspaceId, teamId)}/${scheduleId}`;

/**
 * The route one schedule's overrides are listed on and added to.
 *
 * @param workspaceId - The workspace.
 * @param teamId - The team.
 * @param scheduleId - The schedule.
 * @returns The path.
 */
export const oncallOverridesPath = (
  workspaceId: string,
  teamId: string,
  scheduleId: string
): string => `${oncallSchedulePath(workspaceId, teamId, scheduleId)}/overrides`;

/**
 * The route one schedule's resolved timeline is read from.
 *
 * @param workspaceId - The workspace.
 * @param teamId - The team.
 * @param scheduleId - The schedule.
 * @returns The path.
 */
export const oncallTimelinePath = (
  workspaceId: string,
  teamId: string,
  scheduleId: string
): string => `${oncallSchedulePath(workspaceId, teamId, scheduleId)}/timeline`;

/**
 * Passes an abort signal through only when one was given.
 *
 * @param signal - The caller's abort signal, if any.
 * @returns The request options carrying it.
 */
const signalOptions = (signal?: AbortSignal): RequestOptions =>
  signal === undefined ? {} : { signal };

/**
 * Lists a team's on-call schedules, oldest first.
 *
 * @param workspaceId - The workspace.
 * @param teamId - The team.
 * @param signal - Aborts the read.
 * @returns The schedules.
 */
export const listOncallSchedules = async (
  workspaceId: string,
  teamId: string,
  signal?: AbortSignal
): Promise<OncallScheduleListRead> => {
  const response = await apiClient.get<OncallScheduleListRead>(
    oncallSchedulesPath(workspaceId, teamId),
    { ...signalOptions(signal), parse: ScheduleListReadSchema }
  );
  return response.data;
};

/**
 * Creates an on-call schedule with its layers.
 *
 * @param workspaceId - The workspace.
 * @param teamId - The team.
 * @param body - The schedule's fields.
 * @returns The stored schedule.
 */
export const createOncallSchedule = async (
  workspaceId: string,
  teamId: string,
  body: OncallScheduleCreate
): Promise<OncallScheduleRead> => {
  const response = await apiClient.post<OncallScheduleRead>(
    oncallSchedulesPath(workspaceId, teamId),
    body,
    { parse: ScheduleReadSchema }
  );
  return response.data;
};

/**
 * Changes a schedule's name, description, timezone or layers.
 *
 * @param workspaceId - The workspace.
 * @param teamId - The team.
 * @param scheduleId - The schedule.
 * @param body - The fields to change; `layers` replaces them whole.
 * @returns The stored schedule.
 */
export const updateOncallSchedule = async (
  workspaceId: string,
  teamId: string,
  scheduleId: string,
  body: OncallScheduleUpdate
): Promise<OncallScheduleRead> => {
  const response = await apiClient.patch<OncallScheduleRead>(
    oncallSchedulePath(workspaceId, teamId, scheduleId),
    body,
    { parse: ScheduleReadSchema }
  );
  return response.data;
};

/**
 * Deletes a schedule and its overrides.
 *
 * @param workspaceId - The workspace.
 * @param teamId - The team.
 * @param scheduleId - The schedule.
 */
export const deleteOncallSchedule = async (
  workspaceId: string,
  teamId: string,
  scheduleId: string
): Promise<void> => {
  await apiClient.delete(oncallSchedulePath(workspaceId, teamId, scheduleId));
};

/**
 * Lists a schedule's overrides, earliest start first.
 *
 * @param workspaceId - The workspace.
 * @param teamId - The team.
 * @param scheduleId - The schedule.
 * @param signal - Aborts the read.
 * @returns The overrides.
 */
export const listOncallOverrides = async (
  workspaceId: string,
  teamId: string,
  scheduleId: string,
  signal?: AbortSignal
): Promise<OncallOverrideListRead> => {
  const response = await apiClient.get<OncallOverrideListRead>(
    oncallOverridesPath(workspaceId, teamId, scheduleId),
    { ...signalOptions(signal), parse: OverrideListReadSchema }
  );
  return response.data;
};

/**
 * Puts one person on call for a schedule over a window.
 *
 * @param workspaceId - The workspace.
 * @param teamId - The team.
 * @param scheduleId - The schedule.
 * @param body - Who covers, from when, until when.
 * @returns The stored override.
 */
export const createOncallOverride = async (
  workspaceId: string,
  teamId: string,
  scheduleId: string,
  body: OncallOverrideCreate
): Promise<OncallOverrideRead> => {
  const response = await apiClient.post<OncallOverrideRead>(
    oncallOverridesPath(workspaceId, teamId, scheduleId),
    body,
    { parse: OverrideReadSchema }
  );
  return response.data;
};

/**
 * Removes one override.
 *
 * @param workspaceId - The workspace.
 * @param teamId - The team.
 * @param scheduleId - The schedule.
 * @param overrideId - The override.
 */
export const deleteOncallOverride = async (
  workspaceId: string,
  teamId: string,
  scheduleId: string,
  overrideId: string
): Promise<void> => {
  await apiClient.delete(
    `${oncallOverridesPath(workspaceId, teamId, scheduleId)}/${overrideId}`
  );
};

/**
 * Reads who is on call for a schedule over a window of at most 31 days.
 *
 * @param workspaceId - The workspace.
 * @param teamId - The team.
 * @param scheduleId - The schedule.
 * @param from - The window's start, as an ISO instant.
 * @param to - The window's end, as an ISO instant.
 * @param signal - Aborts the read.
 * @returns The resolved timeline.
 */
export const getOncallTimeline = async (
  workspaceId: string,
  teamId: string,
  scheduleId: string,
  from: string,
  to: string,
  signal?: AbortSignal
): Promise<OncallTimelineRead> => {
  const response = await apiClient.get<OncallTimelineRead>(
    oncallTimelinePath(workspaceId, teamId, scheduleId),
    { ...signalOptions(signal), query: { from, to }, parse: TimelineReadSchema }
  );
  return response.data;
};

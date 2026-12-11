/**
 * The triage routes: a team's waiting issues, the per-team counts behind the
 * sidebar badges, the four ways an issue leaves triage, and the team's triage settings.
 */

import apiClient from './client';
import type {
  IssueListRead,
  IssueRead,
  TriageAccept,
  TriageDecline,
  TriageDuplicate,
  TriageSettingsRead,
  TriageSettingsUpdate,
  TriageSnooze,
  TriageSummaryRead,
} from '../types/Api';
import {
  IssueListReadSchema,
  IssueReadSchema,
  TriageSettingsReadSchema,
  TriageSummaryReadSchema,
} from './schemas.generated';

/** The route a team's triage inbox is read from. */
export const triagePath = (workspaceId: string): string =>
  `/workspaces/${workspaceId}/issues/triage`;

/** The route one issue's triage actions hang off. */
const issueTriagePath = (workspaceId: string, issueId: string): string =>
  `/workspaces/${workspaceId}/issues/${issueId}/triage`;

/** The route a team's triage settings are read and changed at. */
export const triageSettingsPath = (
  workspaceId: string,
  teamId: string
): string => `/workspaces/${workspaceId}/teams/${teamId}/triage-settings`;

/** The query the triage list reads. */
export interface TriageListQuery {
  team_id: string;
  /** True lists only the snoozed issues instead of the waiting ones. */
  snoozed?: boolean;
  /** Only issues requested by this member, or `me`. */
  requester_user_id?: string;
  /** Only issues requested by this Slack user. */
  requester_slack_user_id?: string;
  /** Only issues from this intake, or `none` for those with no requester. */
  requester_source?: 'slack' | 'email' | 'none';
  cursor?: string;
  limit?: number;
}

/** One page of a team's triage inbox, newest filed first. */
export const listTriage = async (
  workspaceId: string,
  query: TriageListQuery,
  signal?: AbortSignal
): Promise<IssueListRead> => {
  const response = await apiClient.get<IssueListRead>(triagePath(workspaceId), {
    query: { ...query },
    ...(signal === undefined ? {} : { signal }),
    parse: IssueListReadSchema,
  });
  const body = response.data;
  return {
    issues: Array.isArray(body?.issues) ? body.issues : [],
    next_cursor: body?.next_cursor ?? null,
  };
};

/** Each visible team with triage on and how many issues wait in it. */
export const getTriageSummary = async (
  workspaceId: string,
  signal?: AbortSignal
): Promise<TriageSummaryRead> => {
  const response = await apiClient.get<TriageSummaryRead>(
    `${triagePath(workspaceId)}/summary`,
    {
      ...(signal === undefined ? undefined : { signal }),
      parse: TriageSummaryReadSchema,
    }
  );
  return {
    teams: Array.isArray(response.data?.teams) ? response.data.teams : [],
  };
};

/** Accepts a waiting issue into the team. */
export const acceptTriage = async (
  workspaceId: string,
  issueId: string,
  body: TriageAccept = {}
): Promise<IssueRead> => {
  const response = await apiClient.post<IssueRead>(
    `${issueTriagePath(workspaceId, issueId)}/accept`,
    body,
    { parse: IssueReadSchema }
  );
  return response.data;
};

/** Declines a waiting issue to the team's cancelled status. */
export const declineTriage = async (
  workspaceId: string,
  issueId: string,
  body: TriageDecline = {}
): Promise<IssueRead> => {
  const response = await apiClient.post<IssueRead>(
    `${issueTriagePath(workspaceId, issueId)}/decline`,
    body,
    { parse: IssueReadSchema }
  );
  return response.data;
};

/** Closes a waiting issue as a duplicate of another. */
export const duplicateTriage = async (
  workspaceId: string,
  issueId: string,
  body: TriageDuplicate
): Promise<IssueRead> => {
  const response = await apiClient.post<IssueRead>(
    `${issueTriagePath(workspaceId, issueId)}/duplicate`,
    body,
    { parse: IssueReadSchema }
  );
  return response.data;
};

/** Hides a waiting issue until a moment, or brings it back with null. */
export const snoozeTriage = async (
  workspaceId: string,
  issueId: string,
  body: TriageSnooze
): Promise<IssueRead> => {
  const response = await apiClient.post<IssueRead>(
    `${issueTriagePath(workspaceId, issueId)}/snooze`,
    body,
    { parse: IssueReadSchema }
  );
  return response.data;
};

/** Reads a team's triage settings, off with nobody on duty when never set. */
export const getTriageSettings = async (
  workspaceId: string,
  teamId: string,
  signal?: AbortSignal
): Promise<TriageSettingsRead> => {
  const response = await apiClient.get<TriageSettingsRead>(
    triageSettingsPath(workspaceId, teamId),
    {
      ...(signal === undefined ? undefined : { signal }),
      parse: TriageSettingsReadSchema,
    }
  );
  return response.data;
};

/** Changes a team's triage settings; omitted fields keep their value. Team admin only. */
export const updateTriageSettings = async (
  workspaceId: string,
  teamId: string,
  body: TriageSettingsUpdate
): Promise<TriageSettingsRead> => {
  const response = await apiClient.patch<TriageSettingsRead>(
    triageSettingsPath(workspaceId, teamId),
    body,
    { parse: TriageSettingsReadSchema }
  );
  return response.data;
};

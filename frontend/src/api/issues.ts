/**
 * The issue routes: issues themselves, their children, their links and their
 * activity. Issues are workspace scoped rather than nested under a team, so
 * a link and the "my issues" read can cross teams without a second call.
 */

import apiClient from './client';
import { conditionalGet, type ReadContext } from './conditional';
import type { QueryValue } from '@webbpulse/api-client';
import {
  polledResponse,
  type PolledQueryContext,
  type PolledResponse,
} from '@webbpulse/api-client/react';
import { rememberIssueRef } from '../lib/issueRefs';
import type {
  ActivityListRead,
  ActivityRead,
  DeletedIssueListRead,
  IssueConversionRead,
  IssueDuplicate,
  IssueCreate,
  IssueDescriptionVersionListRead,
  IssueDescriptionVersionRead,
  IssueExportRead,
  IssueListQuery,
  IssueListRead,
  IssueLookupRead,
  IssueMove,
  IssuePriority,
  IssueRead,
  IssueListSort,
  IssueUpdate,
  LinkCreate,
  LinkListRead,
  LinkRead,
  LinkType,
  SlaStatus,
  StatusCategory,
} from '../types/Api';
import {
  ActivityListReadSchema,
  DeletedIssueListReadSchema,
  IssueBulkReadSchema,
  IssueConversionReadSchema,
  IssueDescriptionVersionListReadSchema,
  IssueExportReadSchema,
  IssueListReadSchema,
  IssueLookupReadSchema,
  IssueReadSchema,
  IssueSyncListReadSchema,
  LinkListReadSchema,
  LinkReadSchema,
} from './schemas.generated';

export type { IssueListSort };

/** The route a workspace's issues are read from. */
export const issuesPath = (workspaceId: string): string =>
  `/workspaces/${workspaceId}/issues`;

/** The route a workspace's issues are exported from as CSV, a page at a time. */
export const issuesExportPath = (workspaceId: string): string =>
  `${issuesPath(workspaceId)}/export`;

/** The route one issue is read from. */
export const issuePath = (workspaceId: string, issueId: string): string =>
  `${issuesPath(workspaceId)}/${issueId}`;

/** The route one issue is read from by its human key, such as `ENG-12`. */
export const issueByKeyPath = (workspaceId: string, key: string): string =>
  `${issuesPath(workspaceId)}/by-key/${encodeURIComponent(key)}`;

/** The route several issues are read from at once by their human keys. */
export const issuesByKeysPath = (workspaceId: string): string =>
  `${issuesPath(workspaceId)}/by-keys`;

/** The route an issue's direct children are read from. */
export const issueChildrenPath = (
  workspaceId: string,
  issueId: string
): string => `${issuePath(workspaceId, issueId)}/children`;

/** The route an issue's links are read from. */
export const issueLinksPath = (workspaceId: string, issueId: string): string =>
  `${issuePath(workspaceId, issueId)}/links`;

/** The route an issue's activity is read from. */
export const issueActivityPath = (
  workspaceId: string,
  issueId: string
): string => `${issuePath(workspaceId, issueId)}/activity`;

/**
 * The literal the list route accepts in place of a user id, so a caller can
 * filter to itself without first reading who it is.
 */
export const ME = 'me';

/**
 * The literal the list route reads as "unset": unassigned, unlabelled, no
 * project, no cycle or top level. On `priority` it is the stored priority.
 */
export const NONE = 'none';

/** The groupings whose per-group counts a list's page one can carry. */
export type ListGroupTotalsBy = 'assignee' | 'project' | 'focus' | 'status';

/** The customer filter value that keeps rows with a request marked important. */
export const IMPORTANT_CUSTOMER = 'important';

/** The largest batch the bulk patch accepts, matching the server's cap. */
export const BULK_MAX_ISSUES = 50;

/** One filter value or several, which the route reads as any of. */
export type FilterValues<T extends string = string> = T | T[];

/**
 * The full issue list query. Every repeatable key serialises as repeated
 * query keys, values within a key are any of, keys must all hold, and each
 * `_not` key excludes. A plain {@link IssueListQuery} is still a valid value.
 */
export interface IssueListFilters {
  team_id?: string;
  /** Narrows a workspace list to these teams. */
  team_id_in?: FilterValues;
  team_id_not?: FilterValues;
  /** Only these issues. */
  issue_id?: FilterValues;
  /** Only the issues these keys name, across teams; keys naming nothing are skipped. */
  key?: FilterValues;
  created_after?: string;
  created_before?: string;
  updated_after?: string;
  updated_before?: string;
  status_id?: FilterValues;
  status_id_not?: FilterValues;
  status_category?: FilterValues<StatusCategory | 'canceled'>;
  status_category_not?: FilterValues<StatusCategory | 'canceled'>;
  assignee_id?: FilterValues;
  assignee_id_not?: FilterValues;
  creator_id?: FilterValues;
  creator_id_not?: FilterValues;
  /** Issues any of these people follow; `me` is the caller. */
  subscriber_id?: FilterValues;
  subscriber_id_not?: FilterValues;
  label_id?: FilterValues;
  label_id_not?: FilterValues;
  /** Issues carrying every one of these labels. */
  label_id_all?: FilterValues;
  priority?: FilterValues<IssuePriority>;
  priority_not?: FilterValues<IssuePriority>;
  /** Issues under any of these parents; `none` is a top level issue. */
  parent_id?: FilterValues;
  parent_id_not?: FilterValues;
  /** `true` for issues with at least one sub-issue, `false` for the rest. */
  has_sub_issues?: 'true' | 'false';
  cycle_id?: FilterValues;
  cycle_id_not?: FilterValues;
  /** Issues added to their cycle before it started or within its first day (`planned`), or later (`after_start`). */
  cycle_added?: FilterValues<'planned' | 'after_start'>;
  cycle_added_not?: FilterValues<'planned' | 'after_start'>;
  /** Issues added to their cycle after this day. */
  cycle_added_after?: string;
  /** Issues added to their cycle before this day. */
  cycle_added_before?: string;
  project_id?: FilterValues;
  project_id_not?: FilterValues;
  project_milestone_id?: FilterValues;
  project_milestone_id_not?: FilterValues;
  /** Estimates such as `M` or `3`; `none` is unestimated. */
  estimate?: FilterValues;
  estimate_not?: FilterValues;
  customer_id_not?: FilterValues;
  release_id_not?: FilterValues;
  due_before?: string;
  due_after?: string;
  /** Issues completed on or after this day. */
  completed_after?: string;
  /** Issues completed before this day. */
  completed_before?: string;
  /** Text the title or description must hold, ignoring case. */
  content?: string;
  /** Text neither the title nor the description may hold. */
  content_not?: string;
  /** How the conditions combine: every one (the default) or any one. */
  match?: 'all' | 'any';
  /** Groups of conditions as JSON text, each combined under its own `match`. */
  groups?: string;
  /** Where issues stand against their SLA; `none` is no SLA. */
  sla_status?: FilterValues<SlaStatus>;
  /** `true` for issues an open blocker holds up, `false` for the rest. */
  is_blocked?: 'true' | 'false';
  /** `true` for open issues that block another. */
  is_blocking?: 'true' | 'false';
  /** `true` for issues fully released but held open by `Refs`. */
  release_held?: 'true' | 'false';
  /** Issues holding a link of any of these types. */
  has_relation?: FilterValues<LinkType>;
  /** Issues these customers asked for; `none` is issues no customer asked for. */
  customer_id?: FilterValues;
  /** Issues a customer in any of these customer statuses asked for; `none` is issues no customer asked for. */
  customer_status_id?: FilterValues;
  customer_status_id_not?: FilterValues;
  /** Issues a customer in any of these customer tiers asked for; `none` is issues no customer asked for. */
  customer_tier_id?: FilterValues;
  customer_tier_id_not?: FilterValues;
  /** Issues an asking customer with at least this revenue asked for. */
  customer_revenue_min?: string;
  /** Issues an asking customer with at most this revenue asked for. */
  customer_revenue_max?: string;
  /** Issues an asking customer of at least this size asked for. */
  customer_size_min?: string;
  /** Issues an asking customer of at most this size asked for. */
  customer_size_max?: string;
  /** Issues carrying at least this many customer requests. */
  customer_request_count_min?: string;
  /** Issues carrying at most this many customer requests; `0` is unrequested issues. */
  customer_request_count_max?: string;
  /** `true` for issues with an important customer request, `false` for the rest. */
  customer_important?: 'true' | 'false';
  /** Issues these releases carry; `none` is issues in no release. */
  release_id?: FilterValues;
  q?: string;
  /** True to list archived issues too, which the list leaves out by default. */
  include_archived?: boolean;
  /** True to list only archived issues, the archive view. */
  archived_only?: boolean;
  /** True to list issues waiting in their team's triage too, left out by default. */
  include_triage?: boolean;
  /** True to add the sub-teams of `team_id` the caller can see, rolling them up. */
  include_sub_teams?: boolean;
  sort?: IssueListSort;
  /** True to turn the sort around, issues lacking the sorted value still last. */
  reverse?: boolean;
  /** True to list closed issues after the open ones, newest closed first. */
  completed_by_recency?: boolean;
  /**
   * Asks page one for each assignee's or project's count as well, or asks for
   * one person's issues paged by Focus section or by status group.
   */
  totals_by?: ListGroupTotalsBy;
  cursor?: string;
  limit?: number;
  /**
   * A `synced_at` from an earlier read. The answer is then only what changed
   * since, unpaged, with `removed_ids` for the rows to drop.
   */
  updated_since?: string;
}

/**
 * An issue with its manual position. `sort_order` is a fractional index over
 * `[0-9A-Za-z]`, null until the issue is first placed.
 */
export interface OrderedIssueRead extends IssueRead {
  sort_order?: string | null;
}

/** The single issue patch, plus the manual position, which records no activity. */
export interface IssueOrderUpdate extends IssueUpdate {
  sort_order?: string | null;
}

/**
 * The partial patch a bulk edit applies to every named issue. An explicit null
 * clears a field and an absent one is left alone; labels are added and removed
 * rather than replaced, so each issue keeps its other labels.
 */
export interface IssueBulkPatch {
  status_id?: string;
  assignee_id?: string | null;
  priority?: IssuePriority;
  add_label_ids?: string[];
  remove_label_ids?: string[];
  project_id?: string | null;
  project_milestone_id?: string | null;
  cycle_id?: string | null;
  estimate?: string | null;
  /** The parent every named issue moves under, or null to detach them. */
  parent_id?: string | null;
  /** True archives every named issue and false restores them. */
  archived?: boolean;
}

/** The bulk patch body: up to {@link BULK_MAX_ISSUES} ids and one patch. */
export interface IssueBulkUpdate {
  issue_ids: string[];
  patch: IssueBulkPatch;
  /** Write only issues whose estimate is this now, `none` for unestimated; the rest are skipped. */
  only_if_estimate?: string;
}

/**
 * The bulk patch answer. `issues` keeps request order; `skipped` names issues
 * deleted between the server's check and its write, or whose estimate did not
 * match `only_if_estimate`, the only per item outcomes, since every other
 * refusal fails the whole batch before anything is written.
 */
export interface IssueBulkRead {
  issues: OrderedIssueRead[];
  skipped: string[];
}

/**
 * The key a new row takes between two neighbours in a manual order, either
 * of which may be absent at an end. Keys are compared bytewise over the base
 * 62 alphabet, the same order the server sorts by.
 */
export const orderBetween = (
  before: string | null | undefined,
  after: string | null | undefined
): string => {
  const digits =
    '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz';
  const low = before ?? '';
  const high = after ?? '';
  if (high !== '' && low >= high) {
    throw new Error('orderBetween needs before to sort ahead of after');
  }
  let key = '';
  let bounded = high !== '';
  for (let index = 0; ; index += 1) {
    if (bounded && index >= high.length) {
      throw new Error('no key sorts ahead of an all zero key');
    }
    const lowDigit = index < low.length ? digits.indexOf(low[index] ?? '') : 0;
    const highDigit = bounded
      ? digits.indexOf(high[index] ?? '')
      : digits.length;
    if (highDigit - lowDigit > 1) {
      return key + digits[Math.floor((lowDigit + highDigit) / 2)];
    }
    if (highDigit > lowDigit) {
      bounded = false;
    }
    key += digits[lowDigit];
  }
};

const signalOptions = (
  signal?: AbortSignal
): { signal: AbortSignal } | undefined =>
  signal === undefined ? undefined : { signal };

const listOptions = (
  query: Record<string, QueryValue>,
  signal?: AbortSignal
): {
  query: Record<string, QueryValue>;
  signal?: AbortSignal;
} => (signal === undefined ? { query } : { query, signal });

const emptyIssuePage = (): IssueListRead => ({ issues: [], next_cursor: null });

const readIssuePage = (body: IssueListRead | undefined): IssueListRead => ({
  issues: Array.isArray(body?.issues) ? body.issues : [],
  next_cursor: body?.next_cursor ?? null,
  synced_at: body?.synced_at ?? null,
  removed_ids: Array.isArray(body?.removed_ids) ? body.removed_ids : [],
  resync_required: body?.resync_required === true,
  ...(body?.total === undefined ? {} : { total: body.total }),
  ...(body?.total_is_lower_bound === undefined
    ? {}
    : { total_is_lower_bound: body.total_is_lower_bound }),
  ...(body?.status_totals === undefined
    ? {}
    : { status_totals: body.status_totals }),
  ...(body?.group_totals === undefined
    ? {}
    : { group_totals: body.group_totals }),
  ...(body?.focus_sections === undefined
    ? {}
    : { focus_sections: body.focus_sections }),
});

/**
 * Lists issues, one cursor page at a time. Without `team_id` the server fans
 * out across every team the caller can see and merges by the sort key, which
 * is what makes a cross-team view one request rather than a loop.
 */
export const listIssues = async (
  workspaceId: string,
  query: IssueListQuery | IssueListFilters = {},
  signal?: AbortSignal
): Promise<IssueListRead> => {
  const response = await apiClient.get<IssueListRead>(issuesPath(workspaceId), {
    ...listOptions({ ...query }, signal),
    parse: IssueSyncListReadSchema,
  });
  return readIssuePage(response.data);
};

/** A delta read of the list, or null for a 304, with the tag to send next. */
export interface IssueDeltaRead {
  /** The delta, or null when the server said nothing changed. */
  page: IssueListRead | null;
  /** The weak ETag to send back as `If-None-Match`, when the server gave one. */
  etag: string | undefined;
}

/**
 * Reads what changed since `query.updated_since`, sending `etag` as
 * `If-None-Match` so a quiet poll is answered with a bodiless 304.
 */
export const listIssueDelta = async (
  workspaceId: string,
  query: IssueListFilters & { updated_since: string },
  etag: string | undefined,
  signal?: AbortSignal
): Promise<IssueDeltaRead> => {
  const response = polledResponse(
    await apiClient.get<IssueListRead>(issuesPath(workspaceId), {
      ...listOptions({ ...query }, signal),
      ...(etag === undefined ? {} : { headers: { 'If-None-Match': etag } }),
      parse: IssueSyncListReadSchema,
    })
  );
  if (response.notModified) {
    return { page: null, etag: response.etag ?? etag };
  }
  return { page: readIssuePage(response.data), etag: response.etag };
};

/** Creates an issue. The key comes from the team counter, never the caller. */
export const createIssue = async (
  workspaceId: string,
  body: IssueCreate
): Promise<IssueRead> => {
  const response = await apiClient.post<IssueRead>(
    issuesPath(workspaceId),
    body,
    { parse: IssueReadSchema }
  );
  return response.data;
};

/**
 * Reads one issue by id. Handed a polled query's context, the read is
 * conditional on the held ETag.
 */
export function getIssue(
  workspaceId: string,
  issueId: string,
  signal?: AbortSignal
): Promise<IssueRead>;
export function getIssue(
  workspaceId: string,
  issueId: string,
  context: PolledQueryContext
): Promise<PolledResponse<IssueRead | undefined>>;
export function getIssue(
  workspaceId: string,
  issueId: string,
  context?: ReadContext
): Promise<IssueRead | PolledResponse<IssueRead | undefined>> {
  return conditionalGet<IssueRead, IssueRead>(
    issuePath(workspaceId, issueId),
    IssueReadSchema,
    signalOptions,
    context,
    (body) => body
  );
}

/**
 * Reads one issue by its key, which the contract matches case insensitively.
 * Handed a polled query's context, the read is conditional on the held ETag.
 */
/**
 * Reads the issues several keys name in one request, for the chips a body
 * draws. Keys that name nothing the caller can see are simply absent from
 * `resolved`, so the batch never fails on one stale mention.
 */
export const lookupIssuesByKey = async (
  workspaceId: string,
  keys: readonly string[],
  signal?: AbortSignal
): Promise<IssueLookupRead> => {
  const response = await apiClient.get<IssueLookupRead>(
    issuesByKeysPath(workspaceId),
    { ...listOptions({ key: [...keys] }, signal), parse: IssueLookupReadSchema }
  );
  const body = response.data;
  const issues = Array.isArray(body?.issues) ? body.issues : [];
  const resolved = body?.resolved ?? {};
  for (const [key, id] of Object.entries(resolved)) {
    rememberIssueRef(workspaceId, id, key);
  }
  return { issues, resolved };
};

export function getIssueByKey(
  workspaceId: string,
  key: string,
  signal?: AbortSignal
): Promise<IssueRead>;
export function getIssueByKey(
  workspaceId: string,
  key: string,
  context: PolledQueryContext
): Promise<PolledResponse<IssueRead | undefined>>;
export function getIssueByKey(
  workspaceId: string,
  key: string,
  context?: ReadContext
): Promise<IssueRead | PolledResponse<IssueRead | undefined>> {
  return conditionalGet<IssueRead, IssueRead>(
    issueByKeyPath(workspaceId, key),
    IssueReadSchema,
    signalOptions,
    context,
    (body) => {
      rememberIssueRef(workspaceId, body.id, key);
      return body;
    }
  );
}

/** Updates an issue. Each changed field becomes one activity row server side. */
export const updateIssue = async (
  workspaceId: string,
  issueId: string,
  body: IssueOrderUpdate
): Promise<IssueRead> => {
  const response = await apiClient.patch<IssueRead>(
    issuePath(workspaceId, issueId),
    body,
    { parse: IssueReadSchema }
  );
  return response.data;
};

/**
 * Applies one patch to many issues. The server validates the whole batch
 * before writing any of it, so a 404, 403 or 422 means nothing changed.
 */
export const bulkUpdateIssues = async (
  workspaceId: string,
  body: IssueBulkUpdate
): Promise<IssueBulkRead> => {
  const response = await apiClient.patch<IssueBulkRead>(
    issuesPath(workspaceId),
    body,
    { parse: IssueBulkReadSchema }
  );
  const data = response.data;
  return {
    issues: Array.isArray(data?.issues) ? data.issues : [],
    skipped: Array.isArray(data?.skipped) ? data.skipped : [],
  };
};

/**
 * Moves an issue to its team's trash. It stays restorable for 30 days, and
 * its sub-issues, links and history wait for a restore.
 */
export const deleteIssue = async (
  workspaceId: string,
  issueId: string
): Promise<void> => {
  await apiClient.delete(issuePath(workspaceId, issueId));
};

/**
 * Brings a deleted issue back from the trash. Restoring a live issue answers
 * it unchanged, so an Undo that raced another restore is harmless.
 */
export const restoreIssue = async (
  workspaceId: string,
  issueId: string
): Promise<IssueRead> => {
  const response = await apiClient.post<IssueRead>(
    `${issuePath(workspaceId, issueId)}/restore`,
    undefined,
    { parse: IssueReadSchema }
  );
  return response.data;
};

/**
 * Deletes an issue in the trash for good, which only a team admin may do.
 * Its sub-issues lose their parent and its links and history are removed.
 */
export const deleteIssuePermanently = async (
  workspaceId: string,
  issueId: string
): Promise<void> => {
  await apiClient.delete(`${issuePath(workspaceId, issueId)}/permanent`);
};

/** One team's recently deleted issues, the most recently deleted first. */
export const listDeletedIssues = async (
  workspaceId: string,
  teamId: string
): Promise<DeletedIssueListRead> => {
  const response = await apiClient.get<DeletedIssueListRead>(
    `${issuesPath(workspaceId)}/deleted`,
    { query: { team_id: teamId }, parse: DeletedIssueListReadSchema }
  );
  const data = response.data;
  return {
    issues: Array.isArray(data?.issues) ? data.issues : [],
    retention_days: data?.retention_days ?? 30,
  };
};

/**
 * Archives an issue, hiding it from lists and boards. It stays searchable,
 * opens by its key and can be restored. Archiving twice is a no-op.
 */
export const archiveIssue = async (
  workspaceId: string,
  issueId: string
): Promise<IssueRead> => {
  const response = await apiClient.post<IssueRead>(
    `${issuePath(workspaceId, issueId)}/archive`,
    undefined,
    { parse: IssueReadSchema }
  );
  return response.data;
};

/**
 * Moves an issue to another team. It answers the issue under its new key,
 * and the old key keeps resolving to it.
 */
export const moveIssue = async (
  workspaceId: string,
  issueId: string,
  teamId: string
): Promise<IssueRead> => {
  const body: IssueMove = { team_id: teamId };
  const response = await apiClient.post<IssueRead>(
    `${issuePath(workspaceId, issueId)}/move`,
    body,
    { parse: IssueReadSchema }
  );
  return response.data;
};

/**
 * Copies an issue into its own team under a new key. The copy keeps the
 * title with a copy suffix, the description, labels, priority, estimate,
 * parent, project and milestone, and starts unassigned in the default status.
 * With `includeSubIssues` its whole sub-issue tree is copied under it too.
 */
export const duplicateIssue = async (
  workspaceId: string,
  issueId: string,
  includeSubIssues = false
): Promise<IssueRead> => {
  const body: IssueDuplicate = { include_sub_issues: includeSubIssues };
  const response = await apiClient.post<IssueRead>(
    `${issuePath(workspaceId, issueId)}/duplicate`,
    body,
    { parse: IssueReadSchema }
  );
  return response.data;
};

/**
 * Turns an issue into a project on its team: the project takes its title,
 * description, priority, assignee and dates, its sub-issues move into the
 * project, and the issue is linked to the project and closed.
 */
export const convertIssueToProject = async (
  workspaceId: string,
  issueId: string
): Promise<IssueConversionRead> => {
  const response = await apiClient.post<IssueConversionRead>(
    `${issuePath(workspaceId, issueId)}/convert-to-project`,
    undefined,
    { parse: IssueConversionReadSchema }
  );
  return response.data;
};

/** Restores an archived issue to its lists and board. */
export const unarchiveIssue = async (
  workspaceId: string,
  issueId: string
): Promise<IssueRead> => {
  const response = await apiClient.post<IssueRead>(
    `${issuePath(workspaceId, issueId)}/unarchive`,
    undefined,
    { parse: IssueReadSchema }
  );
  return response.data;
};

/** Lists an issue's direct children, which the route orders by creation. */
export const listChildren = async (
  workspaceId: string,
  issueId: string,
  query: { cursor?: string; limit?: number } = {},
  signal?: AbortSignal
): Promise<IssueListRead> => {
  const response = await apiClient.get<IssueListRead>(
    issueChildrenPath(workspaceId, issueId),
    { ...listOptions({ ...query }, signal), parse: IssueListReadSchema }
  );
  return readIssuePage(response.data);
};

/** Lists an issue's links. The route already folds in the inverse direction. */
export const listLinks = async (
  workspaceId: string,
  issueId: string,
  signal?: AbortSignal
): Promise<LinkRead[]> => {
  const response = await apiClient.get<LinkListRead>(
    issueLinksPath(workspaceId, issueId),
    { ...signalOptions(signal), parse: LinkListReadSchema }
  );
  const body = response.data;
  return Array.isArray(body?.links) ? body.links : [];
};

/** Adds a link. The route is idempotent on the same pair and type. */
export const createLink = async (
  workspaceId: string,
  issueId: string,
  body: LinkCreate
): Promise<LinkRead> => {
  const response = await apiClient.post<LinkRead>(
    issueLinksPath(workspaceId, issueId),
    body,
    { parse: LinkReadSchema }
  );
  return response.data;
};

/** Removes a link, which drops the row on both issues. */
export const deleteLink = async (
  workspaceId: string,
  issueId: string,
  linkId: string
): Promise<void> => {
  await apiClient.delete(`${issueLinksPath(workspaceId, issueId)}/${linkId}`);
};

/** Lists an issue's activity, newest first, one cursor page at a time. */
export const listActivity = async (
  workspaceId: string,
  issueId: string,
  query: { cursor?: string; limit?: number } = {},
  signal?: AbortSignal
): Promise<ActivityListRead> => {
  const response = await apiClient.get<ActivityListRead>(
    issueActivityPath(workspaceId, issueId),
    { ...listOptions({ ...query }, signal), parse: ActivityListReadSchema }
  );
  const body = response.data;
  return {
    activity: Array.isArray(body?.activity) ? body.activity : [],
    next_cursor: body?.next_cursor ?? null,
  };
};

/** The route an issue's description versions are read from. */
const descriptionVersionsPath = (
  workspaceId: string,
  issueId: string
): string => `${issuePath(workspaceId, issueId)}/description-versions`;

/** Lists an issue's kept description versions, newest first. */
export const listDescriptionVersions = async (
  workspaceId: string,
  issueId: string,
  signal?: AbortSignal
): Promise<IssueDescriptionVersionRead[]> => {
  const response = await apiClient.get<IssueDescriptionVersionListRead>(
    descriptionVersionsPath(workspaceId, issueId),
    { ...signalOptions(signal), parse: IssueDescriptionVersionListReadSchema }
  );
  return Array.isArray(response.data?.versions) ? response.data.versions : [];
};

/** Makes one earlier description version the issue's current text. */
export const restoreDescriptionVersion = async (
  workspaceId: string,
  issueId: string,
  versionId: string
): Promise<IssueRead> => {
  const response = await apiClient.post<IssueRead>(
    `${descriptionVersionsPath(workspaceId, issueId)}/${versionId}/restore`,
    undefined,
    { parse: IssueReadSchema }
  );
  return response.data;
};

/** An empty page, for a query that is disabled before its ids are known. */
export const emptyPage = emptyIssuePage;

/** An empty activity page, used the same way as {@link emptyPage}. */
export const emptyActivityPage = (): ActivityListRead => ({
  activity: [],
  next_cursor: null,
});

/** Appends a cursor page to the rows already held, keeping their order. */
export const appendIssues = (
  held: IssueRead[],
  page: IssueListRead
): IssueRead[] => {
  const seen = new Set(held.map((issue) => issue.id));
  return [...held, ...page.issues.filter((issue) => !seen.has(issue.id))];
};

/** Appends an activity page to the entries already held. */
export const appendActivity = (
  held: ActivityRead[],
  page: ActivityListRead
): ActivityRead[] => {
  const seen = new Set(held.map((entry) => entry.activity_id));
  return [
    ...held,
    ...page.activity.filter((entry) => !seen.has(entry.activity_id)),
  ];
};

const EXPORT_IGNORED = new Set([
  'sort',
  'cursor',
  'limit',
  'updated_since',
  'subscriber_id',
]);

/**
 * The CSV of every issue the list filters select, following the export's cursor
 * to the end. The export takes the list's filters but keeps its own order, so
 * the list's sort and paging are left out.
 */
export const exportIssuesCsv = async (
  workspaceId: string,
  filters: IssueListFilters,
  signal?: AbortSignal
): Promise<string> => {
  const query: Record<string, QueryValue> = {};
  for (const [key, value] of Object.entries(filters)) {
    if (!EXPORT_IGNORED.has(key) && value !== undefined) {
      query[key] = value as QueryValue;
    }
  }
  const pages: string[] = [];
  let cursor: string | null | undefined = null;
  // eslint-disable-next-line webbpulse-perf/no-full-drain -- export: the CSV holds every issue the filters select (PLAT-759)
  for (;;) {
    const page: Record<string, QueryValue> = cursor
      ? { ...query, cursor }
      : query;
    const response = await apiClient.get<IssueExportRead>(
      issuesExportPath(workspaceId),
      { ...listOptions(page, signal), parse: IssueExportReadSchema }
    );
    pages.push(response.data.csv);
    cursor = response.data.next_cursor;
    if (!cursor) return pages.join('');
  }
};

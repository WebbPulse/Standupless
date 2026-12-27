/**
 * The workspace sync routes a local store bootstraps from and keeps current
 * with: the reference data every issue row resolves against, one team's
 * issues a page at a time, without their descriptions, and the change feed
 * read by per-team cursor. Every answer is parsed against its schema, since
 * what comes back is written to the device as it is.
 */

import type { z } from 'zod';
import apiClient from './client';
import {
  SyncChangesReadSchema,
  SyncIssuePageReadSchema,
  SyncReferenceReadSchema,
} from './schemas.generated';

/** The reference body a local store keeps beside the issues. */
export type SyncReference = z.infer<typeof SyncReferenceReadSchema>;

/** One page of one team's issues, with its next cursor and, last, the team's change feed cursor. */
export type SyncIssuePage = z.infer<typeof SyncIssuePageReadSchema>;

/** One pull of the workspace change feed: each team's changes and cursor, the team set diff, and the reference when it moved. */
export type SyncChanges = z.infer<typeof SyncChangesReadSchema>;

/** What a change pull sends: the cursor held for each team and the reference tag held. */
export interface SyncChangesRequest {
  cursors: Record<string, string>;
  reference_etag?: string;
}

/** Which half of a team's issues a page reads: open work, or completed and cancelled work. */
export type SyncPhase = 'active' | 'closed';

/**
 * The route a workspace's sync reads live under.
 *
 * @param workspaceId - The workspace to read.
 * @returns The route prefix.
 */
export const syncPath = (workspaceId: string): string =>
  `/workspaces/${workspaceId}/sync`;

/**
 * The route a workspace's reference body is read from.
 *
 * @param workspaceId - The workspace to read.
 * @returns The route.
 */
export const syncReferencePath = (workspaceId: string): string =>
  `${syncPath(workspaceId)}/reference`;

/**
 * The route a workspace's issue pages are read from.
 *
 * @param workspaceId - The workspace to read.
 * @returns The route.
 */
export const syncIssuesPath = (workspaceId: string): string =>
  `${syncPath(workspaceId)}/issues`;

/**
 * Reads the teams, statuses, labels, projects, milestones, cycles and members
 * the caller may read.
 *
 * @param workspaceId - The workspace to read.
 * @param signal - Cancels the read.
 * @returns The reference body.
 * @throws ApiError when the server refuses the read.
 */
export const getSyncReference = async (
  workspaceId: string,
  signal?: AbortSignal
): Promise<SyncReference> => {
  const response = await apiClient.get<SyncReference>(
    syncReferencePath(workspaceId),
    {
      parse: SyncReferenceReadSchema,
      ...(signal === undefined ? {} : { signal }),
    }
  );
  return SyncReferenceReadSchema.parse(response.data);
};

/**
 * Reads one page of one team's issues for a bootstrap.
 *
 * @param workspaceId - The workspace to read.
 * @param teamId - The team whose issues to read.
 * @param phase - `active` for open work, `closed` for completed and cancelled work.
 * @param cursor - The previous page's `next_cursor`, or null for the first page.
 * @param signal - Cancels the read.
 * @returns The page.
 * @throws ApiError when the server refuses the read.
 */
export const getSyncIssuePage = async (
  workspaceId: string,
  teamId: string,
  phase: SyncPhase,
  cursor: string | null,
  signal?: AbortSignal
): Promise<SyncIssuePage> => {
  const response = await apiClient.get<SyncIssuePage>(
    syncIssuesPath(workspaceId),
    {
      query: {
        team_id: teamId,
        phase,
        ...(cursor === null ? {} : { cursor }),
      },
      parse: SyncIssuePageReadSchema,
      ...(signal === undefined ? {} : { signal }),
    }
  );
  return SyncIssuePageReadSchema.parse(response.data);
};

/**
 * The route a workspace's change feed is pulled from.
 *
 * @param workspaceId - The workspace to read.
 * @returns The route.
 */
export const syncChangesPath = (workspaceId: string): string =>
  `${syncPath(workspaceId)}/changes`;

/**
 * Pulls what changed in each team since the cursors the store holds.
 *
 * @param workspaceId - The workspace to read.
 * @param request - The cursor per team, and the reference tag held.
 * @param signal - Cancels the read.
 * @returns Each team's changes and next cursor, the team set diff, and the reference when it moved.
 * @throws ApiError when the server refuses the read.
 */
export const pullSyncChanges = async (
  workspaceId: string,
  request: SyncChangesRequest,
  signal?: AbortSignal
): Promise<SyncChanges> => {
  const response = await apiClient.post<SyncChanges>(
    syncChangesPath(workspaceId),
    request,
    {
      parse: SyncChangesReadSchema,
      ...(signal === undefined ? {} : { signal }),
    }
  );
  return SyncChangesReadSchema.parse(response.data);
};

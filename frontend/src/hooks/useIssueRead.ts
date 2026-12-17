/**
 * The issue view's own read of one issue, by its id or its key. An issue just
 * opened from a list paints from the list's row while the read runs, so
 * opening it costs no blocking round trip.
 */

import { useMemo } from 'react';
import {
  usePolledQuery,
  type PolledQueryOptions,
  type PolledQueryResult,
} from '@webbpulse/api-client/react';
import { getIssue, getIssueByKey } from '../api/issues';
import { IssueReadSchema } from '../api/schemas.generated';
import { issueKey } from '../lib/queryKeys';
import { openedIssue } from '../lib/openedIssues';
import type { IssueRead } from '../types/Api';

/** How the view names the issue it reads. */
export type IssueLookup = 'id' | 'key';

/** Options for {@link useIssueRead}. */
export interface IssueReadOptions {
  /** Milliseconds between polls. */
  intervalMs: number;
  /** The auth provider the first read waits on. */
  auth?: PolledQueryOptions['auth'];
}

/**
 * Polls one issue under {@link issueKey}. While the key holds no data, the
 * list row remembered for `issueRef` by `rememberOpenedIssue` stands in as
 * placeholder data, and the read goes out at once to replace it.
 *
 * @param workspaceId - The workspace the issue belongs to; empty disables the read.
 * @param issueRef - The issue's id or key; empty disables the read.
 * @param lookup - Whether `issueRef` is an id or a key.
 * @param options - The poll interval and auth provider.
 * @returns The polled query's result.
 */
export const useIssueRead = (
  workspaceId: string,
  issueRef: string,
  lookup: IssueLookup,
  options: IssueReadOptions
): PolledQueryResult<IssueRead> => {
  const row = useMemo(
    () => openedIssue(workspaceId, issueRef),
    [workspaceId, issueRef]
  );
  return usePolledQuery(
    (context) =>
      lookup === 'id'
        ? getIssue(workspaceId, issueRef, context)
        : getIssueByKey(workspaceId, issueRef, context),
    {
      parse: IssueReadSchema,
      intervalMs: options.intervalMs,
      enabled: workspaceId !== '' && issueRef !== '',
      queryKey: issueKey(workspaceId, issueRef),
      ...(options.auth === undefined ? {} : { auth: options.auth }),
      ...(row === undefined ? {} : { placeholderData: row }),
    }
  );
};

export default useIssueRead;

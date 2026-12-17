/**
 * Starts a team list's or board's first issues read while the team's display
 * defaults are still being read, instead of after them. The read is made for
 * the display the page opens with when the team has no default of its own,
 * with the viewer's remembered display for the preset laid in as the page
 * itself lays it in, under the key the mounted collection reads. A team with
 * no default, the common case, then paints from that read; one whose default
 * names another display reads once more, for that display.
 */

import { useEffect } from 'react';
import type { IssueListFilters } from '../api/issues';
import type { ViewLayout } from '../api/views';
import { parseViewState, viewStateQuery } from '../lib/issueView';
import { claimSecondaryReads } from '../lib/secondaryReads';
import { teamDefaultState } from '../lib/teamDisplay';
import { readScopeDisplay, withScopeDisplay } from '../lib/teamIssueScope';
import { prefetchIssueCollection } from './useIssueCollection';

/** What the first read of a team's issues is made for. */
export interface TeamIssuesFirstRead {
  workspaceId: string;
  /** The collection scope the page mounts its rows under. */
  scopeKey: string;
  /** The fixed part of the query, such as the team and the preset. */
  scope: IssueListFilters;
  layout: ViewLayout;
  /** The URL's search parameters as the page holds them. */
  params: URLSearchParams;
  /** Where the viewer's display for this preset is remembered. */
  displayKey: string;
}

/**
 * The query a team page opens with before its display defaults are known: the
 * built-in display for the layout, the remembered display for the preset when
 * the URL sets none of its own, and whatever the URL sets on top.
 *
 * @param read - The page's workspace, scope, layout, URL and memory key.
 * @returns The list filters and sort the page's collection will read.
 */
export const teamIssuesFirstQuery = (
  read: Omit<TeamIssuesFirstRead, 'workspaceId' | 'scopeKey'>
): IssueListFilters => {
  const params =
    withScopeDisplay(read.params, readScopeDisplay(read.displayKey)) ??
    read.params;
  const base = teamDefaultState(read.layout, null);
  return viewStateQuery(parseViewState(params, base), read.scope);
};

/**
 * Prefetches the team page's first issues read while `read` is given, and
 * claims the secondary-reads gate so the shell's badges wait behind it. Pass
 * null once the display defaults have landed, when the page reads for itself.
 * `scope` should keep its identity between renders, as a memoized value does.
 *
 * @param read - What the first read is for, or null to start nothing.
 */
export const useTeamIssuesPrefetch = (
  read: TeamIssuesFirstRead | null
): void => {
  const workspaceId = read?.workspaceId ?? '';
  const scopeKey = read?.scopeKey ?? '';
  const scope = read?.scope;
  const layout = read?.layout;
  const search = read?.params.toString();
  const displayKey = read?.displayKey;
  useEffect(() => {
    if (
      workspaceId === '' ||
      scope === undefined ||
      layout === undefined ||
      search === undefined ||
      displayKey === undefined
    ) {
      return;
    }
    const query = teamIssuesFirstQuery({
      scope,
      layout,
      params: new URLSearchParams(search),
      displayKey,
    });
    claimSecondaryReads();
    void prefetchIssueCollection(workspaceId, scopeKey, query);
  }, [workspaceId, scopeKey, scope, layout, search, displayKey]);
};

export default useTeamIssuesPrefetch;

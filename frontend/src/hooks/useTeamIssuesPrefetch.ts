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
import {
  parseViewState,
  viewStateQuery,
  type ViewState,
} from '../lib/issueView';
import { withGroupTotals } from '../lib/groupTotals';
import { claimSecondaryReads } from '../lib/secondaryReads';
import {
  pagesByStatusGroup,
  statusGroupPlan,
  viewGroupsByStatus,
} from '../lib/statusGroupLoading';
import { teamDefaultState } from '../lib/teamDisplay';
import { readScopeDisplay, withScopeDisplay } from '../lib/teamIssueScope';
import { prefetchIssueCollection } from './useIssueCollection';
import { prefetchGroupStatuses } from './useGroupStatuses';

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
 * The display a team page opens with before its display defaults are known:
 * the built-in display for the layout, the remembered display for the preset
 * when the URL sets none of its own, and whatever the URL sets on top.
 *
 * @param read - The page's scope, layout, URL and memory key.
 * @returns The view state the page opens with.
 */
const teamIssuesFirstState = (
  read: Omit<TeamIssuesFirstRead, 'workspaceId' | 'scopeKey'>
): ViewState => {
  const params =
    withScopeDisplay(read.params, readScopeDisplay(read.displayKey)) ??
    read.params;
  return parseViewState(params, teamDefaultState(read.layout, null));
};

/**
 * The query a team page opens with before its display defaults are known.
 *
 * @param read - The page's scope, layout, URL and memory key.
 * @returns The list filters and sort the page's collection will read.
 */
export const teamIssuesFirstQuery = (
  read: Omit<TeamIssuesFirstRead, 'workspaceId' | 'scopeKey'>
): IssueListFilters => {
  const state = teamIssuesFirstState(read);
  return withGroupTotals(viewStateQuery(state, read.scope), state);
};

/**
 * Prefetches a team page's first read one status group at a time, as the
 * page will read it: the team's statuses are read first, from the cached team
 * config when it holds them and otherwise from the team's own statuses route,
 * so the issues read does not wait on the slower workspace config.
 *
 * @param workspaceId - The workspace the team belongs to.
 * @param scopeKey - The collection scope the page mounts its rows under.
 * @param teamId - The team whose statuses plan the groups.
 * @param query - The list filters and sort the page will read.
 * @returns A promise that settles once the read has.
 */
const prefetchStatusGroups = async (
  workspaceId: string,
  scopeKey: string,
  teamId: string,
  query: IssueListFilters
): Promise<void> => {
  const statuses = await prefetchGroupStatuses(workspaceId, teamId);
  await prefetchIssueCollection(
    workspaceId,
    scopeKey,
    query,
    statuses.length > 0 ? statusGroupPlan(query, statuses) : null
  );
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
    const state = teamIssuesFirstState({
      scope,
      layout,
      params: new URLSearchParams(search),
      displayKey,
    });
    const query = withGroupTotals(viewStateQuery(state, scope), state);
    claimSecondaryReads();
    const teamId = query.team_id;
    if (
      viewGroupsByStatus(state) &&
      typeof teamId === 'string' &&
      pagesByStatusGroup(query)
    ) {
      prefetchStatusGroups(workspaceId, scopeKey, teamId, query).catch(
        () => undefined
      );
      return;
    }
    void prefetchIssueCollection(workspaceId, scopeKey, query);
  }, [workspaceId, scopeKey, scope, layout, search, displayKey]);
};

export default useTeamIssuesPrefetch;

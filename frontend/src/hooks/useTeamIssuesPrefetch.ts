/**
 * Starts a team list's or board's first issues read while the team's display
 * defaults are still being read, instead of after them. The read is made for
 * the display the page opens with when the team has no default of its own,
 * with the viewer's remembered display for the preset laid in as the page
 * itself lays it in, under the key the mounted collection reads. A team with
 * no default, the common case, then paints from that read; one whose default
 * names another display reads once more, for that display.
 *
 * On a warm load the display defaults come from this device in the same pass
 * as the team and the last rows read, so there is no wait to read beside. The
 * page then holds its issue view back for one task, in which the read goes
 * out for the team's own display, because drawing that view from the rows on
 * the device keeps the main thread busy and nothing it asks for leaves until
 * it is done. Only the first issue view of a page load is held, when a
 * placeholder is already on screen; later ones open at once.
 */

import { useEffect, useState } from 'react';
import type { IssueListFilters } from '../api/issues';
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
import { currentLocalStore } from '../lib/localStore/current';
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
  /** The URL's search parameters as the page holds them. */
  params: URLSearchParams;
  /** Where the viewer's display for this preset is remembered. */
  displayKey: string;
  /**
   * The display the page opens with under the URL's: the team's default once
   * its display defaults are known, the built-in display until then.
   */
  base: ViewState;
}

/** Whether an issue view has been let through since the page loaded. */
let openedThisLoad = false;

/** Forgets that an issue view was let through, as a new page load starts. */
export const resetTeamIssuesOpened = (): void => {
  openedThisLoad = false;
};

/**
 * The display a team page opens with: its base display, the remembered
 * display for the preset when the URL sets none of its own, and whatever the
 * URL sets on top.
 *
 * @param read - The page's scope, URL, memory key and base display.
 * @returns The view state the page opens with.
 */
const teamIssuesFirstState = (
  read: Omit<TeamIssuesFirstRead, 'workspaceId' | 'scopeKey'>
): ViewState => {
  const params =
    withScopeDisplay(read.params, readScopeDisplay(read.displayKey)) ??
    read.params;
  return parseViewState(params, read.base);
};

/**
 * The query a team page opens with.
 *
 * @param read - The page's scope, URL, memory key and base display.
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
 * Prefetches the team page's first issues read, and claims the secondary-reads
 * gate so the shell's badges wait behind it. While the display defaults are
 * still out the read is made beside them. Once they are known, the first issue
 * view of the page load is held back until the read has been sent; a view the
 * local store may answer, and every later view, is not held and reads for
 * itself. `scope` and `base` should keep their identity between renders, as
 * memoized values do.
 *
 * @param read - What the first read is for, or null to start nothing.
 * @param defaultsReady - Whether the display defaults are known, so the page
 *   could mount its issue view.
 * @returns False while the page should hold its issue view back for the read.
 */
export const useTeamIssuesPrefetch = (
  read: TeamIssuesFirstRead | null,
  defaultsReady: boolean
): boolean => {
  const [opened, setOpened] = useState(openedThisLoad);
  const workspaceId = read?.workspaceId ?? '';
  const holding =
    read !== null &&
    defaultsReady &&
    !opened &&
    currentLocalStore(workspaceId) === null;
  const active = read !== null && (!defaultsReady || holding);
  const scopeKey = read?.scopeKey ?? '';
  const scope = read?.scope;
  const base = read?.base;
  const search = read?.params.toString();
  const displayKey = read?.displayKey;
  useEffect(() => {
    if (
      !active ||
      workspaceId === '' ||
      scope === undefined ||
      base === undefined ||
      search === undefined ||
      displayKey === undefined
    ) {
      return;
    }
    const state = teamIssuesFirstState({
      scope,
      base,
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
  }, [active, workspaceId, scopeKey, scope, base, search, displayKey]);
  useEffect(() => {
    if (!holding) return undefined;
    const sent = setTimeout(() => {
      openedThisLoad = true;
      setOpened(true);
    }, 0);
    return () => {
      clearTimeout(sent);
    };
  }, [holding]);
  return !holding;
};

export default useTeamIssuesPrefetch;

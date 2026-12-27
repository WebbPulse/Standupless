/**
 * Starts the reads a team's list or board opens with beside the team list
 * instead of after it. The route names the team by its key prefix, and the
 * page can only ask for the team's statuses and display defaults by id once
 * the list has answered, which put a round trip between the team list and the
 * first issues read. The API takes a key prefix wherever it takes a team id,
 * so on a cold load both reads go out with the list. When the list lands,
 * their answers are handed to the keys the page reads, before the page's own
 * effects run, so the page joins them and nothing is asked for twice.
 */

import { useLayoutEffect, useRef } from 'react';
import { useQueryAuth } from '@webbpulse/auth/react';
import { prefetchPolledQuery } from '@webbpulse/api-client/react';
import { matchPath, useLocation } from 'react-router-dom';
import {
  getDisplayDefaults,
  listStatuses,
  type TeamDisplayDefaultsRead,
} from '../api/teams';
import type { ViewLayout } from '../api/views';
import { parseViewState } from '../lib/issueView';
import { statusesKey } from '../lib/queryKeys';
import { viewGroupsByStatus } from '../lib/statusGroupLoading';
import { teamDefaultState } from '../lib/teamDisplay';
import type { StatusRead } from '../types/Api';
import { useTeams } from './useTeams';

/** The shape of a team key prefix, which no other path segment is sent as. */
const KEY_PREFIX = /^[A-Za-z][A-Za-z0-9]*$/;

/** A team list or board route: the team it names and how it lays issues out. */
interface TeamIssuesRoute {
  keyPrefix: string;
  layout: ViewLayout;
}

/** The reads started for one route, held until the team list lands. */
interface EarlyReads {
  workspaceId: string;
  keyPrefix: string;
  defaults: Promise<TeamDisplayDefaultsRead>;
  /** Absent when the page does not group by status, so reads no statuses. */
  statuses: Promise<StatusRead[]> | undefined;
}

/**
 * The team list or board a path opens.
 *
 * @param pathname - The current path.
 * @returns The team's key prefix and the layout, or null on any other page.
 */
const teamIssuesRoute = (pathname: string): TeamIssuesRoute | null => {
  const list = matchPath('/w/:slug/team/:keyPrefix', pathname);
  const board = matchPath('/w/:slug/team/:keyPrefix/board', pathname);
  const keyPrefix = (list ?? board)?.params.keyPrefix;
  if (keyPrefix === undefined || !KEY_PREFIX.test(keyPrefix)) return null;
  return { keyPrefix, layout: board === null ? 'list' : 'board' };
};

/**
 * Keeps a read that fails before anything waits on it from being reported as
 * an unhandled rejection. Whoever does wait still sees the failure.
 *
 * @param read - The read to hold.
 * @returns The same read.
 */
const held = <T>(read: Promise<T>): Promise<T> => {
  read.catch(() => undefined);
  return read;
};

/**
 * Puts the early answers under the keys the page reads by team id. A read
 * that failed is made again by id, so the page sees what it would have seen
 * without the early start.
 *
 * @param early - The reads started for the route.
 * @param teamId - The id the route's key prefix turned out to name.
 */
const handOver = (early: EarlyReads, teamId: string): void => {
  const { workspaceId, defaults, statuses } = early;
  void prefetchPolledQuery(
    ['team-display-defaults', workspaceId, teamId],
    ({ signal }) =>
      defaults.catch(() => getDisplayDefaults(workspaceId, teamId, signal))
  );
  if (statuses === undefined) return;
  void prefetchPolledQuery(statusesKey(teamId), ({ signal }) =>
    statuses.catch(() => listStatuses(workspaceId, teamId, signal))
  );
};

/**
 * Starts the current team list's or board's statuses and display defaults
 * while the workspace's team list is still being read. Does nothing on other
 * pages, or once the team list is held.
 */
export const useTeamRouteReads = (): void => {
  const { data: teams, workspaceId } = useTeams();
  const auth = useQueryAuth();
  const { pathname, search } = useLocation();
  const earlyRef = useRef<EarlyReads | null>(null);

  useLayoutEffect(() => {
    if (workspaceId === '') return;
    const early = earlyRef.current;
    if (teams !== null) {
      earlyRef.current = null;
      if (early?.workspaceId !== workspaceId) return;
      const team = teams.find((row) => row.key_prefix === early.keyPrefix);
      if (team !== undefined) handOver(early, team.id);
      return;
    }
    const route = teamIssuesRoute(pathname);
    if (
      route === null ||
      (early?.workspaceId === workspaceId &&
        early.keyPrefix === route.keyPrefix)
    ) {
      return;
    }
    const { keyPrefix, layout } = route;
    const byStatus = viewGroupsByStatus(
      parseViewState(
        new URLSearchParams(search),
        teamDefaultState(layout, null)
      )
    );
    const signedIn = auth.waitForToken();
    earlyRef.current = {
      workspaceId,
      keyPrefix,
      defaults: held(
        signedIn.then(() => getDisplayDefaults(workspaceId, keyPrefix))
      ),
      statuses: byStatus
        ? held(signedIn.then(() => listStatuses(workspaceId, keyPrefix)))
        : undefined,
    };
  }, [workspaceId, teams, pathname, search, auth]);
};

export default useTeamRouteReads;

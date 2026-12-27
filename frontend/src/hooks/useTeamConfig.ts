/**
 * Every team's statuses, labels, members and cycles from one workspace
 * request, for the hooks that used to read each list of each team in turn.
 * Every caller shares the one query key, so a page holding several of these
 * hooks still sends one request a poll.
 *
 * Writes across the application still invalidate the per-team keys, such as
 * a team's statuses after a settings change or its cycles after a realtime
 * notice. While a caller is mounted, each named team's keys are forwarded to
 * the workspace key, so those writes refresh this read too.
 */

import { useEffect, useMemo } from 'react';
import { useQueryAuth } from '@webbpulse/auth/react';
import {
  getPolledQueryData,
  invalidateQueries,
  prefetchPolledQuery,
  subscribeToRefetch,
  usePolledQuery,
} from '@webbpulse/api-client/react';
import { z } from 'zod';
import { listTeamConfigs } from '../api/teams';
import { TeamConfigReadSchema } from '../api/schemas.generated';
import {
  cyclesKey,
  labelsKey,
  statusesKey,
  teamConfigKey,
  teamMembersKey,
} from '../lib/queryKeys';
import { useReadState } from './useReadState';
import { useSharedValue } from './useSharedValue';
import type { ReadState } from '../lib/readState';
import type { TeamConfigRead } from '../types/Api';

/** The name a failed config read is reported under. */
export const TEAM_CONFIG_READ = 'teams-config';

/** How often the config is re-read when the caller names no interval. */
const POLL_MS = 60000;

/** Checks the polled team config list. */
const TeamConfigReadArraySchema = z.array(TeamConfigReadSchema);

/**
 * Reads every team's config into the shared cache under the key
 * {@link useTeamConfig} reads, unless the cache already holds a fresh one,
 * so a page can plan its first reads before its hooks mount.
 *
 * @param workspaceId - The workspace whose teams to read.
 * @returns Every team's config, or undefined when the read failed.
 */
export const prefetchTeamConfig = async (
  workspaceId: string
): Promise<TeamConfigRead[] | undefined> => {
  const key = teamConfigKey(workspaceId);
  await prefetchPolledQuery(key, ({ signal }) =>
    listTeamConfigs(workspaceId, signal)
  );
  return getPolledQueryData(key, TeamConfigReadArraySchema);
};

/** How a caller reads the config. */
export interface TeamConfigOptions {
  /** Reads nothing while false. Defaults to true. */
  enabled?: boolean;
  /** How often the caller wants the config re-read. */
  intervalMs?: number;
}

/** What {@link useTeamConfig} hands back. */
export interface TeamConfigState {
  /** The named teams' config in the order named, each team the caller finds once. */
  teams: TeamConfigRead[];
  /** True until the config is known, cached or read. */
  isLoading: boolean;
  /**
   * Pending until the config is known, an error when its read failed with
   * nothing held, ready once it is held. A failure is reported once.
   */
  read: ReadState;
}

/**
 * Forwards an invalidation of any of the named teams' per-team keys to the
 * workspace key, for as long as the calling component is mounted.
 *
 * @param workspaceId - The workspace the teams belong to.
 * @param idsJson - The named team ids, comma joined, so the effect reruns only when they change.
 * @param enabled - Forwards nothing while false.
 */
const useForwardedTeamKeys = (
  workspaceId: string,
  idsJson: string,
  enabled: boolean
): void => {
  useEffect(() => {
    if (!enabled || idsJson === '') return undefined;
    const refetch = (): void => invalidateQueries([teamConfigKey(workspaceId)]);
    const releases = idsJson
      .split(',')
      .flatMap((teamId) => [
        statusesKey(teamId),
        labelsKey(teamId),
        teamMembersKey(teamId),
        cyclesKey(workspaceId, teamId, ''),
      ])
      .map((key) => subscribeToRefetch(key, refetch));
    return () => {
      for (const release of releases) release();
    };
  }, [workspaceId, idsJson, enabled]);
};

/**
 * Reads the config of the named teams from the one workspace request. An
 * empty workspace or team list reads nothing, so a caller can mount this
 * before it knows its teams.
 *
 * @param workspaceId - The workspace to read.
 * @param teamIds - The teams the caller needs, in the order it wants them.
 * @param options - Whether to read, and how often.
 * @returns The named teams' config, whether it is still loading, and its read state.
 */
export const useTeamConfig = (
  workspaceId: string,
  teamIds: readonly string[],
  options: TeamConfigOptions = {}
): TeamConfigState => {
  const auth = useQueryAuth();
  const idsJson = [...new Set(teamIds)].join(',');
  const enabled =
    options.enabled !== false && workspaceId !== '' && idsJson !== '';
  const queryKey = useMemo(() => teamConfigKey(workspaceId), [workspaceId]);

  const result = usePolledQuery(
    (context) => listTeamConfigs(workspaceId, context),
    {
      parse: TeamConfigReadArraySchema,
      intervalMs: options.intervalMs ?? POLL_MS,
      enabled,
      queryKey,
      auth,
    }
  );
  useForwardedTeamKeys(workspaceId, idsJson, enabled);

  const all = useSharedValue(result.data);
  const teams = useMemo((): TeamConfigRead[] => {
    if (all === null || idsJson === '') return [];
    const byTeam = new Map(all.map((team) => [team.team_id, team] as const));
    return idsJson.split(',').flatMap((teamId) => {
      const team = byTeam.get(teamId);
      return team === undefined ? [] : [team];
    });
  }, [all, idsJson]);

  const read = useReadState(TEAM_CONFIG_READ, {
    hasData:
      result.data !== null ||
      (options.enabled !== false && workspaceId !== '' && idsJson === ''),
    error: enabled ? result.error : null,
    refetch: result.refetch,
  });

  return { teams, isLoading: enabled && result.isLoading, read };
};

export default useTeamConfig;

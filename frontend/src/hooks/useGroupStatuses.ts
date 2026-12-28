/**
 * The statuses a list of one team grouped by status plans its group reads
 * with. The workspace's team config carries them, but on a large workspace it
 * answers seconds after the team's own statuses route, so a list whose config
 * is not yet held plans from that route instead and starts its issues read
 * without waiting on the config. Both answer the team's shown statuses in the
 * same order, so the plan, and the groups drawn from it, are the same either
 * way.
 */

import { useQueryAuth } from '@webbpulse/auth/react';
import {
  getPolledQueryData,
  prefetchPolledQuery,
  usePolledQuery,
} from '@webbpulse/api-client/react';
import { z } from 'zod';
import { StatusReadArraySchema } from '../api/derivedSchemas';
import { TeamConfigReadSchema } from '../api/schemas.generated';
import { listStatuses } from '../api/teams';
import type { PlannedStatus } from '../lib/statusGroupLoading';
import { statusesKey, teamConfigKey } from '../lib/queryKeys';
import type { StatusRead } from '../types/Api';
import { prefetchTeamConfig } from './useTeamConfig';

/** How often the team's own statuses are re-read while the config is still out. */
const POLL_MS = 60000;

/** Checks the cached team config list. */
const TeamConfigReadArraySchema = z.array(TeamConfigReadSchema);

/**
 * The statuses to plan with: the config's when it holds any for the team,
 * otherwise the team's own statuses read.
 *
 * @param fromConfig - The team's statuses as the team config holds them.
 * @param fromTeam - The team's statuses from its own route, if read.
 * @returns The statuses to plan the groups with, empty while neither is known.
 */
export const planningStatuses = <T extends PlannedStatus>(
  fromConfig: readonly T[],
  fromTeam: readonly T[] | null | undefined
): readonly T[] => (fromConfig.length > 0 ? fromConfig : (fromTeam ?? []));

/**
 * Reads a team's statuses for planning its group reads, before the page's
 * hooks mount. The cached config answers when it holds the team; otherwise
 * the team's own statuses route is read under the key its other readers
 * share, while the config read is started beside it rather than ahead of it.
 *
 * @param workspaceId - The workspace the team belongs to.
 * @param teamId - The team whose statuses plan the groups.
 * @returns The team's statuses, empty when neither read answered any.
 */
export const prefetchGroupStatuses = async (
  workspaceId: string,
  teamId: string
): Promise<readonly PlannedStatus[]> => {
  const held =
    getPolledQueryData(
      teamConfigKey(workspaceId),
      TeamConfigReadArraySchema
    )?.find((config) => config.team_id === teamId)?.statuses ?? [];
  if (held.length > 0) return held;
  prefetchTeamConfig(workspaceId).catch(() => undefined);
  const key = statusesKey(teamId);
  await prefetchPolledQuery(key, ({ signal }) =>
    listStatuses(workspaceId, teamId, signal)
  );
  return getPolledQueryData(key, StatusReadArraySchema) ?? [];
};

/**
 * The statuses a list of one team grouped by status plans its group reads
 * with. While the team config holds none for the team, the team's own
 * statuses route is read; once the config holds them, they are used and the
 * team's own read stops.
 *
 * @param workspaceId - The workspace the team belongs to.
 * @param teamId - The team whose statuses plan the groups, or undefined when
 *   the list does not read by status group.
 * @param fromConfig - The team's statuses as the team config holds them.
 * @returns The statuses to plan with, empty while neither read has answered.
 */
export const useGroupStatuses = (
  workspaceId: string,
  teamId: string | undefined,
  fromConfig: readonly StatusRead[]
): readonly StatusRead[] => {
  const auth = useQueryAuth();
  const id = teamId ?? '';
  const { data } = usePolledQuery(
    (context) => listStatuses(workspaceId, id, context),
    {
      parse: StatusReadArraySchema,
      intervalMs: POLL_MS,
      enabled: workspaceId !== '' && id !== '' && fromConfig.length === 0,
      queryKey: statusesKey(id),
      auth,
    }
  );
  return planningStatuses(fromConfig, teamId === undefined ? null : data);
};

export default useGroupStatuses;

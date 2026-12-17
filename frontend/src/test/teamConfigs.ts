/**
 * Builds the workspace team config read from per-team test doubles, so a
 * suite that stubs each team's statuses, labels and members answers the one
 * request the hooks now make with the same lists.
 */

import type {
  CycleRead,
  LabelRead,
  StatusRead,
  TeamConfigRead,
  TeamMemberRead,
} from '../types/Api';

/** The per-team reads a suite stubs; any left out answer an empty list. */
export interface TeamConfigReaders {
  statuses?: (teamId: string) => Promise<StatusRead[]>;
  labels?: (teamId: string) => Promise<LabelRead[]>;
  members?: (teamId: string) => Promise<TeamMemberRead[]>;
  cycles?: (teamId: string) => Promise<CycleRead[]>;
}

/** Answers an empty list for a team. */
const none = <T>(): Promise<T[]> => Promise.resolve([]);

/**
 * The config of each named team, read through the suite's per-team stubs.
 *
 * @param teamIds - The teams the workspace answers for.
 * @param readers - The suite's per-team stubs.
 * @returns One config per team, in the order named.
 */
export const teamConfigsFrom = (
  teamIds: readonly string[],
  readers: TeamConfigReaders
): Promise<TeamConfigRead[]> =>
  Promise.all(
    teamIds.map(async (teamId) => ({
      team_id: teamId,
      statuses: await (readers.statuses ?? none<StatusRead>)(teamId),
      labels: await (readers.labels ?? none<LabelRead>)(teamId),
      members: await (readers.members ?? none<TeamMemberRead>)(teamId),
      cycles: await (readers.cycles ?? none<CycleRead>)(teamId),
    }))
  );

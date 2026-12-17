/**
 * The statuses, labels and people of several teams at once, for a project or
 * cycle page whose issues can come from any of its teams. They come from the
 * one workspace team config read, so the page sends one request however many
 * teams it spans.
 */

import { useMemo } from 'react';
import { useTeamConfig } from './useTeamConfig';
import type { Assignable } from '../lib/issuePeople';
import { withGroupNames } from '../lib/labelGroups';
import type { ScopedLabel, ScopedStatus } from '../lib/issueView';

/** The merged lists, empty until each read lands. */
export interface PlanningTeamLists {
  /** Each team's statuses tagged with it, so a workspace status resolves to the issue's own team copy. */
  statuses: ScopedStatus[];
  /** Each team's labels tagged with it, for the same reason. */
  labels: ScopedLabel[];
  people: Assignable[];
}

/** Which lists a caller needs. Each defaults to read. */
export interface PlanningTeamNeeds {
  statuses?: boolean;
  labels?: boolean;
  people?: boolean;
}

/** Drops a repeated row, keeping the first, by the key the caller names. */
const unique = <T>(rows: T[], key: (row: T) => string): T[] => {
  const seen = new Set<string>();
  return rows.filter((row) => {
    const id = key(row);
    if (seen.has(id)) return false;
    seen.add(id);
    return true;
  });
};

/**
 * Reads and merges the lists of every named team. An empty team list reads
 * nothing, so a page can mount this before it knows the teams, and a caller
 * that needs none of the lists reads nothing either.
 */
export const usePlanningTeamLists = (
  workspaceId: string,
  teamIds: string[],
  needs: PlanningTeamNeeds = {}
): PlanningTeamLists => {
  const ids = useMemo(() => [...new Set(teamIds)].sort(), [teamIds]);
  const wantsStatuses = needs.statuses !== false;
  const wantsLabels = needs.labels !== false;
  const wantsPeople = needs.people !== false;
  const { teams } = useTeamConfig(workspaceId, ids, {
    enabled: wantsStatuses || wantsLabels || wantsPeople,
  });

  return useMemo(
    () => ({
      statuses: wantsStatuses
        ? teams.flatMap((team) =>
            team.statuses.map((status) => ({
              ...status,
              team_id: team.team_id,
            }))
          )
        : [],
      labels: wantsLabels
        ? teams.flatMap((team) =>
            withGroupNames(team.labels).map((label) => ({
              ...label,
              team_id: team.team_id,
            }))
          )
        : [],
      people: wantsPeople
        ? unique(
            teams.flatMap((team) => team.members),
            (person) => person.user_id
          )
        : [],
    }),
    [teams, wantsStatuses, wantsLabels, wantsPeople]
  );
};

export default usePlanningTeamLists;

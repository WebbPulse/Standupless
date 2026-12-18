/**
 * The lists a team's property pickers choose from. Statuses, labels, people
 * and cycles come from the shared workspace team config read, which a write
 * invalidating the team's statuses, labels, members or cycles refreshes too. The issue surfaces that are not
 * handed their lists, the peek pane and the new issue dialog after a team
 * switch, read them through here rather than each repeating six queries.
 */

import { useCallback, useMemo } from 'react';
import { useQueryAuth } from '@webbpulse/auth/react';
import { invalidateQueries, usePolledQuery } from '@webbpulse/api-client/react';
import { listIssues } from '../api/issues';
import { listProjects } from '../api/planning';
import { createLabel as createTeamLabel } from '../api/teams';
import { errorMessage } from '../lib/errors';
import type { Assignable } from '../lib/issuePeople';
import { labelColorFor } from '../lib/propertyOptions';
import { labelsKey, parentsKey, projectsKey } from '../lib/queryKeys';
import { showErrorToast } from '../lib/toast';
import type {
  CycleRead,
  IssueRead,
  LabelRead,
  ProjectRead,
  StatusRead,
} from '../types/Api';
import { LOOKUP_POLL_MS } from '../lib/polling';
import {
  IssueListReadSchema,
  ProjectListReadSchema,
} from '../api/schemas.generated';
import type { ReadState } from '../lib/readState';
import { useTeamConfig } from './useTeamConfig';

/** How often the lists are re-read. */
const POLL_MS = 60000;

/** How many candidate parents the parent picker offers. */
export const PARENT_LIMIT = 100;

/** Which of the heavier lists a caller needs. */
export interface TeamOptionsNeeds {
  /** Reads cycles and projects. */
  planning?: boolean;
  /** Reads the candidate parents. */
  parents?: boolean;
}

/** The lists a team's pickers offer, empty until each read lands. */
export interface TeamOptions {
  statuses: StatusRead[];
  labels: LabelRead[];
  people: Assignable[];
  cycles: CycleRead[];
  projects: ProjectRead[];
  /** Issues in the team, by key, for the parent picker to narrow. */
  parents: IssueRead[];
  /** Creates a label in the team and refreshes the label list. */
  createLabel: (name: string) => Promise<LabelRead | null>;
  /**
   * The state of the team config read behind statuses, labels, people and
   * cycles. Until it is ready those lists are empty because they are unknown,
   * not because the team has none.
   */
  read: ReadState;
}

/**
 * Reads the lists one team's pickers offer. An empty team id reads nothing,
 * so a caller can mount this before it knows the team.
 */
export const useTeamOptions = (
  workspaceId: string,
  teamId: string,
  needs: TeamOptionsNeeds = {}
): TeamOptions => {
  const auth = useQueryAuth();
  const enabled = workspaceId !== '' && teamId !== '';

  const teamIds = useMemo(() => (teamId === '' ? [] : [teamId]), [teamId]);
  const { teams, read } = useTeamConfig(workspaceId, teamIds, {
    enabled,
    intervalMs: LOOKUP_POLL_MS,
  });
  const config = teams[0];

  const { data: projects } = usePolledQuery(
    ({ signal }) => listProjects(workspaceId, { team_id: teamId }, signal),
    {
      parse: ProjectListReadSchema,
      intervalMs: POLL_MS,
      enabled: enabled && needs.planning === true,
      queryKey: projectsKey(workspaceId, teamId, ''),
      auth,
    }
  );

  const { data: parents } = usePolledQuery(
    ({ signal }) =>
      listIssues(
        workspaceId,
        { team_id: teamId, sort: 'key_asc', limit: PARENT_LIMIT },
        signal
      ),
    {
      parse: IssueListReadSchema,
      intervalMs: POLL_MS,
      enabled: enabled && needs.parents === true,
      queryKey: parentsKey(teamId),
      auth,
    }
  );

  const createLabel = useCallback(
    (name: string): Promise<LabelRead | null> =>
      createTeamLabel(workspaceId, teamId, {
        name,
        color: labelColorFor(name),
      }).then(
        (label) => {
          invalidateQueries(labelsKey(teamId));
          return label;
        },
        (error: unknown) => {
          showErrorToast(errorMessage(error, 'Could not create that label.'));
          return null;
        }
      ),
    [workspaceId, teamId]
  );

  return {
    statuses: config?.statuses ?? [],
    labels: config?.labels ?? [],
    people: config?.members ?? [],
    cycles: needs.planning === true ? (config?.cycles ?? []) : [],
    projects: projects?.projects ?? [],
    parents: parents?.issues ?? [],
    createLabel,
    read,
  };
};

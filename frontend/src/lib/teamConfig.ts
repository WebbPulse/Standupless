/**
 * The workspace team config body and the full per-team lists every page reads
 * from it. Asked with `share_workspace_rows`, the route answers the workspace
 * statuses and labels once and each team only with how its lists differ from
 * them; this rebuilds each team's lists as its own statuses and labels routes
 * answer them.
 */

import { z } from 'zod';
import {
  LabelReadSchema,
  StatusReadSchema,
  SharedTeamConfigListReadSchema,
  SharedTeamConfigReadSchema,
  TeamConfigReadSchema,
} from '../api/schemas.generated';
import type {
  LabelRead,
  StatusRead,
  TeamConfigListRead,
  TeamConfigRead,
} from '../types/Api';

/**
 * Checks the route's body. The workspace lists and each team's hidden ids
 * default to empty, so the full body, from a backend that does not yet know
 * `share_workspace_rows`, reads the same.
 */
export const TeamConfigBodySchema = SharedTeamConfigListReadSchema.extend({
  teams: z.array(
    SharedTeamConfigReadSchema.extend({
      hidden_label_ids: z.array(z.string()).default([]),
      hidden_status_ids: z.array(z.string()).default([]),
    })
  ),
  workspace_labels: z.array(LabelReadSchema).default([]),
  workspace_statuses: z.array(StatusReadSchema).default([]),
});

/** Checks one team's rebuilt config, as the shared cache holds it. */
export const TeamConfigSchema = TeamConfigReadSchema;

/** Checks the rebuilt configs of every team, as the shared cache holds them. */
export const TeamConfigArraySchema = z.array(TeamConfigSchema);

/**
 * Orders two strings by code unit, as the backend's sort orders them.
 *
 * @param left - The first string.
 * @param right - The second string.
 * @returns A negative number, zero or a positive number.
 */
const byCodeUnit = (left: string, right: string): number => {
  if (left < right) return -1;
  return left > right ? 1 : 0;
};

/**
 * Orders statuses as a team's statuses route answers them: by position, then
 * name, then id.
 *
 * @param left - The first status.
 * @param right - The second status.
 * @returns A negative number, zero or a positive number.
 */
const statusOrder = (left: StatusRead, right: StatusRead): number =>
  left.position - right.position ||
  byCodeUnit(left.name, right.name) ||
  byCodeUnit(left.id, right.id);

/**
 * Orders labels as a team's labels route answers them: by lowercased name,
 * then id.
 *
 * @param left - The first label.
 * @param right - The second label.
 * @returns A negative number, zero or a positive number.
 */
const labelOrder = (left: LabelRead, right: LabelRead): number =>
  byCodeUnit(left.name.toLowerCase(), right.name.toLowerCase()) ||
  byCodeUnit(left.id, right.id);

/**
 * One team's rows: the workspace rows it does not hide, with its own rows
 * added or put in place of the workspace row of the same id.
 *
 * @param shared - The workspace rows.
 * @param hidden - The ids of the workspace rows the team does not show.
 * @param own - The team's rows that differ from the workspace's.
 * @returns The team's rows, unordered.
 */
const merged = <Row extends { id: string }>(
  shared: readonly Row[],
  hidden: readonly string[],
  own: readonly Row[]
): Row[] => {
  const hiddenIds = new Set(hidden);
  const rows = new Map<string, Row>();
  for (const row of shared) {
    if (!hiddenIds.has(row.id)) rows.set(row.id, row);
  }
  for (const row of own) rows.set(row.id, row);
  return [...rows.values()];
};

/**
 * Every team's config with its full statuses and labels, each list in the
 * order the team's own route answers it.
 *
 * @param body - The route's body.
 * @returns One config per team, in the body's order.
 */
export const expandTeamConfigs = (body: TeamConfigListRead): TeamConfigRead[] =>
  body.teams.map((team) => ({
    team_id: team.team_id,
    statuses: merged(
      body.workspace_statuses,
      team.hidden_status_ids,
      team.statuses
    ).sort(statusOrder),
    labels: merged(
      body.workspace_labels,
      team.hidden_label_ids,
      team.labels
    ).sort(labelOrder),
    members: team.members,
    cycles: team.cycles,
  }));

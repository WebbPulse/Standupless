/**
 * What a member's activity rows need to read as sentences: the statuses,
 * people, labels, projects and cycles of the teams they touched, and the one
 * phrase each row leads with. Shared by the member feed and the My issues
 * Activity list, so both word an action the same.
 */

import { useMemo } from 'react';
import { describeActivity, type ActivityContext } from '../lib/activityDisplay';
import type { MemberActivityRead } from '../types/Api';
import { useIssueContext } from './useIssueContext';
import { useProjectsById, withProjects } from './useProjectLookup';

/** The action a row records, such as "commented" or "changed the status". */
export const memberAction = (
  row: MemberActivityRead,
  context: ActivityContext
): string =>
  row.type === 'comment' || row.activity === null || row.activity === undefined
    ? 'commented'
    : describeActivity(row.activity, context).text;

/**
 * The projects the rows' project changes name, from and to, so a change to a
 * project beyond the first page still reads with its name.
 *
 * @param rows - The activity rows.
 * @returns Each project id a project change names.
 */
export const activityProjectIds = (
  rows: readonly MemberActivityRead[]
): string[] =>
  rows.flatMap((row) =>
    row.activity?.field === 'project_id'
      ? [row.activity.from, row.activity.to].filter(
          (value): value is string => typeof value === 'string' && value !== ''
        )
      : []
  );

/** The lists the rows' teams resolve names from, read once per set of teams. */
export const useMemberActivityContext = (
  workspaceId: string,
  rows: readonly MemberActivityRead[]
): ActivityContext => {
  const teamIds = useMemo(
    () => [...new Set(rows.map((row) => row.team_id))],
    [rows]
  );
  const { context: lists } = useIssueContext(workspaceId, teamIds);
  const namedProjects = useMemo(() => activityProjectIds(rows), [rows]);
  const found = useProjectsById(workspaceId, namedProjects, lists.projects);
  return useMemo<ActivityContext>(
    () => ({
      statuses: lists.statuses,
      people: lists.people,
      labels: lists.labels.map((label) => ({ id: label.id, name: label.name })),
      issues: rows.map((row) => ({ id: row.issue_id, key: row.issue_key })),
      projects: withProjects(lists.projects, found).map((project) => ({
        id: project.project_id,
        name: project.name,
      })),
      cycles: lists.cycles.map((cycle) => ({
        id: cycle.cycle_id,
        name: cycle.name,
      })),
    }),
    [lists, rows, found]
  );
};

export default useMemberActivityContext;

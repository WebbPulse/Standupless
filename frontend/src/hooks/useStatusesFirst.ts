/**
 * The lists of an issue view, with one team's statuses filled in from that
 * team's own statuses read while the workspace's team config is still out. A
 * list grouped by status needs only those statuses to place its rows, and on
 * a large workspace the config answers seconds after them, so the rows are
 * drawn first and their labels, people and cycles fill in once it lands.
 */

import { useCallback, useMemo } from 'react';
import type { IssueContext } from '../lib/issueView';
import type { StatusRead } from '../types/Api';
import type { IssueContextState } from './useIssueContext';

/**
 * Fills one team's statuses into an issue view's lists until the team config
 * is held. Once it is, or while no statuses are known, the lists are handed
 * back as they came.
 *
 * @param lists - The view's lists, as the team config read answers them.
 * @param teamId - The one team the list draws by status, or undefined when
 *   its rows need more than statuses to be placed.
 * @param statuses - The team's statuses from its own route, empty while unread.
 * @returns The lists, with `statusesOnly` set while the statuses stand alone.
 */
export const useStatusesFirst = (
  lists: IssueContextState,
  teamId: string | undefined,
  statuses: readonly StatusRead[]
): IssueContextState => {
  const { context, forTeam } = lists;
  const standsIn =
    teamId !== undefined &&
    statuses.length > 0 &&
    lists.read.status !== 'ready';
  const scoped = useMemo(
    () =>
      standsIn
        ? statuses.map((status) => ({ ...status, team_id: teamId }))
        : null,
    [standsIn, statuses, teamId]
  );
  const filled = useMemo(
    (): IssueContext =>
      scoped === null ? context : { ...context, statuses: scoped },
    [context, scoped]
  );
  const filledForTeam = useCallback(
    (id: string): IssueContext =>
      scoped !== null && id === teamId ? filled : forTeam(id),
    [filled, forTeam, scoped, teamId]
  );
  return useMemo(
    () =>
      scoped === null
        ? lists
        : {
            ...lists,
            context: filled,
            forTeam: filledForTeam,
            statusesOnly: true,
          },
    [filled, filledForTeam, lists, scoped]
  );
};

export default useStatusesFirst;

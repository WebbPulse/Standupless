/**
 * Rolling a parent team's cycles up with its sub-teams'. A sub-team runs on
 * its parent's cycle schedule, so the sub-team's cycle with the same start
 * and end dates is the same time box, and the parent's cycle pages count its
 * issues too. Sub-team cycles with no matching parent cycle stay on the
 * sub-team's own pages.
 */

import { listCycles } from '../api/planning';
import type {
  CarryOver,
  CycleHistoryPoint,
  CycleListRead,
  CycleRead,
  RollupCounts,
} from '../types/Api';

/** How many cycles one page of a cycle list asks for, the most the route allows. */
export const CYCLE_PAGE_SIZE = 100;

/**
 * One page of a team's cycles, newest first, with its visible sub-teams'
 * rolled in when `rollUp` is set. The route keeps every cycle of one start
 * date on the same page, so a page rolls up on its own, and the newest page
 * paints after one request however long the team's history runs.
 *
 * @param workspaceId - The workspace the team is in.
 * @param teamId - The team whose cycles are read.
 * @param rollUp - Whether to roll in the sub-teams' cycles.
 * @param cursor - The cursor of the page before, or undefined for the newest.
 * @param signal - Aborts the read.
 * @returns The page's cycles, newest first, and the cursor to older ones.
 */
export const readCyclePage = (
  workspaceId: string,
  teamId: string,
  rollUp: boolean,
  cursor: string | undefined,
  signal?: AbortSignal
): Promise<CycleListRead> =>
  listCycles(
    workspaceId,
    {
      team_id: teamId,
      order: 'desc',
      limit: CYCLE_PAGE_SIZE,
      ...(rollUp ? { include_sub_teams: true } : {}),
      ...(cursor === undefined ? {} : { cursor }),
    },
    signal
  );

/**
 * The cycles of a team and its visible sub-teams that cover exactly `cycle`'s
 * days, which hold the sub-teams' share of it, from one filtered request.
 *
 * @param workspaceId - The workspace the team is in.
 * @param teamId - The parent team.
 * @param cycle - The parent's cycle whose days are matched.
 * @param signal - Aborts the read.
 * @returns Every cycle on those days, the parent's own included.
 */
export const readMatchingCycles = async (
  workspaceId: string,
  teamId: string,
  cycle: Pick<CycleRead, 'start_date' | 'end_date'>,
  signal?: AbortSignal
): Promise<CycleRead[]> => {
  const page = await listCycles(
    workspaceId,
    {
      team_id: teamId,
      include_sub_teams: true,
      start_date: cycle.start_date,
      end_date: cycle.end_date,
      limit: CYCLE_PAGE_SIZE,
    },
    signal
  );
  return page.cycles;
};

/** Whether two cycles cover the same days. */
const sameDates = (left: CycleRead, right: CycleRead): boolean =>
  left.start_date === right.start_date && left.end_date === right.end_date;

/**
 * The cycles in `rows` of the teams in `subTeamIds` that share `cycle`'s
 * dates, which are the sub-teams' share of it.
 */
export const matchingCycles = (
  cycle: CycleRead,
  rows: CycleRead[],
  subTeamIds: string[]
): CycleRead[] =>
  rows.filter(
    (row) =>
      row.cycle_id !== cycle.cycle_id &&
      subTeamIds.includes(row.team_id) &&
      sameDates(row, cycle)
  );

/** Two sets of rollup buckets added together. */
const addCounts = (left: RollupCounts, right: RollupCounts): RollupCounts => ({
  todo: left.todo + right.todo,
  in_progress: left.in_progress + right.in_progress,
  done: left.done + right.done,
  cancelled: left.cancelled + right.cancelled,
  total: left.total + right.total,
});

/** Two optional sets of buckets added, absent only when both are. */
const addOptional = (
  left: RollupCounts | undefined,
  right: RollupCounts | undefined
): RollupCounts | undefined => {
  if (left === undefined) return right;
  if (right === undefined) return left;
  return addCounts(left, right);
};

/** Two carry-overs added, keeping only the totals the page reads. */
const addCarry = (
  left: CarryOver | undefined,
  right: CarryOver | undefined
): CarryOver | undefined => {
  if (left === undefined) return right;
  if (right === undefined) return left;
  return {
    carried_in: left.carried_in + right.carried_in,
    carried_in_points: left.carried_in_points + right.carried_in_points,
    carried_out: left.carried_out + right.carried_out,
    carried_out_points: left.carried_out_points + right.carried_out_points,
  };
};

/**
 * `cycle` with the counts, points and carry-over of `others` added, so its
 * header and progress cover the sub-teams' issues too.
 */
export const mergeCycles = (cycle: CycleRead, others: CycleRead[]): CycleRead =>
  others.reduce<CycleRead>((held, other) => {
    const points = addOptional(held.points, other.points);
    const unestimated = addOptional(held.unestimated, other.unestimated);
    const carry = addCarry(held.carry, other.carry);
    return {
      ...held,
      counts: addCounts(held.counts, other.counts),
      ...(points === undefined ? {} : { points }),
      ...(unestimated === undefined ? {} : { unestimated }),
      ...(carry === undefined ? {} : { carry }),
    };
  }, cycle);

/**
 * A parent team's cycles from a list that rolls in its sub-teams': each of
 * the team's own cycles with its sub-teams' matching cycles merged into it.
 */
export const rollUpCycles = (
  teamId: string,
  rows: CycleRead[],
  subTeamIds: string[]
): CycleRead[] =>
  rows
    .filter((row) => row.team_id === teamId)
    .map((row) => mergeCycles(row, matchingCycles(row, rows, subTeamIds)));

/** Several cycles' daily histories added day by day, in date order. */
export const mergeHistories = (
  histories: CycleHistoryPoint[][]
): CycleHistoryPoint[] => {
  const byDate = new Map<string, CycleHistoryPoint>();
  for (const days of histories) {
    for (const day of days) {
      const held = byDate.get(day.date);
      byDate.set(
        day.date,
        held === undefined
          ? { ...day }
          : {
              date: day.date,
              scope: held.scope + day.scope,
              started: held.started + day.started,
              completed: held.completed + day.completed,
              scope_points: held.scope_points + day.scope_points,
              started_points: held.started_points + day.started_points,
              completed_points: held.completed_points + day.completed_points,
            }
      );
    }
  }
  return [...byDate.values()].sort((left, right) =>
    left.date.localeCompare(right.date)
  );
};

/**
 * Older cycle pages joined after the ones held, dropping any cycle already
 * held, since a poll of the newest page can shift a cycle across the boundary.
 *
 * @param held - The cycles already loaded.
 * @param incoming - The next page's cycles.
 * @returns Both, each cycle once.
 */
export const mergeCyclePages = (
  held: CycleRead[],
  incoming: CycleRead[]
): CycleRead[] => {
  const seen = new Set(held.map((row) => row.cycle_id));
  return [...held, ...incoming.filter((row) => !seen.has(row.cycle_id))];
};

/**
 * Cycles oldest first by start date, the team and id breaking a tie, the order
 * the page's groups read in whichever way the pages arrived.
 *
 * @param rows - The cycles to order.
 * @returns A sorted copy.
 */
export const byStartDate = (rows: readonly CycleRead[]): CycleRead[] =>
  [...rows].sort(
    (left, right) =>
      left.start_date.localeCompare(right.start_date) ||
      left.team_id.localeCompare(right.team_id) ||
      left.cycle_id.localeCompare(right.cycle_id)
  );

/**
 * Whether the loaded cycles stop short of the one in view, so the previous
 * arrow could not yet find its neighbour: no loaded cycle of the team that
 * steps (not cancelled) starts before it while older pages remain.
 *
 * @param rows - The cycles loaded so far.
 * @param teamId - The team the switcher steps through.
 * @param cycle - The cycle in view.
 * @param hasMore - Whether older pages remain.
 * @returns True when another older page is needed.
 */
export const needsOlderCycles = (
  rows: readonly CycleRead[],
  teamId: string,
  cycle: CycleRead,
  hasMore: boolean
): boolean =>
  hasMore &&
  !rows.some(
    (row) =>
      row.team_id === teamId &&
      row.status !== 'cancelled' &&
      row.cycle_id !== cycle.cycle_id &&
      (row.start_date.localeCompare(cycle.start_date) ||
        row.cycle_id.localeCompare(cycle.cycle_id)) < 0
  );

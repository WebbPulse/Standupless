/**
 * The bounded cycle readers. Covers that the cycle list page asks for one
 * newest-first page, rolled up only when asked, that the sub-team matches of
 * a cycle come from one date-filtered request, and that pages merge and sort.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { CycleListRead, CycleRead } from '../types/Api';
import {
  CYCLE_PAGE_SIZE,
  byStartDate,
  mergeCyclePages,
  readCyclePage,
  readMatchingCycles,
} from './cycleRollUp';

const listCycles = vi.fn<(query: unknown) => Promise<CycleListRead>>();

vi.mock('../api/planning', () => ({
  listCycles: (_w: string, query: unknown) => listCycles(query),
}));

/** A cycle of `team` starting on `start`. */
const make = (id: string, team: string, start: string): CycleRead => ({
  cycle_id: id,
  workspace_id: 'ws-1',
  team_id: team,
  name: '',
  number: 1,
  start_date: start,
  end_date: start,
  goal: null,
  cancelled: false,
  status: 'completed',
  counts: { todo: 0, in_progress: 0, done: 0, cancelled: 0, total: 0 },
  created_by: 'user-1',
  created_at: '2026-09-01T00:00:00Z',
  updated_at: '2026-09-01T00:00:00Z',
});

beforeEach(() => {
  listCycles.mockReset();
  listCycles.mockResolvedValue({ cycles: [], next_cursor: 'more' });
});

describe('readCyclePage', () => {
  it('reads one newest-first page however many follow it', async () => {
    const page = await readCyclePage('ws-1', 'team-1', true, undefined);

    expect(page.next_cursor).toBe('more');
    expect(listCycles).toHaveBeenCalledTimes(1);
    expect(listCycles).toHaveBeenCalledWith({
      team_id: 'team-1',
      order: 'desc',
      limit: CYCLE_PAGE_SIZE,
      include_sub_teams: true,
    });
  });

  it('carries the cursor and leaves sub-teams out unless asked', async () => {
    await readCyclePage('ws-1', 'team-1', false, 'older');

    expect(listCycles).toHaveBeenCalledWith({
      team_id: 'team-1',
      order: 'desc',
      limit: CYCLE_PAGE_SIZE,
      cursor: 'older',
    });
  });
});

describe('readMatchingCycles', () => {
  it('asks once for the cycles on the same days', async () => {
    const match = make('cyc-2', 'team-2', '2026-09-01');
    listCycles.mockResolvedValue({ cycles: [match], next_cursor: null });

    const rows = await readMatchingCycles('ws-1', 'team-1', {
      start_date: '2026-09-01',
      end_date: '2026-09-14',
    });

    expect(rows).toEqual([match]);
    expect(listCycles).toHaveBeenCalledTimes(1);
    expect(listCycles).toHaveBeenCalledWith({
      team_id: 'team-1',
      include_sub_teams: true,
      start_date: '2026-09-01',
      end_date: '2026-09-14',
      limit: CYCLE_PAGE_SIZE,
    });
  });
});

describe('page merging', () => {
  it('appends an older page without repeating a held cycle', () => {
    const newer = make('cyc-2', 'team-1', '2026-09-15');
    const older = make('cyc-1', 'team-1', '2026-09-01');

    expect(mergeCyclePages([newer], [newer, older])).toEqual([newer, older]);
  });

  it('orders cycles oldest first, team then id breaking a tie', () => {
    const late = make('cyc-3', 'team-1', '2026-09-15');
    const parent = make('cyc-2', 'team-1', '2026-09-01');
    const child = make('cyc-1', 'team-2', '2026-09-01');

    expect(byStartDate([late, child, parent])).toEqual([parent, child, late]);
  });
});

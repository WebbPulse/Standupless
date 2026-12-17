/**
 * Reading every initiative: a workspace that fits one page of the largest
 * size the server serves is one request, and the cursor is followed only
 * while more remain.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';
import type {
  InitiativeListQuery,
  InitiativeListRead,
  InitiativeRead,
} from '../types/Api';
import { INITIATIVES_PAGE_LIMIT, listAllInitiatives } from './useInitiatives';

const listInitiatives =
  vi.fn<
    (
      workspaceId: string,
      query: InitiativeListQuery,
      signal?: AbortSignal
    ) => Promise<InitiativeListRead>
  >();

vi.mock('../api/initiatives', () => ({
  listInitiatives: (
    workspaceId: string,
    query: InitiativeListQuery,
    signal?: AbortSignal
  ) => listInitiatives(workspaceId, query, signal),
}));

/** An initiative with id `id`. */
const initiativeOf = (id: string): InitiativeRead => ({
  initiative_id: id,
  workspace_id: 'ws-1',
  name: id,
  description: null,
  owner_id: null,
  status: 'active',
  health: null,
  target_date: null,
  project_ids: [],
  project_count: 0,
  counts: { todo: 0, in_progress: 0, done: 0, cancelled: 0, total: 0 },
  points: { todo: 0, in_progress: 0, done: 0, cancelled: 0, total: 0 },
  project_health: { on_track: 0, at_risk: 0, off_track: 0, none: 0 },
  last_update_at: null,
  update_interval_days: 7,
  update_interval_inherited: true,
  next_update_due_at: null,
  update_due_state: null,
  created_by: 'user-1',
  created_at: '2026-10-01T00:00:00Z',
  updated_at: '2026-10-01T00:00:00Z',
});

beforeEach(() => {
  listInitiatives.mockReset();
});

describe('listAllInitiatives', () => {
  it('reads a workspace in one request at the largest page size', async () => {
    listInitiatives.mockResolvedValueOnce({
      initiatives: [initiativeOf('a'), initiativeOf('b')],
      next_cursor: null,
    });

    const initiatives = await listAllInitiatives('ws-1');

    expect(initiatives.map((row) => row.initiative_id)).toEqual(['a', 'b']);
    expect(listInitiatives).toHaveBeenCalledTimes(1);
    expect(listInitiatives).toHaveBeenCalledWith(
      'ws-1',
      { limit: INITIATIVES_PAGE_LIMIT },
      undefined
    );
    expect(INITIATIVES_PAGE_LIMIT).toBe(100);
  });

  it('follows the cursor only while more remain', async () => {
    listInitiatives
      .mockResolvedValueOnce({
        initiatives: [initiativeOf('a')],
        next_cursor: 'c1',
      })
      .mockResolvedValueOnce({
        initiatives: [initiativeOf('b')],
        next_cursor: null,
      });

    const initiatives = await listAllInitiatives('ws-1');

    expect(initiatives.map((row) => row.initiative_id)).toEqual(['a', 'b']);
    expect(listInitiatives.mock.calls.map(([, query]) => query)).toEqual([
      { limit: INITIATIVES_PAGE_LIMIT },
      { limit: INITIATIVES_PAGE_LIMIT, cursor: 'c1' },
    ]);
  });

  it('stops on a repeated cursor', async () => {
    listInitiatives
      .mockResolvedValueOnce({
        initiatives: [initiativeOf('a')],
        next_cursor: 'c1',
      })
      .mockResolvedValueOnce({
        initiatives: [initiativeOf('b')],
        next_cursor: 'c1',
      });

    const initiatives = await listAllInitiatives('ws-1');

    expect(initiatives.map((row) => row.initiative_id)).toEqual(['a', 'b']);
    expect(listInitiatives).toHaveBeenCalledTimes(2);
  });
});

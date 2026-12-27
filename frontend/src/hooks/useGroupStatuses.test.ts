/**
 * A grouped list plans its group reads from the team config when it is held,
 * and otherwise from the team's own statuses route, without waiting on the
 * slower workspace config.
 */

import { clearPolledQueryCache } from '@webbpulse/api-client/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { StatusRead, TeamConfigRead } from '../types/Api';
import { planningStatuses, prefetchGroupStatuses } from './useGroupStatuses';

const listTeamConfigs = vi.fn<() => Promise<TeamConfigRead[]>>();
const listStatuses = vi.fn<() => Promise<StatusRead[]>>();

vi.mock('../api/teams', () => ({
  listTeamConfigs: () => listTeamConfigs(),
  listStatuses: () => listStatuses(),
}));

/** The team's statuses as its own route answers them. */
const STATUSES: StatusRead[] = [
  { id: 'st-todo', name: 'Todo', category: 'unstarted', position: 0 },
  { id: 'st-doing', name: 'Doing', category: 'started', position: 1 },
];

beforeEach(() => {
  clearPolledQueryCache();
  listTeamConfigs.mockReset();
  listStatuses.mockReset();
});

afterEach(() => {
  clearPolledQueryCache();
});

describe('prefetchGroupStatuses', () => {
  it('answers from the team statuses route while the config is still out', async () => {
    listTeamConfigs.mockReturnValue(new Promise(() => undefined));
    listStatuses.mockResolvedValue(STATUSES);

    await expect(
      prefetchGroupStatuses('ws-1', 'team-1')
    ).resolves.toMatchObject(STATUSES);
    expect(listTeamConfigs).toHaveBeenCalledTimes(1);
  });

  it('answers from the held config without reading the team statuses', async () => {
    listTeamConfigs.mockResolvedValue([
      {
        team_id: 'team-1',
        statuses: STATUSES,
        labels: [],
        members: [],
        cycles: [],
      },
    ]);
    listStatuses.mockResolvedValue([]);
    await prefetchGroupStatuses('ws-1', 'team-other').catch(() => undefined);
    listStatuses.mockClear();

    await expect(
      prefetchGroupStatuses('ws-1', 'team-1')
    ).resolves.toMatchObject(STATUSES);
    expect(listStatuses).not.toHaveBeenCalled();
  });
});

describe('planningStatuses', () => {
  it('prefers the config statuses and falls back to the team route', () => {
    const fromConfig = STATUSES.slice(0, 1);
    expect(planningStatuses(fromConfig, STATUSES)).toBe(fromConfig);
    expect(planningStatuses([], STATUSES)).toBe(STATUSES);
    expect(planningStatuses([], undefined)).toEqual([]);
  });
});

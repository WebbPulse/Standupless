/**
 * The team config read: that the hooks an issue or planning page mounts read
 * every team's statuses, labels, members and cycles in one request however
 * many teams the page spans, that each hook still hands back its own shape,
 * and that invalidating a team's own lists refreshes the shared read.
 */

import type React from 'react';
import {
  act,
  render,
  renderHook,
  screen,
  waitFor,
} from '@testing-library/react';
import {
  clearPolledQueryCache,
  invalidateQueries,
} from '@webbpulse/api-client/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type {
  CycleRead,
  LabelRead,
  StatusRead,
  TeamConfigRead,
  TeamMemberRead,
} from '../types/Api';
import { statusesKey } from '../lib/queryKeys';
import { subscribeToReadFailures, type ReadFailure } from '../lib/readState';
import { useIssueContext } from './useIssueContext';
import { usePlanningTeamLists } from './usePlanningTeamLists';
import { useTeamConfig } from './useTeamConfig';
import { useTeamOptions } from './useTeamOptions';

const listTeamConfigs =
  vi.fn<(workspaceId: string) => Promise<TeamConfigRead[]>>();
const listStatuses = vi.fn<() => Promise<StatusRead[]>>();
const listLabels = vi.fn<() => Promise<LabelRead[]>>();
const listTeamMembers = vi.fn<() => Promise<TeamMemberRead[]>>();
const listCycles = vi.fn<() => Promise<{ cycles: CycleRead[] }>>();

vi.mock('../api/teams', () => ({
  listTeamConfigs: (workspaceId: string) => listTeamConfigs(workspaceId),
  listStatuses: () => listStatuses(),
  listLabels: () => listLabels(),
  listTeamMembers: () => listTeamMembers(),
  createLabel: vi.fn(),
}));

vi.mock('../api/planning', () => ({
  listCycles: () => listCycles(),
  listProjects: () => Promise.resolve({ projects: [], next_cursor: null }),
}));

vi.mock('./useWorkspaceProjects', () => ({
  PROJECTS_PAGE_LIMIT: 100,
  listProjectsAfter: () => Promise.resolve([]),
}));

vi.mock('../api/issues', () => ({
  listIssues: () => Promise.resolve({ issues: [], next_cursor: null }),
}));

vi.mock('@webbpulse/auth/react', async () => {
  const actual = await vi.importActual<typeof import('@webbpulse/auth/react')>(
    '@webbpulse/auth/react'
  );
  return {
    ...actual,
    useQueryAuth: () => ({ waitForToken: () => Promise.resolve(null) }),
  };
});

/** The teams a page spans, more than one so a per-team read would show. */
const TEAM_IDS = ['team-1', 'team-2', 'team-3', 'team-4', 'team-5'];

/** One team's config as the workspace route answers it. */
const config = (teamId: string): TeamConfigRead => ({
  team_id: teamId,
  statuses: [
    {
      id: `${teamId}-todo`,
      name: 'Todo',
      category: 'unstarted',
      position: 0,
    },
  ],
  labels: [],
  members: [
    {
      user_id: 'u-1',
      display_name: 'Ada',
      email: 'ada@example.com',
      role: 'member',
      added_at: '2026-09-17T00:00:00Z',
    },
  ],
  cycles: [],
});

/** Mounts every hook a planning issue page mounts at once and shows what they resolved. */
const Probe: React.FC = () => {
  const context = useIssueContext('ws-1', TEAM_IDS);
  const planning = usePlanningTeamLists('ws-1', TEAM_IDS);
  const options = useTeamOptions('ws-1', 'team-2', { planning: true });
  return (
    <div>
      <span data-testid="context">{context.context.statuses.length}</span>
      <span data-testid="planning-people">{planning.people.length}</span>
      <span data-testid="planning">{planning.statuses.length}</span>
      <span data-testid="options">
        {options.statuses.map((status) => status.id).join(',')}
      </span>
    </div>
  );
};

describe('useTeamConfig', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    clearPolledQueryCache();
    listTeamConfigs.mockResolvedValue(TEAM_IDS.map(config));
  });

  it('reads every team in one request instead of one per team', async () => {
    render(<Probe />);

    await waitFor(() => {
      expect(screen.getByTestId('context')).toHaveTextContent('5');
    });
    expect(screen.getByTestId('planning')).toHaveTextContent('5');
    expect(screen.getByTestId('planning-people')).toHaveTextContent('1');
    expect(screen.getByTestId('options')).toHaveTextContent('team-2-todo');
    expect(listTeamConfigs).toHaveBeenCalledTimes(1);
    expect(listTeamConfigs).toHaveBeenCalledWith('ws-1');
    expect(listStatuses).not.toHaveBeenCalled();
    expect(listLabels).not.toHaveBeenCalled();
    expect(listTeamMembers).not.toHaveBeenCalled();
    expect(listCycles).not.toHaveBeenCalled();
  });

  it('reads again when a team its callers named has its statuses invalidated', async () => {
    render(<Probe />);
    await waitFor(() => {
      expect(listTeamConfigs).toHaveBeenCalledTimes(1);
    });

    act(() => {
      invalidateQueries([statusesKey('team-3')]);
    });

    await waitFor(() => {
      expect(listTeamConfigs).toHaveBeenCalledTimes(2);
    });
  });

  it('reports a failed config read once and hands back an error state, not empty lists', async () => {
    const failure = Object.assign(new Error('Not Found'), { status: 404 });
    listTeamConfigs.mockRejectedValue(failure);
    const reports: ReadFailure[] = [];
    const stop = subscribeToReadFailures((report) => {
      reports.push(report);
    });
    const consoleError = vi
      .spyOn(console, 'error')
      .mockImplementation(() => undefined);

    /** Shows the team options' read state. */
    const ReadProbe: React.FC = () => {
      const options = useTeamOptions('ws-1', 'team-2');
      return <span data-testid="read">{options.read.status}</span>;
    };
    render(<ReadProbe />);
    expect(screen.getByTestId('read')).toHaveTextContent('pending');

    await waitFor(() => {
      expect(screen.getByTestId('read')).toHaveTextContent('error');
    });
    await waitFor(() => {
      expect(reports).not.toHaveLength(0);
    });
    await act(async () => {
      await new Promise((done) => setTimeout(done, 50));
    });
    expect(reports).toEqual([
      { read: 'teams-config', message: 'Not Found', status: 404 },
    ]);
    expect(consoleError).toHaveBeenCalledTimes(1);

    stop();
    consoleError.mockRestore();
  });

  it('is ready at once when it names no team, since there is nothing to read', () => {
    const { result } = renderHook(() => useTeamConfig('ws-1', []));
    expect(result.current.read.status).toBe('ready');
    expect(result.current.teams).toEqual([]);
  });

  it('stays pending while it has no workspace to read', () => {
    const { result } = renderHook(() => useTeamConfig('', ['team-1']));
    expect(result.current.read.status).toBe('pending');
  });

  it('turns ready once the config lands', async () => {
    /** Shows the team options' read state. */
    const ReadProbe: React.FC = () => {
      const options = useTeamOptions('ws-1', 'team-2');
      return <span data-testid="read">{options.read.status}</span>;
    };
    render(<ReadProbe />);

    await waitFor(() => {
      expect(screen.getByTestId('read')).toHaveTextContent('ready');
    });
  });
});

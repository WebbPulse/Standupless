/**
 * On a warm load the team's config, display defaults and rows are already on
 * the device, so the page could draw its issue view at once. The issues read
 * is sent before that view is drawn, once, for the display the view opens
 * with, and only the first issue view of a page load waits for it.
 */

import { cleanup, render, screen } from '@testing-library/react';
import { useMemo } from 'react';
import {
  clearPolledQueryCache,
  setPolledQueryData,
} from '@webbpulse/api-client/react';
import type React from 'react';
import { MemoryRouter, Route, Routes, useSearchParams } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { IssueListFilters } from '../../../api/issues';
import type { TeamDisplayDefaultsRead } from '../../../api/teams';
import type { TeamConfigRead } from '../../../types/Api';
import { TeamDisplayDefaultsReadSchema } from '../../../api/schemas.generated';
import { useIssueCollection } from '../../../hooks/useIssueCollection';
import { useTeamConfig } from '../../../hooks/useTeamConfig';
import { resetTeamIssuesOpened } from '../../../hooks/useTeamIssuesPrefetch';
import { parseViewState, viewStateQuery } from '../../../lib/issueView';
import {
  pagesByStatusGroup,
  statusGroupPlan,
  viewGroupsByStatus,
} from '../../../lib/statusGroupLoading';
import { teamConfigKey } from '../../../lib/queryKeys';
import type { IssueListRead, TeamRead } from '../../../types/Api';
import type { IssueViewPageProps } from './IssueViewPage';
import TeamIssuesPage from './TeamIssuesPage';

const listIssues =
  vi.fn<
    (workspaceId: string, query: IssueListFilters) => Promise<IssueListRead>
  >();

const getDisplayDefaults =
  vi.fn<
    (workspaceId: string, teamId: string) => Promise<TeamDisplayDefaultsRead>
  >();

vi.mock('../../../api/issues', async () => {
  const actual = await vi.importActual<typeof import('../../../api/issues')>(
    '../../../api/issues'
  );
  return {
    ...actual,
    listIssues: (workspaceId: string, query: IssueListFilters) =>
      listIssues(workspaceId, query),
  };
});

/** The team's workflow: two open statuses and a closed one. */
const CONFIG: TeamConfigRead = {
  team_id: 'team-1',
  statuses: [
    { id: 'st-todo', name: 'Todo', category: 'unstarted', position: 1 },
    { id: 'st-doing', name: 'In Progress', category: 'started', position: 2 },
    { id: 'st-done', name: 'Done', category: 'completed', position: 3 },
  ],
  labels: [],
  members: [],
  cycles: [],
};

vi.mock('../../../api/teams', async () => {
  const actual =
    await vi.importActual<typeof import('../../../api/teams')>(
      '../../../api/teams'
    );
  return {
    ...actual,
    getDisplayDefaults: (workspaceId: string, teamId: string) =>
      getDisplayDefaults(workspaceId, teamId),
    listTeamConfigs: () => Promise.resolve([CONFIG]),
    listStatuses: () => Promise.resolve(CONFIG.statuses),
  };
});

vi.mock('@webbpulse/auth/react', async () => {
  const actual = await vi.importActual<typeof import('@webbpulse/auth/react')>(
    '@webbpulse/auth/react'
  );
  return {
    ...actual,
    useQueryAuth: () => ({ waitForToken: () => Promise.resolve(null) }),
  };
});

/** The team every test opens. */
const TEAM: TeamRead = {
  id: 'team-1',
  workspace_id: 'ws-1',
  name: 'Engineering',
  key_prefix: 'ENG',
  description: null,
  estimate_scale: 'fibonacci',
  created_at: '2026-12-01T00:00:00Z',
  updated_at: '2026-12-01T00:00:00Z',
  role: 'member',
};

vi.mock('../../../hooks/useWorkspace', () => ({
  useWorkspace: () => ({ workspace: { id: 'ws-1', role: 'member' } }),
}));

vi.mock('../../../hooks/useTeam', () => ({
  useTeam: () => ({
    team: TEAM,
    teams: [TEAM],
    workspaceId: 'ws-1',
    isLoading: false,
    notFound: false,
    error: null,
    refetch: () => Promise.resolve(),
  }),
}));

vi.mock('../../../hooks/useSubTeamRollUp', () => ({
  useSubTeamRollUp: () => ({
    subTeams: [],
    rollUp: false,
    toggle: () => undefined,
  }),
}));

vi.mock('../../workspace/WorkspaceShell', () => ({
  default: ({ children }: { children?: React.ReactNode }) => (
    <div>{children}</div>
  ),
}));

/**
 * Stands in for the issue view with the part that reads: the collection, over
 * the state the view parses from the URL and its base.
 */
const ReadingView: React.FC<IssueViewPageProps> = ({
  workspaceId,
  scopeKey,
  scope,
  base,
}) => {
  const [params] = useSearchParams();
  const state = parseViewState(params, base);
  const query = viewStateQuery(state, scope);
  const config = useTeamConfig(workspaceId, [CONFIG.team_id]);
  const statuses = config.teams[0]?.statuses;
  const grouped = viewGroupsByStatus(state) && pagesByStatusGroup(query);
  const queryJson = JSON.stringify(query);
  const plan = useMemo(
    () =>
      grouped && statuses !== undefined
        ? statusGroupPlan(JSON.parse(queryJson) as IssueListFilters, statuses)
        : null,
    [grouped, statuses, queryJson]
  );
  const collection = useIssueCollection(
    workspaceId,
    scopeKey,
    query,
    !grouped || statuses !== undefined,
    { statusGroups: plan }
  );
  return (
    <p>
      {collection.isLoading
        ? 'reading'
        : `rows ${String(collection.issues.length)}`}
    </p>
  );
};

/**
 * How many reads of issue rows had been sent each time the issue view was
 * drawn, leaving out the one-row reads that only count a closed group.
 */
const readsSentAtDraw: number[] = [];

vi.mock('./IssueViewPage', () => ({
  default: (props: IssueViewPageProps) => {
    readsSentAtDraw.push(
      listIssues.mock.calls.filter(([, query]) => query.limit !== 1).length
    );
    return <ReadingView {...props} />;
  },
}));

/** An empty page of the list route. */
const EMPTY_PAGE: IssueListRead = {
  issues: [],
  next_cursor: null,
  synced_at: '2026-12-17T00:00:00Z',
};

/**
 * Opens the team's list at `/w/ENG`.
 */
const open = (): void => {
  render(
    <MemoryRouter initialEntries={['/w/ENG']}>
      <Routes>
        <Route
          path="/:slug/:keyPrefix"
          element={<TeamIssuesPage layout="list" />}
        />
      </Routes>
    </MemoryRouter>
  );
};

/**
 * The reads of the In Progress group: one per display the list was read for,
 * whichever other groups were read beside it.
 *
 * @returns The queries those reads sent.
 */
const startedReads = (): IssueListFilters[] =>
  listIssues.mock.calls
    .map(([, query]) => query)
    .filter((query) => query.status_id === 'st-doing');

/**
 * Holds the team's config and display defaults as the device copy does.
 *
 * @param ordering - The ordering the team's list default names, if any.
 */
const holdDeviceCopy = (ordering?: string): void => {
  setPolledQueryData(teamConfigKey('ws-1'), [CONFIG]);
  setPolledQueryData(
    ['team-display-defaults', 'ws-1', TEAM.id],
    TeamDisplayDefaultsReadSchema.parse({
      team_id: TEAM.id,
      list_display: ordering === undefined ? null : { ordering },
      board_display: null,
    })
  );
};

beforeEach(() => {
  clearPolledQueryCache();
  resetTeamIssuesOpened();
  readsSentAtDraw.length = 0;
  globalThis.localStorage.clear();
  listIssues.mockReset();
  getDisplayDefaults.mockReset();
  listIssues.mockResolvedValue(EMPTY_PAGE);
});

afterEach(() => {
  clearPolledQueryCache();
});

describe('TeamIssuesPage warm read', () => {
  it('sends the issues read before drawing the view on a warm load', async () => {
    holdDeviceCopy();
    open();

    expect(await screen.findByText('rows 0')).toBeTruthy();
    expect(readsSentAtDraw[0]).toBe(2);
    expect(startedReads()).toHaveLength(1);
  });

  it('sends the warm read once, for the display default held', async () => {
    holdDeviceCopy('created_desc');
    open();

    expect(await screen.findByText('rows 0')).toBeTruthy();
    expect(readsSentAtDraw[0]).toBe(2);
    expect(startedReads().map((query) => query.sort)).toEqual(['created_desc']);
  });

  it('draws a later issue view at once', async () => {
    holdDeviceCopy();
    open();
    expect(await screen.findByText('rows 0')).toBeTruthy();
    cleanup();
    readsSentAtDraw.length = 0;

    open();

    expect(readsSentAtDraw.length).toBeGreaterThan(0);
  });
});

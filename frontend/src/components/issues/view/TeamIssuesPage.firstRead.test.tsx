/**
 * A team list's first issues read starts while the team's display defaults
 * are still being read, under the key the mounted collection reads, so the
 * default display reads once and a team default naming another display reads
 * once more. A list grouped by status reads each active status group's page
 * one and leaves the closed groups unread until they are asked for.
 */

import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from '@testing-library/react';
import { useMemo } from 'react';
import { clearPolledQueryCache } from '@webbpulse/api-client/react';
import type React from 'react';
import { MemoryRouter, Route, Routes, useSearchParams } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { IssueListFilters, OrderedIssueRead } from '../../../api/issues';
import type { TeamDisplayDefaultsRead } from '../../../api/teams';
import type { TeamConfigRead } from '../../../types/Api';
import { TeamDisplayDefaultsReadSchema } from '../../../api/schemas.generated';
import { useIssueCollection } from '../../../hooks/useIssueCollection';
import { useTeamConfig } from '../../../hooks/useTeamConfig';
import { parseViewState, viewStateQuery } from '../../../lib/issueView';
import {
  pagesByStatusGroup,
  statusGroupPlan,
  viewGroupsByStatus,
} from '../../../lib/statusGroupLoading';
import { SCOPE_DISPLAY_STORAGE_PREFIX } from '../../../lib/teamIssueScope';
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
  const done = collection.groups?.get('st-done');
  return (
    <>
      <p>
        {collection.isLoading
          ? 'reading'
          : `rows ${String(collection.issues.length)}`}
      </p>
      {collection.loadingMore === true ? <p>reading later pages</p> : null}
      {done !== undefined && (
        <button type="button" onClick={done.fetchNext}>
          open done
        </button>
      )}
    </>
  );
};

vi.mock('./IssueViewPage', () => ({
  default: (props: IssueViewPageProps) => <ReadingView {...props} />,
}));

/** An empty page of the list route. */
const EMPTY_PAGE: IssueListRead = {
  issues: [],
  next_cursor: null,
  synced_at: '2026-12-17T00:00:00Z',
};

/**
 * An issue of the team with the given id.
 *
 * @param id - The issue id, also its title.
 * @returns The issue.
 */
const issueRow = (id: string): OrderedIssueRead => ({
  id,
  workspace_id: 'ws-1',
  team_id: TEAM.id,
  key: `ENG-${id}`,
  number: 1,
  title: id,
  body: null,
  status_id: 'st-todo',
  priority: 'medium',
  assignee_id: null,
  label_ids: [],
  estimate: null,
  start_date: null,
  due_date: null,
  parent_id: null,
  cycle_id: null,
  project_id: null,
  progress: { total: 0, completed: 0 },
  created_by: 'user-1',
  created_at: '2026-12-01T00:00:00Z',
  updated_at: '2026-12-01T00:00:00Z',
});

/** A read the test settles by hand. */
interface Pending<T> {
  promise: Promise<T>;
  resolve: (value: T) => void;
}

/** A promise with its resolver held outside. */
const pending = <T,>(): Pending<T> => {
  let resolve: (value: T) => void = () => undefined;
  const promise = new Promise<T>((settle) => {
    resolve = settle;
  });
  return { promise, resolve };
};

/**
 * Opens the team's list at `/w/ENG`.
 *
 * @param search - The URL's query string, with its leading `?`.
 */
const open = (search = ''): void => {
  render(
    <MemoryRouter initialEntries={[`/w/ENG${search}`]}>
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

beforeEach(() => {
  clearPolledQueryCache();
  globalThis.localStorage.clear();
  listIssues.mockReset();
  getDisplayDefaults.mockReset();
  listIssues.mockResolvedValue(EMPTY_PAGE);
});

afterEach(() => {
  clearPolledQueryCache();
});

describe('TeamIssuesPage first read', () => {
  it('starts the issues read before the display defaults answer', async () => {
    const defaults = pending<TeamDisplayDefaultsRead>();
    getDisplayDefaults.mockReturnValue(defaults.promise);
    open();

    await waitFor(() => {
      expect(startedReads()).toHaveLength(1);
    });
    expect(getDisplayDefaults).toHaveBeenCalledTimes(1);
    expect(screen.queryByText(/rows/)).toBeNull();

    await act(async () => {
      defaults.resolve(
        TeamDisplayDefaultsReadSchema.parse({
          team_id: TEAM.id,
          list_display: null,
          board_display: null,
        })
      );
      await defaults.promise;
    });

    expect(await screen.findByText('rows 0')).toBeTruthy();
    expect(startedReads()).toHaveLength(1);
    expect(startedReads()[0]).toMatchObject({ team_id: TEAM.id });
  });

  it('reads each open status group once and only counts Done', async () => {
    getDisplayDefaults.mockResolvedValue(
      TeamDisplayDefaultsReadSchema.parse({
        team_id: TEAM.id,
        list_display: null,
        board_display: null,
      })
    );
    listIssues.mockImplementation((_workspaceId, query) =>
      Promise.resolve({
        issues:
          query.status_id === 'st-doing'
            ? [issueRow('a')]
            : query.status_id === 'st-done'
              ? [issueRow('z'), issueRow('y')]
              : [],
        next_cursor: null,
        synced_at: '2026-12-17T00:00:00Z',
        total: query.status_id === 'st-done' ? 2 : 1,
        total_is_lower_bound: false,
      })
    );
    open();

    expect(await screen.findByText('rows 1')).toBeTruthy();
    const queries = listIssues.mock.calls.map(([, query]) => query);
    const read = queries
      .filter((query) => query.limit !== 1)
      .map((query) => query.status_id);
    expect(new Set(read)).toEqual(new Set(['st-doing', 'st-todo']));
    expect(read).toHaveLength(2);
    expect(
      queries
        .filter((query) => query.limit === 1)
        .map((query) => query.status_id)
    ).toEqual(['st-done']);

    fireEvent.click(screen.getByRole('button', { name: 'open done' }));

    expect(await screen.findByText('rows 3')).toBeTruthy();
    expect(listIssues.mock.calls.at(-1)?.[1]).toMatchObject({
      team_id: TEAM.id,
      status_id: 'st-done',
    });
    expect(listIssues).toHaveBeenCalledTimes(4);
  });

  it('reads only page one of an ungrouped list until its foot asks', async () => {
    getDisplayDefaults.mockResolvedValue(
      TeamDisplayDefaultsReadSchema.parse({
        team_id: TEAM.id,
        list_display: null,
        board_display: null,
      })
    );
    listIssues.mockResolvedValue({
      issues: [issueRow('a'), issueRow('b'), issueRow('c')],
      next_cursor: 'c1',
      synced_at: '2026-12-17T00:00:00Z',
    });
    open('?group=none');

    expect(await screen.findByText('rows 3')).toBeTruthy();
    expect(screen.queryByText('reading later pages')).toBeNull();
    expect(
      listIssues.mock.calls.filter(([, query]) => query.cursor !== undefined)
    ).toHaveLength(0);
  });

  it('reads once more when the team default names another ordering', async () => {
    const defaults = pending<TeamDisplayDefaultsRead>();
    getDisplayDefaults.mockReturnValue(defaults.promise);
    open();

    await waitFor(() => {
      expect(startedReads()).toHaveLength(1);
    });
    const first = startedReads()[0];

    await act(async () => {
      defaults.resolve(
        TeamDisplayDefaultsReadSchema.parse({
          team_id: TEAM.id,
          list_display: { ordering: 'created_desc' },
          board_display: null,
        })
      );
      await defaults.promise;
    });

    expect(await screen.findByText('rows 0')).toBeTruthy();
    expect(startedReads()).toHaveLength(2);
    const second = startedReads()[1];
    expect(second?.sort).toBe('created_desc');
    expect(first?.sort).not.toBe('created_desc');
  });

  it('reads for the display remembered for the preset', async () => {
    globalThis.localStorage.setItem(
      `${SCOPE_DISPLAY_STORAGE_PREFIX}team-1:list:all`,
      'order=created_desc'
    );
    const defaults = pending<TeamDisplayDefaultsRead>();
    getDisplayDefaults.mockReturnValue(defaults.promise);
    open();

    await waitFor(() => {
      expect(startedReads()).toHaveLength(1);
    });
    expect(startedReads()[0]?.sort).toBe('created_desc');
  });

  it('sends no read for the URL the remembered display rewrites', async () => {
    globalThis.localStorage.setItem(
      `${SCOPE_DISPLAY_STORAGE_PREFIX}team-1:list:active`,
      'order=created_desc'
    );
    const defaults = pending<TeamDisplayDefaultsRead>();
    getDisplayDefaults.mockReturnValue(defaults.promise);
    open('?scope=active');

    await waitFor(() => {
      expect(listIssues).toHaveBeenCalled();
    });

    defaults.resolve(
      TeamDisplayDefaultsReadSchema.parse({
        team_id: TEAM.id,
        list_display: null,
        board_display: null,
      })
    );

    expect(await screen.findByText('rows 0')).toBeTruthy();
    expect(
      new Set(listIssues.mock.calls.map(([, query]) => query.sort))
    ).toEqual(new Set(['created_desc']));
  });
});

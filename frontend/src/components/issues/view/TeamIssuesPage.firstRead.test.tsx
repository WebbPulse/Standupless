/**
 * A team list's first issues read starts while the team's display defaults
 * are still being read, under the key the mounted collection reads, so the
 * default display reads once and a team default naming another display reads
 * once more.
 */

import { act, render, screen, waitFor } from '@testing-library/react';
import { clearPolledQueryCache } from '@webbpulse/api-client/react';
import type React from 'react';
import { MemoryRouter, Route, Routes, useSearchParams } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { IssueListFilters, OrderedIssueRead } from '../../../api/issues';
import type { TeamDisplayDefaultsRead } from '../../../api/teams';
import { TeamDisplayDefaultsReadSchema } from '../../../api/schemas.generated';
import { useIssueCollection } from '../../../hooks/useIssueCollection';
import { parseViewState, viewStateQuery } from '../../../lib/issueView';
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

vi.mock('../../../api/teams', async () => {
  const actual =
    await vi.importActual<typeof import('../../../api/teams')>(
      '../../../api/teams'
    );
  return {
    ...actual,
    getDisplayDefaults: (workspaceId: string, teamId: string) =>
      getDisplayDefaults(workspaceId, teamId),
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
  const collection = useIssueCollection(
    workspaceId,
    scopeKey,
    viewStateQuery(parseViewState(params, base), scope)
  );
  return (
    <>
      <p>
        {collection.isLoading
          ? 'reading'
          : `rows ${String(collection.issues.length)}`}
      </p>
      {collection.loadingMore === true ? <p>reading later pages</p> : null}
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

/** Opens the team's list at `/w/ENG`. */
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
      expect(listIssues).toHaveBeenCalledTimes(1);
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
    expect(listIssues).toHaveBeenCalledTimes(1);
    expect(listIssues.mock.calls[0]?.[1]).toMatchObject({ team_id: TEAM.id });
  });

  it('draws the first page while the later pages are still being read', async () => {
    getDisplayDefaults.mockResolvedValue(
      TeamDisplayDefaultsReadSchema.parse({
        team_id: TEAM.id,
        list_display: null,
        board_display: null,
      })
    );
    const later = pending<IssueListRead>();
    listIssues.mockImplementation((_workspaceId, query) =>
      query.cursor === undefined
        ? Promise.resolve({
            issues: [issueRow('a'), issueRow('b'), issueRow('c')],
            next_cursor: 'c1',
            synced_at: '2026-12-17T00:00:00Z',
          })
        : later.promise
    );
    open();

    expect(await screen.findByText('rows 3')).toBeTruthy();
    expect(screen.getByText('reading later pages')).toBeTruthy();
    expect(listIssues.mock.calls.at(-1)?.[1]).toMatchObject({ cursor: 'c1' });

    await act(async () => {
      later.resolve({
        issues: [issueRow('d')],
        next_cursor: null,
        synced_at: '2026-12-17T00:00:00Z',
      });
      await later.promise;
    });

    expect(await screen.findByText('rows 4')).toBeTruthy();
    expect(screen.queryByText('reading later pages')).toBeNull();
  });

  it('reads once more when the team default names another ordering', async () => {
    const defaults = pending<TeamDisplayDefaultsRead>();
    getDisplayDefaults.mockReturnValue(defaults.promise);
    open();

    await waitFor(() => {
      expect(listIssues).toHaveBeenCalledTimes(1);
    });
    const first = listIssues.mock.calls[0]?.[1];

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
    expect(listIssues).toHaveBeenCalledTimes(2);
    const second = listIssues.mock.calls[1]?.[1];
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
      expect(listIssues).toHaveBeenCalledTimes(1);
    });
    expect(listIssues.mock.calls[0]?.[1].sort).toBe('created_desc');
  });
});

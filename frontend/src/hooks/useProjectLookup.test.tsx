/**
 * The project lookups: rows' projects resolve by id in one bounded request,
 * archived ones included, and a picker finds any project by name through the
 * server once typing pauses.
 */

import { act, renderHook, waitFor } from '@testing-library/react';
import { clearPolledQueryCache } from '@webbpulse/api-client/react';
import type React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  WorkspaceContext,
  type WorkspaceContextType,
} from '../contexts/WorkspaceContextDefinition';
import type { IssueContext } from '../lib/issueView';
import type {
  ProjectListQuery,
  ProjectListRead,
  ProjectRead,
} from '../types/Api';
import {
  PROJECT_SEARCH_DELAY_MS,
  PROJECT_SEARCH_LIMIT,
  clearProjectReads,
  readProjectsById,
  useProjectChoices,
  useProjectMatches,
  useProjectSearch,
  useProjectsById,
  withProjects,
} from './useProjectLookup';

const listProjects =
  vi.fn<
    (
      workspaceId: string,
      query: ProjectListQuery,
      signal?: AbortSignal
    ) => Promise<ProjectListRead>
  >();

vi.mock('../api/planning', () => ({
  listProjects: (
    workspaceId: string,
    query: ProjectListQuery,
    signal?: AbortSignal
  ) => listProjects(workspaceId, query, signal),
}));

/** A project with id and name `id`, archived when asked. */
const projectOf = (id: string, archived = false): ProjectRead => ({
  project_id: id,
  workspace_id: 'ws-1',
  team_id: 'team-1',
  team_ids: ['team-1'],
  lead_id: null,
  start_date: null,
  name: id,
  description: null,
  target_date: null,
  status: 'in_progress',
  icon: null,
  color: null,
  health: null,
  priority: 'none',
  member_ids: [],
  counts: { todo: 0, in_progress: 0, done: 0, cancelled: 0, total: 0 },
  created_by: 'user-1',
  created_at: '2026-09-18T00:00:00Z',
  updated_at: '2026-09-18T00:00:00Z',
  ...(archived ? { archived_at: '2026-10-01T00:00:00Z' } : {}),
});

/** A context holding only project `a`. */
const CONTEXT: IssueContext = {
  statuses: [],
  labels: [],
  people: [],
  projects: [projectOf('a')],
  cycles: [],
};

/** The ids of some projects. */
const idsOf = (projects: readonly ProjectRead[]): string[] =>
  projects.map((project) => project.project_id);

/** Answers a by-id read with the named projects, in the order named. */
const answerById = (query: ProjectListQuery): Promise<ProjectListRead> =>
  Promise.resolve({
    projects: (query.ids ?? []).map((id) => projectOf(id, id === 'old')),
    next_cursor: null,
  });

/** The workspace the hooks read in. */
const WORKSPACE: WorkspaceContextType = {
  workspace: {
    id: 'ws-1',
    name: 'Acme',
    slug: 'acme',
    plan: 'free',
    created_at: '2026-09-18T00:00:00Z',
  },
  isLoading: false,
  notFound: false,
  error: null,
  refresh: () => Promise.resolve(),
};

/**
 * Renders inside workspace `ws-1`.
 *
 * @param props - The children to render.
 * @returns The children inside the workspace.
 */
const InWorkspace: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <WorkspaceContext.Provider value={WORKSPACE}>
    {children}
  </WorkspaceContext.Provider>
);

beforeEach(() => {
  listProjects.mockReset();
  clearProjectReads();
  clearPolledQueryCache();
});

afterEach(() => {
  vi.useRealTimers();
});

describe('readProjectsById', () => {
  it('reads named projects in one request, archived included', async () => {
    listProjects.mockImplementation((_workspaceId, query) => answerById(query));

    const rows = await readProjectsById('ws-1', ['a', 'old', 'a']);

    expect(idsOf(rows)).toEqual(['a', 'old']);
    expect(rows[1]?.archived_at).toBe('2026-10-01T00:00:00Z');
    expect(listProjects).toHaveBeenCalledTimes(1);
    expect(listProjects.mock.calls[0]?.[1]).toEqual({ ids: ['a', 'old'] });
  });

  it('bounds each request at a hundred ids', async () => {
    listProjects.mockImplementation((_workspaceId, query) => answerById(query));
    const ids = Array.from({ length: 150 }, (_, at) => `p${String(at)}`);

    const rows = await readProjectsById('ws-1', ids);

    expect(rows).toHaveLength(150);
    expect(
      listProjects.mock.calls.map(([, query]) => query.ids?.length)
    ).toEqual([100, 50]);
  });

  it('reuses a fresh read and asks again after a failure', async () => {
    listProjects.mockImplementation((_workspaceId, query) => answerById(query));
    await readProjectsById('ws-1', ['a']);
    await readProjectsById('ws-1', ['a']);
    expect(listProjects).toHaveBeenCalledTimes(1);

    listProjects.mockRejectedValueOnce(new Error('boom'));
    expect(await readProjectsById('ws-1', ['b'])).toEqual([]);
    expect(idsOf(await readProjectsById('ws-1', ['b']))).toEqual(['b']);
    expect(listProjects).toHaveBeenCalledTimes(3);
  });

  it('leaves out an id the server does not return', async () => {
    listProjects.mockResolvedValue({
      projects: [projectOf('a')],
      next_cursor: null,
    });

    expect(idsOf(await readProjectsById('ws-1', ['a', 'gone']))).toEqual(['a']);
  });
});

describe('withProjects', () => {
  it('adds only the projects not already held', () => {
    const held = [projectOf('a')];

    expect(withProjects(held, [projectOf('a')])).toBe(held);
    expect(idsOf(withProjects(held, [projectOf('a'), projectOf('b')]))).toEqual(
      ['a', 'b']
    );
  });
});

describe('useProjectsById', () => {
  it('reads only the row projects the first page does not hold', async () => {
    listProjects.mockImplementation((_workspaceId, query) => answerById(query));
    const known = [projectOf('a')];

    const { result } = renderHook(() =>
      useProjectsById('ws-1', ['a', 'old', null, 'old', undefined], known)
    );

    await waitFor(() => {
      expect(idsOf(result.current)).toEqual(['old']);
    });
    expect(listProjects).toHaveBeenCalledTimes(1);
    expect(listProjects.mock.calls[0]?.[1]).toEqual({ ids: ['old'] });
  });

  it('makes no request when the first page holds every row project', async () => {
    const known = [projectOf('a')];

    const { result } = renderHook(() =>
      useProjectsById('ws-1', ['a', null], known)
    );

    await act(async () => {
      await Promise.resolve();
    });
    expect(result.current).toEqual([]);
    expect(listProjects).not.toHaveBeenCalled();
  });
});

describe('useProjectSearch', () => {
  it('searches the server once typing pauses', async () => {
    vi.useFakeTimers();
    listProjects.mockResolvedValue({
      projects: [projectOf('Zebra')],
      next_cursor: null,
    });

    const { result, rerender } = renderHook(
      ({ query }: { query: string }) => useProjectSearch('ws-1', query),
      { initialProps: { query: 'z' } }
    );
    rerender({ query: ' zeb ' });
    expect(listProjects).not.toHaveBeenCalled();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(PROJECT_SEARCH_DELAY_MS);
    });

    expect(listProjects).toHaveBeenCalledTimes(1);
    expect(listProjects.mock.calls[0]?.[1]).toEqual({
      q: 'zeb',
      limit: PROJECT_SEARCH_LIMIT,
    });
    expect(idsOf(result.current)).toEqual(['Zebra']);
  });

  it('searches nothing for blank text or a disabled picker', async () => {
    vi.useFakeTimers();

    const { result, rerender } = renderHook(
      ({ query, enabled }: { query: string; enabled: boolean }) =>
        useProjectSearch('ws-1', query, enabled),
      { initialProps: { query: '   ', enabled: true } }
    );
    rerender({ query: 'zeb', enabled: false });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(PROJECT_SEARCH_DELAY_MS * 2);
    });

    expect(result.current).toEqual([]);
    expect(listProjects).not.toHaveBeenCalled();
  });
});

describe('useProjectMatches', () => {
  it('says a search is pending until the typed text is answered', async () => {
    vi.useFakeTimers();
    listProjects.mockResolvedValue({
      projects: [projectOf('Zebra')],
      next_cursor: null,
    });

    const { result, rerender } = renderHook(
      ({ query }: { query: string }) => useProjectMatches('ws-1', query),
      { initialProps: { query: '' } }
    );
    expect(result.current).toEqual({ projects: [], isSearching: false });

    rerender({ query: 'zeb' });
    expect(result.current.isSearching).toBe(true);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(PROJECT_SEARCH_DELAY_MS);
    });
    expect(result.current.isSearching).toBe(false);
    expect(idsOf(result.current.projects)).toEqual(['Zebra']);
  });
});

describe('useProjectChoices', () => {
  it('adds the named and the searched projects to the context', async () => {
    vi.useFakeTimers();
    listProjects.mockImplementation((_workspaceId, query) =>
      query.q === undefined
        ? answerById(query)
        : Promise.resolve({
            projects: [projectOf('found')],
            next_cursor: null,
          })
    );
    const context = CONTEXT;

    const { result } = renderHook(
      () => useProjectChoices(context, true, 'fou', ['old']),
      { wrapper: InWorkspace }
    );
    await act(async () => {
      await vi.advanceTimersByTimeAsync(PROJECT_SEARCH_DELAY_MS);
    });

    expect(idsOf(result.current.projects)).toEqual(['a', 'old', 'found']);
  });

  it('keeps the context as it is when projects are not wanted', () => {
    const context = CONTEXT;

    const { result } = renderHook(
      () => useProjectChoices(context, false, 'fou', ['old']),
      { wrapper: InWorkspace }
    );

    expect(result.current).toBe(context);
    expect(listProjects).not.toHaveBeenCalled();
  });
});

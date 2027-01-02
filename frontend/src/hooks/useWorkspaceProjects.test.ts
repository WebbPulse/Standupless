/**
 * Reading every project: a workspace that fits one page of the largest size
 * the server serves is one request, and the cursor is followed only while
 * more remain. The paged read draws the first page after one request and
 * loads the rest on demand.
 */

import { act, renderHook, waitFor } from '@testing-library/react';
import {
  clearPolledQueryCache,
  invalidateQueries,
  setPolledQueryData,
} from '@webbpulse/api-client/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type {
  ProjectListQuery,
  ProjectListRead,
  ProjectRead,
} from '../types/Api';
import { projectsKey } from '../lib/queryKeys';
import {
  PROJECTS_PAGE_LIMIT,
  type ProjectNarrowing,
  heldProject,
  listAllProjects,
  listProjectsAfter,
  usePagedWorkspaceProjects,
} from './useWorkspaceProjects';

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

vi.mock('@webbpulse/auth/react', async () => {
  const actual = await vi.importActual<typeof import('@webbpulse/auth/react')>(
    '@webbpulse/auth/react'
  );
  return {
    ...actual,
    useQueryAuth: () => ({ waitForToken: () => Promise.resolve(null) }),
  };
});

/** A project with id `id`. */
const projectOf = (id: string): ProjectRead => ({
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
});

beforeEach(() => {
  listProjects.mockReset();
  clearPolledQueryCache();
});

describe('listAllProjects', () => {
  it('reads a workspace in one request at the largest page size', async () => {
    listProjects.mockResolvedValueOnce({
      projects: [projectOf('a'), projectOf('b')],
      next_cursor: null,
    });

    const projects = await listAllProjects('ws-1', '');

    expect(projects.map((row) => row.project_id)).toEqual(['a', 'b']);
    expect(listProjects).toHaveBeenCalledTimes(1);
    expect(listProjects).toHaveBeenCalledWith(
      'ws-1',
      { limit: PROJECTS_PAGE_LIMIT },
      undefined
    );
    expect(PROJECTS_PAGE_LIMIT).toBe(100);
  });

  it('follows the cursor only while more remain', async () => {
    listProjects
      .mockResolvedValueOnce({ projects: [projectOf('a')], next_cursor: 'c1' })
      .mockResolvedValueOnce({ projects: [projectOf('b')], next_cursor: null });

    const projects = await listAllProjects('ws-1', 'team-1');

    expect(projects.map((row) => row.project_id)).toEqual(['a', 'b']);
    expect(listProjects.mock.calls.map(([, query]) => query)).toEqual([
      { limit: PROJECTS_PAGE_LIMIT, team_id: 'team-1' },
      { limit: PROJECTS_PAGE_LIMIT, team_id: 'team-1', cursor: 'c1' },
    ]);
  });

  it('stops on a repeated cursor', async () => {
    listProjects
      .mockResolvedValueOnce({ projects: [projectOf('a')], next_cursor: 'c1' })
      .mockResolvedValueOnce({ projects: [projectOf('b')], next_cursor: 'c1' });

    const projects = await listAllProjects('ws-1', '');

    expect(projects.map((row) => row.project_id)).toEqual(['a', 'b']);
    expect(listProjects).toHaveBeenCalledTimes(2);
  });
});

describe('listProjectsAfter', () => {
  it('reads from the cursor it is handed to the end', async () => {
    listProjects
      .mockResolvedValueOnce({ projects: [projectOf('b')], next_cursor: 'c2' })
      .mockResolvedValueOnce({ projects: [projectOf('c')], next_cursor: null });

    const projects = await listProjectsAfter('ws-1', '', 'c1');

    expect(projects.map((row) => row.project_id)).toEqual(['b', 'c']);
    expect(listProjects.mock.calls.map(([, query]) => query)).toEqual([
      { limit: PROJECTS_PAGE_LIMIT, cursor: 'c1' },
      { limit: PROJECTS_PAGE_LIMIT, cursor: 'c2' },
    ]);
  });
});

describe('usePagedWorkspaceProjects', () => {
  /** Answers the first page, then `c1`'s page, for every read. */
  const twoPages = (): void => {
    listProjects.mockImplementation((_workspaceId, query) =>
      Promise.resolve(
        query.cursor === 'c1'
          ? { projects: [projectOf('c'), projectOf('b')], next_cursor: null }
          : { projects: [projectOf('a'), projectOf('b')], next_cursor: 'c1' }
      )
    );
  };

  it('resolves after one request and leaves the next page unread', async () => {
    twoPages();

    const { result } = renderHook(() => usePagedWorkspaceProjects('ws-1', ''));

    await waitFor(() => {
      expect(result.current.projects.map((row) => row.project_id)).toEqual([
        'a',
        'b',
      ]);
    });
    expect(listProjects).toHaveBeenCalledTimes(1);
    expect(result.current.hasMore).toBe(true);
    expect(result.current.queryKey).toEqual(projectsKey('ws-1', '', ''));
  });

  it('appends the next page on request, each project once', async () => {
    twoPages();
    const { result } = renderHook(() => usePagedWorkspaceProjects('ws-1', ''));
    await waitFor(() => {
      expect(result.current.hasMore).toBe(true);
    });

    act(() => {
      result.current.loadMore();
    });

    await waitFor(() => {
      expect(result.current.projects.map((row) => row.project_id)).toEqual([
        'a',
        'b',
        'c',
      ]);
    });
    expect(result.current.hasMore).toBe(false);
    expect(listProjects).toHaveBeenCalledTimes(2);
  });

  it('starts over from the first page when the narrowing changes', async () => {
    twoPages();
    const { result, rerender } = renderHook(
      ({ narrowing }: { narrowing: ProjectNarrowing }) =>
        usePagedWorkspaceProjects('ws-1', 'team-1', true, false, narrowing),
      { initialProps: { narrowing: {} } }
    );
    await waitFor(() => {
      expect(result.current.hasMore).toBe(true);
    });
    act(() => {
      result.current.loadMore();
    });
    await waitFor(() => {
      expect(result.current.projects).toHaveLength(3);
    });

    rerender({ narrowing: { include_archived: true } });

    await waitFor(() => {
      expect(listProjects.mock.lastCall?.[1]).toEqual({
        include_archived: true,
        limit: PROJECTS_PAGE_LIMIT,
        team_id: 'team-1',
      });
    });
    await waitFor(() => {
      expect(result.current.projects.map((row) => row.project_id)).toEqual([
        'a',
        'b',
      ]);
    });
    expect(result.current.hasMore).toBe(true);
  });

  it('reads the first page again when the whole list is invalidated', async () => {
    twoPages();
    const { result } = renderHook(() => usePagedWorkspaceProjects('ws-1', ''));
    await waitFor(() => {
      expect(result.current.projects).toHaveLength(2);
    });

    act(() => {
      invalidateQueries(projectsKey('ws-1', '', ''));
    });

    await waitFor(() => {
      expect(listProjects).toHaveBeenCalledTimes(2);
    });
    expect(listProjects.mock.lastCall?.[1]).toEqual({
      limit: PROJECTS_PAGE_LIMIT,
    });
  });
});

describe('heldProject', () => {
  beforeEach(() => {
    clearPolledQueryCache();
    listProjects.mockReset();
  });

  it('finds a row the whole list holds', () => {
    setPolledQueryData(projectsKey('ws-1', '', ''), [projectOf('a')]);

    expect(heldProject('ws-1', 'a')?.name).toBe('a');
    expect(listProjects).not.toHaveBeenCalled();
  });

  it('finds a row the projects page drew', async () => {
    listProjects.mockResolvedValue({
      projects: [projectOf('a')],
      next_cursor: 'more',
    });
    const { result } = renderHook(() => usePagedWorkspaceProjects('ws-1', ''));
    await waitFor(() => {
      expect(result.current.projects).toHaveLength(1);
    });

    expect(heldProject('ws-1', 'a')?.name).toBe('a');
  });

  it('answers nothing for a project or a workspace no list holds', () => {
    setPolledQueryData(projectsKey('ws-1', '', ''), [projectOf('a')]);

    expect(heldProject('ws-1', 'b')).toBeUndefined();
    expect(heldProject('ws-2', 'a')).toBeUndefined();
  });
});

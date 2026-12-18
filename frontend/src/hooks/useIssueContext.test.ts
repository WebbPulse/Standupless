/**
 * The issue context's projects: the first page resolves the context after one
 * request, and the pages after it fill in behind it rather than holding it up.
 */

import { renderHook, waitFor } from '@testing-library/react';
import { clearPolledQueryCache } from '@webbpulse/api-client/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type {
  ProjectListQuery,
  ProjectListRead,
  ProjectRead,
  TeamConfigRead,
} from '../types/Api';
import { useIssueContext } from './useIssueContext';
import { PROJECTS_PAGE_LIMIT } from './useWorkspaceProjects';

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

vi.mock('../api/teams', () => ({
  createLabel: vi.fn(),
}));

/** The one team the context is read for. */
const TEAM: TeamConfigRead = {
  team_id: 'team-1',
  statuses: [],
  labels: [],
  members: [],
  cycles: [],
};

/** The team config the hook resolves against, held once so its identity is stable. */
const CONFIG = { teams: [TEAM], isLoading: false };

vi.mock('./useTeamConfig', () => ({
  useTeamConfig: () => CONFIG,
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

/** A project of `team-1` with id and name `id`. */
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

/** The ids of the projects the context resolved. */
const idsOf = (projects: readonly ProjectRead[]): string[] =>
  projects.map((project) => project.project_id);

beforeEach(() => {
  listProjects.mockReset();
  clearPolledQueryCache();
});

describe('useIssueContext projects', () => {
  it('resolves from the first page while the next is still in flight', async () => {
    let finishRest: (page: ProjectListRead) => void = () => undefined;
    listProjects.mockImplementation((_workspaceId, query) =>
      query.cursor === 'c1'
        ? new Promise<ProjectListRead>((resolve) => {
            finishRest = resolve;
          })
        : Promise.resolve({
            projects: [projectOf('a'), projectOf('b')],
            next_cursor: 'c1',
          })
    );

    const { result } = renderHook(() => useIssueContext('ws-1', ['team-1']));

    await waitFor(() => {
      expect(idsOf(result.current.context.projects)).toEqual(['a', 'b']);
    });
    expect(listProjects.mock.calls[0]?.[1]).toEqual({
      limit: PROJECTS_PAGE_LIMIT,
    });

    finishRest({
      projects: [projectOf('b'), projectOf('c')],
      next_cursor: null,
    });

    await waitFor(() => {
      expect(idsOf(result.current.context.projects)).toEqual(['a', 'b', 'c']);
    });
    expect(idsOf(result.current.forTeam('team-1').projects)).toEqual([
      'a',
      'b',
      'c',
    ]);
    expect(listProjects).toHaveBeenCalledTimes(2);
  });

  it('makes one request when the workspace fits the first page', async () => {
    listProjects.mockResolvedValue({
      projects: [projectOf('a')],
      next_cursor: null,
    });

    const { result } = renderHook(() => useIssueContext('ws-1', ['team-1']));

    await waitFor(() => {
      expect(idsOf(result.current.context.projects)).toEqual(['a']);
    });
    expect(listProjects).toHaveBeenCalledTimes(1);
  });

  it('keeps the first page when a later page fails', async () => {
    listProjects.mockImplementation((_workspaceId, query) =>
      query.cursor === 'c1'
        ? Promise.reject(new Error('boom'))
        : Promise.resolve({ projects: [projectOf('a')], next_cursor: 'c1' })
    );

    const { result } = renderHook(() => useIssueContext('ws-1', ['team-1']));

    await waitFor(() => {
      expect(listProjects).toHaveBeenCalledTimes(2);
    });
    expect(idsOf(result.current.context.projects)).toEqual(['a']);
  });
});

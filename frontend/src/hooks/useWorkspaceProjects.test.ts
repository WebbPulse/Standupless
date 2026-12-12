/**
 * Reading every project: a workspace that fits one page of the largest size
 * the server serves is one request, and the cursor is followed only while
 * more remain.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';
import type {
  ProjectListQuery,
  ProjectListRead,
  ProjectRead,
} from '../types/Api';
import { PROJECTS_PAGE_LIMIT, listAllProjects } from './useWorkspaceProjects';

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

/**
 * The planning contract the frontend depends on: `team_id` as a query
 * parameter on every single-entity route rather than a path segment, a cycle
 * whose status is read only, a project whose status is written, and a
 * roadmap that takes no team list. Each is pinned because a wrong path,
 * verb or parameter name type-checks identically and fails only against a live
 * backend.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';
import {
  appendRoadmapEntries,
  createCycle,
  createProject,
  createProjectUpdate,
  cyclePath,
  cyclesPath,
  deleteCycle,
  deleteProject,
  deleteProjectUpdate,
  emptyRoadmapPage,
  getCycle,
  getCycleHistory,
  getProject,
  getVelocity,
  listCycles,
  listProjectUpdates,
  listProjects,
  listRoadmap,
  projectPath,
  projectUpdatePath,
  projectUpdatesPath,
  projectsPath,
  roadmapPath,
  updateCycle,
  updateProject,
  updateProjectUpdate,
} from './planning';
import type {
  CycleRead,
  ProjectRead,
  ProjectUpdateRead,
  RoadmapEntryRead,
  RollupCounts,
} from '../types/Api';
import { withoutParse } from '../test/clientOptions';

const get = vi.fn<(path: string, options?: unknown) => Promise<unknown>>();
const post =
  vi.fn<
    (path: string, body?: unknown, options?: unknown) => Promise<unknown>
  >();
const patch =
  vi.fn<
    (path: string, body?: unknown, options?: unknown) => Promise<unknown>
  >();
const del = vi.fn<(path: string, options?: unknown) => Promise<unknown>>();

vi.mock('./client', () => ({
  default: {
    get: (path: string, options?: unknown) => get(path, withoutParse(options)),
    post: (path: string, body?: unknown, options?: unknown) =>
      post(path, body, withoutParse(options)),
    patch: (path: string, body?: unknown, options?: unknown) =>
      patch(path, body, withoutParse(options)),
    delete: (path: string, options?: unknown) =>
      del(path, withoutParse(options)),
  },
}));

const WS = 'ws-mine';
const TEAM = 'proj-1';

/** The counts a planning row carries, in the shape the backend serialises. */
const counts: RollupCounts = {
  todo: 2,
  in_progress: 1,
  done: 3,
  cancelled: 0,
  total: 6,
};

/** One cycle in exactly the shape the backend serialises. */
const cycle: CycleRead = {
  cycle_id: 'cyc-1',
  workspace_id: WS,
  team_id: TEAM,
  name: 'Sprint 1',
  start_date: '2026-09-01',
  end_date: '2026-09-14',
  goal: 'Ship the engine',
  cancelled: false,
  status: 'completed',
  counts,
  created_by: 'user-1',
  created_at: '2026-09-18T00:00:00Z',
  updated_at: '2026-09-18T00:00:00Z',
};

/** One project in exactly the shape the backend serialises. */
const project: ProjectRead = {
  project_id: 'prj-1',
  workspace_id: WS,
  team_id: TEAM,
  team_ids: [TEAM],
  name: 'Public beta',
  description: null,
  lead_id: null,
  start_date: null,
  target_date: '2026-10-01',
  status: 'in_progress',
  icon: null,
  color: null,
  health: null,
  priority: 'none',
  member_ids: [],
  counts,
  created_by: 'user-1',
  created_at: '2026-09-18T00:00:00Z',
  updated_at: '2026-09-18T00:00:00Z',
};

/** One roadmap entry in exactly the shape the backend serialises. */
const entry: RoadmapEntryRead = {
  kind: 'project',
  id: 'prj-1',
  team_id: TEAM,
  team_ids: [TEAM],
  name: 'Public beta',
  target_date: '2026-10-01',
  start_date: null,
  status: 'in_progress',
  counts,
};

beforeEach(() => {
  get.mockReset();
  post.mockReset();
  patch.mockReset();
  del.mockReset();
});

describe('route shapes', () => {
  it('files cycles and projects under the workspace', () => {
    expect(cyclesPath(WS)).toBe('/workspaces/ws-mine/cycles');
    expect(projectsPath(WS)).toBe('/workspaces/ws-mine/projects');
    expect(roadmapPath(WS)).toBe('/workspaces/ws-mine/roadmap');
  });

  it('leaves the team out of a single entity path, so a link stays stable', () => {
    expect(cyclePath(WS, 'cyc-1')).toBe('/workspaces/ws-mine/cycles/cyc-1');
    expect(projectPath(WS, 'prj-1')).toBe('/workspaces/ws-mine/projects/prj-1');
  });
});

describe('cycles', () => {
  it('lists under the team and returns the page', async () => {
    get.mockResolvedValue({
      data: { cycles: [cycle], next_cursor: 'next' },
    });

    const page = await listCycles(WS, { team_id: TEAM });

    expect(get).toHaveBeenCalledWith(cyclesPath(WS), {
      query: { team_id: TEAM },
    });
    expect(page.cycles).toEqual([cycle]);
    expect(page.next_cursor).toBe('next');
  });

  it('sends the status filter only when one is set', async () => {
    get.mockResolvedValue({ data: { cycles: [], next_cursor: null } });

    await listCycles(WS, { team_id: TEAM, status: 'active' });

    expect(get).toHaveBeenCalledWith(cyclesPath(WS), {
      query: { team_id: TEAM, status: 'active' },
    });
  });

  it('answers an empty page when the body carries no list', async () => {
    get.mockResolvedValue({ data: {} });

    const page = await listCycles(WS, { team_id: TEAM });

    expect(page.cycles).toEqual([]);
    expect(page.next_cursor).toBeNull();
  });

  it('creates without sending a status, which the server derives', async () => {
    post.mockResolvedValue({ data: cycle });

    await createCycle(WS, {
      team_id: TEAM,
      name: 'Sprint 1',
      start_date: '2026-09-01',
      end_date: '2026-09-14',
    });

    const body = post.mock.calls[0]?.[1] as Record<string, unknown>;
    expect(post.mock.calls[0]?.[0]).toBe(cyclesPath(WS));
    expect(body).not.toHaveProperty('status');
    expect(body['team_id']).toBe(TEAM);
  });

  it('reads one cycle with the team as a query parameter', async () => {
    get.mockResolvedValue({ data: cycle });

    await getCycle(WS, 'cyc-1', TEAM);

    expect(get).toHaveBeenCalledWith(cyclePath(WS, 'cyc-1'), {
      query: { team_id: TEAM },
    });
  });

  it('reads a cycle history under the cycle with the team as a query parameter', async () => {
    get.mockResolvedValue({ data: { cycle_id: 'cyc-1', days: null } });

    const history = await getCycleHistory(WS, 'cyc-1', TEAM);

    expect(get).toHaveBeenCalledWith(`${cyclePath(WS, 'cyc-1')}/history`, {
      query: { team_id: TEAM },
    });
    expect(history.days).toEqual([]);
  });

  it('reads velocity beside the cycle list, sending a limit only when given', async () => {
    get.mockResolvedValue({ data: { team_id: TEAM, cycles: null } });

    const velocity = await getVelocity(WS, TEAM);
    await getVelocity(WS, TEAM, 3);

    expect(get).toHaveBeenNthCalledWith(1, `${cyclesPath(WS)}/velocity`, {
      query: { team_id: TEAM },
    });
    expect(get).toHaveBeenNthCalledWith(2, `${cyclesPath(WS)}/velocity`, {
      query: { team_id: TEAM, limit: 3 },
    });
    expect(velocity.cycles).toEqual([]);
    expect(velocity.upcoming).toBeNull();
  });

  it('patches through the team that names the row', async () => {
    patch.mockResolvedValue({ data: cycle });

    await updateCycle(WS, 'cyc-1', { team_id: TEAM, cancelled: true });

    expect(patch).toHaveBeenCalledWith(
      cyclePath(WS, 'cyc-1'),
      { team_id: TEAM, cancelled: true },
      undefined
    );
  });

  it('deletes with the team, since the row cannot be found without it', async () => {
    del.mockResolvedValue({ data: undefined });

    await deleteCycle(WS, 'cyc-1', TEAM);

    expect(del).toHaveBeenCalledWith(cyclePath(WS, 'cyc-1'), {
      query: { team_id: TEAM },
    });
  });
});

describe('projects', () => {
  it('lists under the team and returns the page', async () => {
    get.mockResolvedValue({
      data: { projects: [project], next_cursor: null },
    });

    const page = await listProjects(WS, { team_id: TEAM });

    expect(get).toHaveBeenCalledWith(projectsPath(WS), {
      query: { team_id: TEAM },
    });
    expect(page.projects).toEqual([project]);
  });

  it('lists the whole workspace when no team is named', async () => {
    get.mockResolvedValue({
      data: { projects: [project], next_cursor: null },
    });

    await listProjects(WS, { status: 'paused' });

    expect(get).toHaveBeenCalledWith(projectsPath(WS), {
      query: { status: 'paused' },
    });
  });

  it('answers an empty page when the body carries no list', async () => {
    get.mockResolvedValue({ data: {} });

    const page = await listProjects(WS, { team_id: TEAM });

    expect(page.projects).toEqual([]);
    expect(page.next_cursor).toBeNull();
  });

  it('creates with a status, which unlike a cycle is stored', async () => {
    post.mockResolvedValue({ data: project });

    await createProject(WS, {
      team_id: TEAM,
      name: 'Public beta',
      status: 'in_progress',
    });

    expect(post).toHaveBeenCalledWith(
      projectsPath(WS),
      { team_id: TEAM, name: 'Public beta', status: 'in_progress' },
      undefined
    );
  });

  it('creates across several teams with a lead and both dates', async () => {
    post.mockResolvedValue({ data: project });

    await createProject(WS, {
      team_ids: [TEAM, 'team-2'],
      name: 'Public beta',
      lead_id: 'user-1',
      start_date: '2026-09-01',
      target_date: '2026-10-01',
    });

    expect(post).toHaveBeenCalledWith(
      projectsPath(WS),
      {
        team_ids: [TEAM, 'team-2'],
        name: 'Public beta',
        lead_id: 'user-1',
        start_date: '2026-09-01',
        target_date: '2026-10-01',
      },
      undefined
    );
  });

  it('reads one project by its id alone', async () => {
    get.mockResolvedValue({ data: project });

    await getProject(WS, 'prj-1');

    expect(get).toHaveBeenCalledWith(projectPath(WS, 'prj-1'), {
      query: {},
    });
  });

  it('reads one project with the team as a query parameter', async () => {
    get.mockResolvedValue({ data: project });

    await getProject(WS, 'prj-1', TEAM);

    expect(get).toHaveBeenCalledWith(projectPath(WS, 'prj-1'), {
      query: { team_id: TEAM },
    });
  });

  it('clears a target date by sending null rather than omitting it', async () => {
    patch.mockResolvedValue({ data: project });

    await updateProject(WS, 'prj-1', {
      team_id: TEAM,
      target_date: null,
    });

    expect(patch).toHaveBeenCalledWith(
      projectPath(WS, 'prj-1'),
      { team_id: TEAM, target_date: null },
      undefined
    );
  });

  it('replaces the team list without naming a team', async () => {
    patch.mockResolvedValue({ data: project });

    await updateProject(WS, 'prj-1', {
      team_ids: ['team-2'],
      status: 'paused',
    });

    expect(patch).toHaveBeenCalledWith(
      projectPath(WS, 'prj-1'),
      { team_ids: ['team-2'], status: 'paused' },
      undefined
    );
  });

  it('deletes by its id alone', async () => {
    del.mockResolvedValue({ data: undefined });

    await deleteProject(WS, 'prj-1');

    expect(del).toHaveBeenCalledWith(projectPath(WS, 'prj-1'), {
      query: {},
    });
  });

  it('deletes with the team as a query parameter', async () => {
    del.mockResolvedValue({ data: undefined });

    await deleteProject(WS, 'prj-1', TEAM);

    expect(del).toHaveBeenCalledWith(projectPath(WS, 'prj-1'), {
      query: { team_id: TEAM },
    });
  });
});

/** One project update in exactly the shape the backend serialises. */
const projectUpdate: ProjectUpdateRead = {
  update_id: 'upd-1',
  project_id: 'prj-1',
  workspace_id: WS,
  body: 'Beta is on track.',
  health: 'on_track',
  author_id: 'user-1',
  created_at: '2026-09-20T00:00:00Z',
  updated_at: '2026-09-20T00:00:00Z',
  edited_at: null,
  can_edit: true,
};

describe('project updates', () => {
  it('nests the updates under their project', () => {
    expect(projectUpdatesPath(WS, 'prj-1')).toBe(
      '/workspaces/ws-mine/projects/prj-1/updates'
    );
    expect(projectUpdatePath(WS, 'prj-1', 'upd-1')).toBe(
      '/workspaces/ws-mine/projects/prj-1/updates/upd-1'
    );
  });

  it('lists a page with its cursor', async () => {
    get.mockResolvedValue({
      data: { updates: [projectUpdate], next_cursor: 'next' },
    });

    const page = await listProjectUpdates(WS, 'prj-1', {
      cursor: 'abc',
      limit: 20,
    });

    expect(get).toHaveBeenCalledWith(projectUpdatesPath(WS, 'prj-1'), {
      query: { cursor: 'abc', limit: 20 },
    });
    expect(page).toEqual({ updates: [projectUpdate], next_cursor: 'next' });
  });

  it('answers an empty page when the body carries no list', async () => {
    get.mockResolvedValue({ data: {} });

    const page = await listProjectUpdates(WS, 'prj-1');

    expect(page).toEqual({ updates: [], next_cursor: null });
  });

  it('posts the body and the health', async () => {
    post.mockResolvedValue({ data: projectUpdate });

    const created = await createProjectUpdate(WS, 'prj-1', {
      body: 'Beta is on track.',
      health: 'on_track',
    });

    expect(post).toHaveBeenCalledWith(
      projectUpdatesPath(WS, 'prj-1'),
      { body: 'Beta is on track.', health: 'on_track' },
      undefined
    );
    expect(created).toEqual(projectUpdate);
  });

  it('patches only the fields given', async () => {
    patch.mockResolvedValue({ data: { ...projectUpdate, health: 'at_risk' } });

    await updateProjectUpdate(WS, 'prj-1', 'upd-1', { health: 'at_risk' });

    expect(patch).toHaveBeenCalledWith(
      projectUpdatePath(WS, 'prj-1', 'upd-1'),
      { health: 'at_risk' },
      undefined
    );
  });

  it('deletes by its id under the project', async () => {
    del.mockResolvedValue({ data: undefined });

    await deleteProjectUpdate(WS, 'prj-1', 'upd-1');

    expect(del).toHaveBeenCalledWith(
      projectUpdatePath(WS, 'prj-1', 'upd-1'),
      undefined
    );
  });
});

describe('roadmap', () => {
  it('reads with no filters at all, so the server decides the teams', async () => {
    get.mockResolvedValue({ data: { entries: [entry], next_cursor: null } });

    const page = await listRoadmap(WS);

    expect(get).toHaveBeenCalledWith(roadmapPath(WS), { query: {} });
    expect(page.entries).toEqual([entry]);
  });

  it('narrows by team and kind when they are set', async () => {
    get.mockResolvedValue({ data: { entries: [], next_cursor: null } });

    await listRoadmap(WS, { team_id: TEAM, kind: 'cycle', limit: 50 });

    expect(get).toHaveBeenCalledWith(roadmapPath(WS), {
      query: { team_id: TEAM, kind: 'cycle', limit: 50 },
    });
  });

  it('carries the cursor through to the next page', async () => {
    get.mockResolvedValue({ data: { entries: [], next_cursor: null } });

    await listRoadmap(WS, { cursor: 'opaque' });

    expect(get).toHaveBeenCalledWith(roadmapPath(WS), {
      query: { cursor: 'opaque' },
    });
  });

  it('answers an empty page when the body carries no list', async () => {
    get.mockResolvedValue({ data: {} });

    const page = await listRoadmap(WS);

    expect(page.entries).toEqual([]);
    expect(page.next_cursor).toBeNull();
  });

  it('offers an empty page for a read that has not run', () => {
    expect(emptyRoadmapPage()).toEqual({ entries: [], next_cursor: null });
  });
});

describe('appending roadmap pages', () => {
  it('drops an entry a merged cursor repeated', () => {
    expect(appendRoadmapEntries([entry], [entry])).toEqual([entry]);
  });

  it('keeps a cycle and a project that happen to share an id', () => {
    const twin: RoadmapEntryRead = { ...entry, kind: 'cycle' };

    expect(appendRoadmapEntries([entry], [twin])).toEqual([entry, twin]);
  });

  it('appends the entries a later page actually adds', () => {
    const later: RoadmapEntryRead = { ...entry, id: 'prj-2' };

    expect(appendRoadmapEntries([entry], [entry, later])).toEqual([
      entry,
      later,
    ]);
  });
});

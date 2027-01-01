/**
 * The project page's dependency picker: the linked projects are named with one
 * read by id, and the choices are read only once the picker opens.
 */

import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { clearPolledQueryCache } from '@webbpulse/api-client/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type {
  ProjectListQuery,
  ProjectListRead,
  ProjectRead,
} from '../../types/Api';
import { clearProjectReads } from '../../hooks/useProjectLookup';
import { ProjectDependencyPicker } from './ProjectDependencyPicker';

const listProjects =
  vi.fn<
    (
      workspaceId: string,
      query: ProjectListQuery,
      signal?: AbortSignal
    ) => Promise<ProjectListRead>
  >();

vi.mock('../../api/planning', () => ({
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

/**
 * Answers the projects list as the server does: by id, by name, or its first page.
 *
 * @param everyone - Every project of the workspace.
 * @param pageSize - How many the first page holds.
 */
const serve = (everyone: ProjectRead[], pageSize: number): void => {
  listProjects.mockImplementation((_workspaceId, query) => {
    const { ids, q } = query;
    const projects =
      ids !== undefined
        ? everyone.filter((project) => ids.includes(project.project_id))
        : q !== undefined
          ? everyone.filter((project) => project.name.includes(q))
          : everyone.slice(0, pageSize);
    return Promise.resolve({ projects, next_cursor: 'more' });
  });
};

/** Draws the picker for project `self` with `value` linked. */
const renderPicker = (value: string[], onToggle = vi.fn()): typeof onToggle => {
  render(
    <ProjectDependencyPicker
      workspaceId="ws-1"
      projectId="self"
      type="blocked_by"
      value={value}
      opposite={[]}
      onToggle={onToggle}
    />
  );
  return onToggle;
};

describe('ProjectDependencyPicker', () => {
  beforeEach(() => {
    clearPolledQueryCache();
    clearProjectReads();
    listProjects.mockReset();
    serve(['self', 'near', 'far'].map(projectOf), 2);
  });

  it('reads nothing while closed with no links', () => {
    renderPicker([]);

    expect(listProjects).not.toHaveBeenCalled();
  });

  it('names a linked project with one read by id', async () => {
    renderPicker(['far']);

    expect(
      await screen.findByRole('button', { name: 'Blocked by: Blocked by far' })
    ).toBeInTheDocument();
    expect(listProjects).toHaveBeenCalledTimes(1);
    expect(listProjects.mock.calls[0]?.[1]).toEqual({ ids: ['far'] });
  });

  it('offers the first page on open, without the project itself', async () => {
    const user = userEvent.setup();
    renderPicker([]);
    await user.click(screen.getByRole('button'));

    expect(
      await screen.findByRole('option', { name: /near/ })
    ).toBeInTheDocument();
    expect(
      screen.queryByRole('option', { name: /self/ })
    ).not.toBeInTheDocument();
    expect(listProjects).toHaveBeenCalledTimes(1);
  });

  it('finds a project beyond the first page by name', async () => {
    const user = userEvent.setup();
    const onToggle = renderPicker([]);
    await user.click(screen.getByRole('button'));
    await screen.findByRole('option', { name: /near/ });
    expect(
      screen.queryByRole('option', { name: /far/ })
    ).not.toBeInTheDocument();

    await user.keyboard('far');
    await user.click(await screen.findByRole('option', { name: /far/ }));

    expect(onToggle).toHaveBeenCalledWith('far');
  });

  it('says so when the projects cannot be read', async () => {
    const user = userEvent.setup();
    listProjects.mockRejectedValue(new Error('down'));
    renderPicker([]);
    await user.click(screen.getByRole('button'));

    await waitFor(() => {
      expect(screen.getByText('Could not load projects')).toBeInTheDocument();
    });
  });
});

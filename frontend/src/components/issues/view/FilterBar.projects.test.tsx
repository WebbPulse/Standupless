/**
 * The project filter beyond the first page: a typed search finds any project
 * by name through the server, and a chip names a project its list never held.
 */

import { act, render, screen, within } from '@testing-library/react';
import { clearPolledQueryCache } from '@webbpulse/api-client/react';
import userEvent from '@testing-library/user-event';
import type React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import {
  WorkspaceContext,
  type WorkspaceContextType,
} from '../../../contexts/WorkspaceContextDefinition';
import { clearProjectReads } from '../../../hooks/useProjectLookup';
import {
  createShortcutRegistry,
  ShortcutRegistryContext,
} from '../../../hooks/useShortcuts';
import type { IssueContext } from '../../../lib/issueView';
import type {
  ProjectListQuery,
  ProjectListRead,
  ProjectRead,
} from '../../../types/Api';
import { FilterButton, FilterChips } from './FilterBar';

const listProjects =
  vi.fn<
    (
      workspaceId: string,
      query: ProjectListQuery,
      signal?: AbortSignal
    ) => Promise<ProjectListRead>
  >();

vi.mock('../../../api/planning', async () => {
  const actual = await vi.importActual<typeof import('../../../api/planning')>(
    '../../../api/planning'
  );
  return {
    ...actual,
    listProjects: (
      workspaceId: string,
      query: ProjectListQuery,
      signal?: AbortSignal
    ) => listProjects(workspaceId, query, signal),
  };
});

/** A project of `team-1` with the given id and name. */
const projectOf = (id: string, name: string): ProjectRead => ({
  project_id: id,
  workspace_id: 'ws-1',
  team_id: 'team-1',
  team_ids: ['team-1'],
  lead_id: null,
  start_date: null,
  name,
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

/** A list context whose first page of projects holds only Alpha. */
const context: IssueContext = {
  statuses: [],
  labels: [],
  people: [],
  projects: [projectOf('pr-alpha', 'Alpha')],
  cycles: [],
};

/** The workspace the filter reads in. */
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

describe('project filter search', () => {
  it('finds a project beyond the first page by name through the server', async () => {
    listProjects.mockResolvedValue({
      projects: [projectOf('pr-zebra', 'Zebra')],
      next_cursor: null,
    });
    const user = userEvent.setup();
    const registry = createShortcutRegistry();
    const onChange = vi.fn();
    render(
      <InWorkspace>
        <ShortcutRegistryContext.Provider value={registry}>
          <FilterButton filters={[]} context={context} onChange={onChange} />
        </ShortcutRegistryContext.Provider>
      </InWorkspace>
    );
    act(() => {
      registry.handleKey(new KeyboardEvent('keydown', { key: 'f' }));
    });

    await user.type(
      screen.getByRole('combobox', { name: 'Filter by' }),
      'zebra'
    );
    const projects = await screen.findByRole('group', { name: 'Project' });
    await user.click(within(projects).getByRole('option', { name: /Zebra/ }));

    expect(listProjects.mock.calls.at(-1)?.[1]).toMatchObject({ q: 'zebra' });
    expect(onChange).toHaveBeenCalledWith([
      { field: 'project', op: 'is', values: ['pr-zebra'] },
    ]);
  });
});

describe('project filter chip', () => {
  it('names a project its list never held, read by id', async () => {
    listProjects.mockResolvedValue({
      projects: [projectOf('pr-old', 'Old work')],
      next_cursor: null,
    });
    render(
      <InWorkspace>
        <FilterChips
          filters={[{ field: 'project', op: 'is', values: ['pr-old'] }]}
          context={context}
          onChange={vi.fn()}
        />
      </InWorkspace>
    );

    expect(await screen.findByText('Old work')).toBeInTheDocument();
    expect(listProjects).toHaveBeenCalledTimes(1);
    expect(listProjects.mock.calls[0]?.[1]).toEqual({ ids: ['pr-old'] });
  });
});

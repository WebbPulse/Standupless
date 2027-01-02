/**
 * The steady project list. Covers that a first read hands rows on as they
 * come, that reading the pages again keeps every row in place with the newest
 * values, that a deleted project leaves once the last page is in, that a
 * failed page hands back what did load and stops the reading, that the pages
 * still to come are read at once while old rows stand in, and that a new key
 * starts over.
 */

import { renderHook } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import type { ProjectRead } from '../types/Api';
import { useSteadyProjects, type PagedProjects } from './useSteadyProjects';

/** A project with the given id and name. */
const project = (id: string, name = id): ProjectRead => ({
  project_id: id,
  workspace_id: 'ws',
  team_id: 't1',
  team_ids: ['t1'],
  name,
  description: null,
  lead_id: null,
  start_date: null,
  target_date: null,
  status: 'planned',
  icon: null,
  color: null,
  health: null,
  priority: 'none',
  member_ids: [],
  counts: { todo: 0, in_progress: 0, done: 0, cancelled: 0, total: 0 },
  created_by: 'u1',
  created_at: '2026-09-01T00:00:00Z',
  updated_at: '2026-09-01T00:00:00Z',
});

/** A paged read holding the given rows. */
const paged = (
  projects: ProjectRead[],
  patch: Partial<PagedProjects> = {}
): PagedProjects => ({
  projects,
  queryKey: ['projects', 'ws'],
  hasMore: false,
  pageError: null,
  isPaging: false,
  loadMore: () => undefined,
  ...patch,
});

/** Renders the hook on one read and returns a way to hand it the next. */
const render = (first: PagedProjects) =>
  renderHook((props: PagedProjects) => useSteadyProjects(props), {
    initialProps: first,
  });

/** The names of the rows, in order. */
const names = (rows: ProjectRead[]): string[] => rows.map((row) => row.name);

describe('useSteadyProjects', () => {
  it('says rows are arriving until the last page of a first read', () => {
    const { result, rerender } = render(
      paged([project('a')], { hasMore: true })
    );
    expect(result.current.isArriving).toBe(true);

    rerender(paged([project('a'), project('b')]));

    expect(result.current.isArriving).toBe(false);
    expect(names(result.current.projects)).toEqual(['a', 'b']);
  });

  it('keeps every row in place, in its newest form, while pages are read again', () => {
    const { result, rerender } = render(
      paged([project('a'), project('b'), project('c')])
    );

    rerender(paged([project('a', 'a2'), project('new')], { hasMore: true }));

    expect(result.current.isArriving).toBe(false);
    expect(names(result.current.projects)).toEqual(['a2', 'b', 'c', 'new']);

    rerender(paged([project('a', 'a2'), project('new'), project('c')]));

    expect(names(result.current.projects)).toEqual(['a2', 'new', 'c']);
  });

  it('reads the remaining pages at once while old rows stand in', () => {
    const loadMore = vi.fn();
    const { rerender } = render(
      paged([project('a')], { hasMore: true, loadMore })
    );
    expect(loadMore).not.toHaveBeenCalled();
    rerender(paged([project('a'), project('b')], { loadMore }));

    rerender(paged([project('a')], { hasMore: true, loadMore }));
    expect(loadMore).toHaveBeenCalledTimes(1);

    rerender(
      paged([project('a')], { hasMore: true, loadMore, isPaging: true })
    );
    expect(loadMore).toHaveBeenCalledTimes(1);

    rerender(
      paged([project('a')], {
        hasMore: true,
        loadMore,
        pageError: new Error('Offline'),
      })
    );
    expect(loadMore).toHaveBeenCalledTimes(1);
  });

  it('hands back what loaded when a page fails', () => {
    const { result, rerender } = render(paged([project('a'), project('b')]));

    rerender(
      paged([project('a')], { hasMore: true, pageError: new Error('Offline') })
    );

    expect(result.current.isArriving).toBe(false);
    expect(names(result.current.projects)).toEqual(['a']);
  });

  it('starts over under a new key', () => {
    const { result, rerender } = render(paged([project('a'), project('b')]));

    rerender(
      paged([project('c')], { hasMore: true, queryKey: ['projects', 'other'] })
    );

    expect(result.current.isArriving).toBe(true);
    expect(names(result.current.projects)).toEqual(['c']);
  });
});

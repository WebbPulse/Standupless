/**
 * A long list or board draws a viewport first and fills in the rest while the
 * browser is idle. Group counts read every row from the first commit, select
 * all reaches rows not drawn yet, the keyboard focus moving past what is drawn
 * draws the rest and scrolls to it, and a drag draws every row so a drop can
 * land anywhere. Rows drawn once stay drawn.
 */

import {
  act,
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { OrderedIssueRead } from '../../../api/issues';
import type { IssueCollection } from '../../../hooks/useIssueCollection';
import type { IssueContextState } from '../../../hooks/useIssueContext';
import {
  createShortcutRegistry,
  ShortcutRegistryContext,
  type ShortcutRegistry,
} from '../../../hooks/useShortcuts';
import {
  defaultViewState,
  type IssueContext,
  type ViewState,
} from '../../../lib/issueView';
import IssueListView from './IssueListView';
import {
  FIRST_PAINT_CARDS,
  FIRST_PAINT_ROWS,
  progressiveLimits,
  useProgressiveLimit,
} from './progressiveRender';
import { READY_READ } from '../../../test/readState';

vi.mock(
  '../../../hooks/useProjectStatuses',
  () => import('../../../test/projectStatuses')
);

/** How long to wait for the idle fill, which is slow under a loaded test run. */
const FILL_WAIT = { timeout: 15_000 };

/** How many issues the view holds, far more than the first commit draws. */
const ROWS = 200;

/** How many of them are Todo; the rest are Done. */
const TODO = 20;

/** One issue, Todo for the first {@link TODO} and Done after. */
const make = (n: number): OrderedIssueRead => ({
  id: `iss-${String(n)}`,
  workspace_id: 'ws-1',
  team_id: 'team-1',
  key: `ENG-${String(n)}`,
  number: n,
  title: `Issue ${String(n)}`,
  body: null,
  status_id: n <= TODO ? 'st-todo' : 'st-done',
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
  created_at: '2026-09-17T00:00:00Z',
  updated_at: '2026-09-17T00:00:00Z',
});

const issues: OrderedIssueRead[] = Array.from({ length: ROWS }, (_, index) =>
  make(index + 1)
);

const context: IssueContext = {
  statuses: [
    {
      id: 'st-todo',
      name: 'Todo',
      category: 'unstarted',
      position: 0,
      team_id: 'team-1',
    },
    {
      id: 'st-done',
      name: 'Done',
      category: 'completed',
      position: 1,
      team_id: 'team-1',
    },
  ],
  labels: [],
  people: [{ user_id: 'user-1', email: 'me@example.com', display_name: 'Me' }],
  projects: [],
  cycles: [],
  currentUserId: 'user-1',
};

const lists: IssueContextState = {
  context,
  forTeam: () => context,
  isLoading: false,
  read: READY_READ,
  createLabel: () => Promise.resolve(null),
};

let update: ReturnType<typeof vi.fn<IssueCollection['update']>>;
let registry: ShortcutRegistry;
let listener: (event: KeyboardEvent) => void;

/** Mounts the view over every issue, grouped by status, in one layout. */
const renderView = (layout: 'list' | 'board') => {
  const state: ViewState = {
    ...defaultViewState(layout),
    groupBy: 'status',
    subGroupBy: 'none',
    showEmpty: false,
  };
  render(
    <MemoryRouter>
      <ShortcutRegistryContext.Provider value={registry}>
        <IssueListView
          slug="mine"
          state={state}
          onStateChange={vi.fn<(next: ViewState) => void>()}
          collection={{
            issues,
            isLoading: false,
            error: null,
            queryKey: ['issues'],
            update,
          }}
          lists={lists}
          scaleFor={() => 'off'}
          canEdit
        />
      </ShortcutRegistryContext.Provider>
    </MemoryRouter>
  );
};

/** How many rows or cards are in the page. */
const drawn = (): number => document.querySelectorAll('[data-row-id]').length;

/** The row or card of one issue, or null when it is not drawn. */
const rowOf = (id: string): HTMLElement | null =>
  document.querySelector<HTMLElement>(`[data-row-id="${CSS.escape(id)}"]`);

/** The ids of the rows or cards in the page, in page order. */
const drawnIds = (): string[] =>
  [...document.querySelectorAll<HTMLElement>('[data-row-id]')].map(
    (row) => row.dataset['rowId'] ?? ''
  );

/** The first drawn row or card. */
const firstDrawn = (): HTMLElement => {
  const row = document.querySelector<HTMLElement>('[data-row-id]');
  if (row === null) throw new Error('nothing is drawn');
  return row;
};

/** An issue whose row or card is not drawn. */
const undrawnId = (): string => {
  const held = new Set(drawnIds());
  const id = issues.find((issue) => !held.has(issue.id))?.id;
  if (id === undefined) throw new Error('every row is drawn');
  return id;
};

/** Presses a key on the page, as the shortcut provider would see it. */
const press = (key: string, init: KeyboardEventInit = {}): void => {
  act(() => {
    fireEvent.keyDown(document.body, { key, ...init });
  });
};

/** A stand in for the browser's drag data. */
const transfer = () => ({
  setData: vi.fn(),
  getData: vi.fn(),
  setDragImage: vi.fn<(image: Element, x: number, y: number) => void>(),
  effectAllowed: 'all',
  dropEffect: 'none',
});

beforeEach(() => {
  update = vi.fn<IssueCollection['update']>();
  registry = createShortcutRegistry();
  listener = (event) => {
    registry.handleKey(event);
  };
  document.addEventListener('keydown', listener);
  window.localStorage.clear();
});

afterEach(() => {
  document.removeEventListener('keydown', listener);
});

describe('useProgressiveLimit', () => {
  it('starts at the first chunk and grows to the total while idle', async () => {
    const { result } = renderHook(() => useProgressiveLimit(25, 10, 10, false));

    expect(result.current).toEqual({ limit: 10, complete: false });
    await waitFor(() => {
      expect(result.current).toEqual({ limit: 25, complete: false });
    }, FILL_WAIT);
  });

  it('never shrinks what it drew when the total drops and comes back', async () => {
    const { result, rerender } = renderHook(
      ({ total }: { total: number }) =>
        useProgressiveLimit(total, 10, 10, false),
      { initialProps: { total: 30 } }
    );
    await waitFor(() => {
      expect(result.current.limit).toBe(30);
    }, FILL_WAIT);

    rerender({ total: 5 });
    expect(result.current.limit).toBe(5);
    rerender({ total: 30 });

    expect(result.current.limit).toBe(30);
  });

  it('draws everything for good once asked to', () => {
    const { result, rerender } = renderHook(
      ({ all }: { all: boolean }) => useProgressiveLimit(500, 10, 10, all),
      { initialProps: { all: true } }
    );
    expect(result.current).toEqual({ limit: 500, complete: true });

    rerender({ all: false });

    expect(result.current).toEqual({ limit: 500, complete: true });
  });
});

describe('progressiveLimits', () => {
  it('fills the groups from the top down', () => {
    const limits = progressiveLimits(
      [
        { key: 'a', ids: ['a1', 'a2'] },
        { key: 'b', ids: ['b1', 'b2', 'b3'] },
        { key: 'c', ids: ['c1'] },
      ],
      4,
      new Set()
    );

    expect(Object.fromEntries(limits)).toEqual({ a: 2, b: 2, c: 0 });
  });

  it('keeps the rows a lower group has drawn when an upper group grows', () => {
    const limits = progressiveLimits(
      [
        { key: 'a', ids: ['a1', 'a2', 'a3', 'a4'] },
        { key: 'b', ids: ['b1', 'b2'] },
      ],
      5,
      new Set(['a1', 'a2', 'b1', 'b2'])
    );

    expect(Object.fromEntries(limits)).toEqual({ a: 3, b: 2 });
  });

  it('keeps every drawn row past the limit, wherever it now sits', () => {
    const limits = progressiveLimits(
      [
        { key: 'a', ids: ['new', 'a1'] },
        { key: 'b', ids: ['b1', 'b2'] },
      ],
      2,
      new Set(['a1', 'b1'])
    );

    expect(Object.fromEntries(limits)).toEqual({ a: 2, b: 1 });
  });
});

describe('a long list', () => {
  it('draws the first viewport, then every row', async () => {
    renderView('list');

    expect(drawn()).toBe(FIRST_PAINT_ROWS);
    await waitFor(() => {
      expect(drawn()).toBe(ROWS);
    }, FILL_WAIT);
  });

  it('counts every row in its group header before they are drawn', () => {
    renderView('list');

    const done = screen.getByRole('region', { name: 'Done' });
    expect(drawn()).toBeLessThan(ROWS);
    expect(within(done).getByText(String(ROWS - TODO))).toBeTruthy();
  });

  it('selects rows not drawn yet with select all', () => {
    renderView('list');

    press('a', { ctrlKey: true });

    expect(drawn()).toBeLessThan(ROWS);
    expect(
      screen.getByRole('toolbar', { name: 'Selected issues' }).textContent
    ).toContain(`${String(ROWS)} selected`);
  });

  it('draws the rest and scrolls to the row the keyboard moves past the window', () => {
    const scrolled = vi.fn<(arg?: ScrollIntoViewOptions | boolean) => void>();
    Element.prototype.scrollIntoView = scrolled;
    renderView('list');
    const first = new Set(drawnIds());

    for (let step = 0; step <= FIRST_PAINT_ROWS; step += 1) press('j');

    const focused = document.querySelector<HTMLElement>(
      '[data-row-id][class*="before:bg-accent"]'
    );
    expect(focused?.dataset['rowId']).toBeDefined();
    expect(first.has(focused?.dataset['rowId'] ?? '')).toBe(false);
    expect(drawn()).toBe(ROWS);
    expect(scrolled).toHaveBeenCalled();
  });

  it('draws every row on a drag so a row lands on one that was not drawn', () => {
    renderView('list');
    const far = undrawnId();
    const data = transfer();
    const from = firstDrawn();
    const lead = from.dataset['rowId'];

    fireEvent.dragStart(from, { dataTransfer: data });
    const onto = rowOf(far);
    if (onto === null) throw new Error('the drag did not draw every row');
    vi.spyOn(onto, 'getBoundingClientRect').mockReturnValue({
      top: 0,
      bottom: 20,
      height: 20,
      left: 0,
      right: 100,
      width: 100,
      x: 0,
      y: 0,
      toJSON: () => ({}),
    });
    fireEvent.dragOver(onto, { dataTransfer: data, clientY: 15 });
    fireEvent.drop(onto.closest('ul') ?? onto, { dataTransfer: data });

    expect(update).toHaveBeenCalledTimes(1);
    expect(update.mock.calls[0]?.[0]).toEqual([lead]);
  });
});

describe('a long board', () => {
  it('draws the first cards of each column, then every card', async () => {
    renderView('board');

    expect(drawn()).toBe(FIRST_PAINT_CARDS * 2);
    expect(
      screen
        .getByRole('list', { name: 'Done' })
        .querySelectorAll('[data-row-id]')
    ).toHaveLength(FIRST_PAINT_CARDS);
    await waitFor(() => {
      expect(drawn()).toBe(ROWS);
    }, FILL_WAIT);
  });

  it('draws every card on a drag', () => {
    renderView('board');

    fireEvent.dragStart(firstDrawn(), { dataTransfer: transfer() });

    expect(drawn()).toBe(ROWS);
  });
});

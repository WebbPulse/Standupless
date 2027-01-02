/**
 * A long list draws only the rows near the viewport, holds the height of the
 * rest, always draws the focused row, draws every row while one is dragged,
 * and keeps the rows in view still when rows are added above them.
 */

import { act, fireEvent, render, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { OrderedIssueRead } from '../../../api/issues';
import {
  defaultViewState,
  type IssueContext,
  type IssueGroup,
} from '../../../lib/issueView';
import type { StatusGroupLoad } from '../../../lib/statusGroupLoading';
import {
  createRowFocusStore,
  IssueViewEnvContext,
  RowFocusContext,
  type IssueViewEnv,
  type RowFocusStore,
} from './IssueViewContext';
import { ListRows } from './ListRows';

/**
 * An issue in Todo, assigned as given.
 *
 * @param n - The issue's number.
 * @param assigneeId - Its assignee, or null.
 * @returns The issue.
 */
const issue = (
  n: number,
  assigneeId: string | null = null
): OrderedIssueRead => ({
  id: `iss-${n}`,
  workspace_id: 'ws-1',
  team_id: 'team-1',
  key: `ENG-${n}`,
  number: n,
  title: `Issue ${n}`,
  body: null,
  status_id: 'st-todo',
  priority: 'none',
  assignee_id: assigneeId,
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

/**
 * The first n issues.
 *
 * @param n - How many.
 * @param assigneeId - Their assignee, or null.
 * @returns The issues.
 */
const issues = (
  n: number,
  assigneeId: string | null = null
): OrderedIssueRead[] =>
  Array.from({ length: n }, (_, index) => issue(index + 1, assigneeId));

const context: IssueContext = {
  statuses: [
    {
      id: 'st-todo',
      name: 'Todo',
      category: 'unstarted',
      position: 0,
      team_id: 'team-1',
    },
  ],
  labels: [],
  people: [],
  projects: [],
  cycles: [],
};

const env: IssueViewEnv = {
  slug: 'acme',
  state: { ...defaultViewState(), groupBy: 'status' },
  context,
  forTeam: () => context,
  scaleFor: () => 'off',
  canEdit: false,
  update: vi.fn(),
  createLabel: () => Promise.resolve(null),
  focusedId: null,
  selected: new Set(),
  selectable: false,
  peekedKey: null,
  focus: vi.fn(),
  toggleSelected: vi.fn(),
  peek: vi.fn(),
};

const ROW = 36;

/**
 * A Todo group of the given rows.
 *
 * @param rows - The rows.
 * @returns The group.
 */
const todo = (rows: OrderedIssueRead[]): IssueGroup => ({
  key: 'unstarted:todo',
  field: 'status',
  label: 'Todo',
  category: 'unstarted',
  issues: rows,
});

/**
 * The list's tree over several groups, under an optional focus store.
 *
 * @param groups - The groups, top down.
 * @param store - The focus store, or null.
 * @param loadOf - Each group's paging, by its key; none by default.
 * @param collapsed - The keys folded away; none by default.
 * @param drags - True to let the rows be dragged; false by default.
 * @returns The tree.
 */
const treeOf = (
  groups: IssueGroup[],
  store: RowFocusStore | null,
  loadOf?: IssueViewEnv['groupLoad'],
  collapsed: ReadonlySet<string> = new Set(),
  drags = false
) => (
  <MemoryRouter>
    <IssueViewEnvContext.Provider
      value={{ ...env, groupLoad: loadOf, canEdit: drags }}
    >
      <RowFocusContext.Provider value={store}>
        <ListRows
          sections={groups.map((group) => ({ group, subs: null }))}
          collapsed={collapsed}
          onToggle={vi.fn()}
          onStateChange={drags ? vi.fn() : undefined}
        />
      </RowFocusContext.Provider>
    </IssueViewEnvContext.Provider>
  </MemoryRouter>
);

/**
 * The list's tree over one group, under an optional focus store.
 *
 * @param group - The group.
 * @param store - The focus store, or null.
 * @param drags - True to let the rows be dragged; false by default.
 * @returns The tree.
 */
const tree = (group: IssueGroup, store: RowFocusStore | null, drags = false) =>
  treeOf([group], store, undefined, undefined, drags);

/** Lets a frame pass, so measurements scheduled for it run. */
const nextFrame = () =>
  act(
    () =>
      new Promise<void>((resolve) => {
        requestAnimationFrame(() => {
          resolve();
        });
      })
  );

/** Lets a list paint, go idle and draw the rows past the screen. */
const settled = async (): Promise<void> => {
  await nextFrame();
  await act(
    () =>
      new Promise<void>((resolve) => {
        setTimeout(resolve, 0);
      })
  );
};

/** Lets the list record the row in view, as it does before any later render. */
const recorded = (): Promise<void> => act(() => Promise.resolve());

/**
 * The rows a list draws and the rows its gaps hold open.
 *
 * @param container - The rendered list.
 * @returns The ids drawn and the rows held in gaps.
 */
const windowOf = (container: HTMLElement): { ids: string[]; gaps: number } => ({
  ids: [...container.querySelectorAll<HTMLElement>('ul > [data-row-id]')].map(
    (row) => row.dataset['rowId'] ?? ''
  ),
  gaps: [
    ...container.querySelectorAll<HTMLElement>('[data-window-gap]'),
  ].reduce((sum, gap) => sum + Number(gap.dataset['windowGap']), 0),
});

/** Where the list's top edge sits against the viewport. */
let listTop = 0;

/** The furthest the page can scroll. */
let scrollEnd = 0;

/** How far the row anchoring has scrolled the page. */
const scrolled = vi.fn();

/**
 * A box at the given top edge and height.
 *
 * @param top - Its top edge against the viewport.
 * @param height - Its height.
 * @returns The box.
 */
const rect = (top: number, height: number): DOMRect => ({
  top,
  bottom: top + height,
  height,
  left: 0,
  right: 800,
  width: 800,
  x: 0,
  y: top,
  toJSON: () => ({}),
});

/** Where the list's rows are drawn, as {@link rect} measures them. */
const listRect = (list: HTMLElement): DOMRect => {
  const rows = list.querySelectorAll('[data-row-id], [data-window-gap]');
  const held = [...rows].reduce(
    (sum, row) =>
      sum +
      (row instanceof HTMLElement && row.dataset['windowGap'] !== undefined
        ? Number(row.dataset['windowGap'])
        : 1),
    0
  );
  return rect(listTop, held * ROW);
};

/** Scrolls a row into view, as the list asks of the row it pins. */
const intoView = vi.fn();

beforeEach(() => {
  listTop = 0;
  scrollEnd = 1_000_000;
  scrolled.mockReset();
  intoView.mockReset();
  vi.stubGlobal('innerHeight', 720);
  Element.prototype.scrollIntoView = intoView;
  document.documentElement.scrollBy = scrolled;
  vi.spyOn(Element.prototype, 'scrollTop', 'get').mockImplementation(
    () => -listTop
  );
  vi.spyOn(Element.prototype, 'scrollHeight', 'get').mockImplementation(
    () => scrollEnd
  );
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(
    function (this: HTMLElement) {
      return this.tagName === 'UL' ? listRect(this) : rect(0, 0);
    }
  );
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('ListRows windowing', () => {
  it('draws only the rows near the viewport, then fills in the rest with no scroll', async () => {
    const view = render(tree(todo(issues(60)), null));

    const { ids, gaps } = windowOf(view.container);
    expect(ids).toHaveLength(24);
    expect(ids[0]).toBe('iss-1');
    expect(ids.length + gaps).toBe(60);

    await settled();

    const filled = windowOf(view.container);
    expect(filled.ids).toHaveLength(40);
    expect(filled.ids.length + filled.gaps).toBe(60);
  });

  it('follows the list as it scrolls', async () => {
    const view = render(tree(todo(issues(60)), null));
    await nextFrame();

    listTop = -ROW * 30;
    window.dispatchEvent(new Event('scroll'));
    await nextFrame();

    const { ids, gaps } = windowOf(view.container);
    expect(ids[0]).toBe('iss-11');
    expect(ids.at(-1)).toBe('iss-60');
    expect(ids.length + gaps).toBe(60);
  });

  it('draws the focused row however far it is from the viewport', async () => {
    const store = createRowFocusStore('iss-55', null);
    const view = render(tree(todo(issues(60)), store));
    expect(windowOf(view.container).ids).toHaveLength(25);
    await settled();

    const { ids, gaps } = windowOf(view.container);
    expect(ids).toHaveLength(41);
    expect(ids).toContain('iss-55');
    expect(ids.length + gaps).toBe(60);
    expect(intoView).toHaveBeenCalled();
  });

  it('draws every row while one is dragged, and windows again after', async () => {
    const view = render(tree(todo(issues(60)), null, true));
    await settled();
    await nextFrame();
    expect(windowOf(view.container).ids).toHaveLength(40);
    const row = view.container.querySelector('[data-row-id="iss-1"]');
    if (row === null) throw new Error('the first row is not drawn');
    const dataTransfer = {
      setData: vi.fn(),
      getData: vi.fn(),
      setDragImage: vi.fn(),
      effectAllowed: 'all',
      dropEffect: 'none',
    };

    fireEvent.dragStart(row, { dataTransfer });
    await nextFrame();

    expect(windowOf(view.container)).toEqual({
      ids: issues(60).map(({ id }) => id),
      gaps: 0,
    });

    fireEvent.dragEnd(row, { dataTransfer });
    await nextFrame();

    const { ids, gaps } = windowOf(view.container);
    expect(ids).toHaveLength(40);
    expect(gaps).toBe(20);
  });
});

describe('ListRows places', () => {
  /** The position and set size a drawn row announces. */
  const placeOf = (id: string): (string | null | undefined)[] => {
    const row = document.querySelector(`[data-row-id="${id}"]`);
    return [
      row?.getAttribute('aria-posinset'),
      row?.getAttribute('aria-setsize'),
    ];
  };

  it('announces real positions and the full size of a partly drawn group', async () => {
    const view = render(tree(todo(issues(60)), null));
    await nextFrame();
    expect(placeOf('iss-1')).toEqual(['1', '60']);

    listTop = -ROW * 30;
    window.dispatchEvent(new Event('scroll'));
    await nextFrame();

    expect(windowOf(view.container).ids[0]).toBe('iss-11');
    expect(placeOf('iss-11')).toEqual(['11', '60']);
    expect(placeOf('iss-60')).toEqual(['60', '60']);
  });

  it('counts the rows still on the server, and says when it cannot', () => {
    const load: StatusGroupLoad = {
      requested: true,
      total: 300,
      totalIsLowerBound: false,
      loadedCount: 60,
      hasMore: true,
      isFetching: false,
      error: null,
      fetchNext: vi.fn(),
    };
    const groups = [todo(issues(60))];
    const view = render(treeOf(groups, null, () => load));
    expect(placeOf('iss-2')).toEqual(['2', '300']);

    view.rerender(
      treeOf(groups, null, () => ({ ...load, totalIsLowerBound: true }))
    );

    expect(placeOf('iss-2')).toEqual(['2', '-1']);
  });

  it('moves an unchanged row down when one lands above it', () => {
    const rows = issues(4);
    const view = render(tree(todo(rows.slice(1)), null));
    expect(placeOf('iss-2')).toEqual(['1', '3']);

    view.rerender(tree(todo(rows.slice(0, 3)), null));

    expect(placeOf('iss-2')).toEqual(['2', '3']);
    expect(placeOf('iss-3')).toEqual(['3', '3']);
  });
});

describe('ListRows scroll anchoring', () => {
  it('keeps the row in view still when rows land above it', async () => {
    const topOf = (row: HTMLElement): number => {
      const all = [...document.querySelectorAll('[data-row-id]')];
      return listTop + all.indexOf(row) * ROW;
    };
    vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(
      function (this: HTMLElement) {
        return this.dataset['rowId'] === undefined
          ? rect(0, 0)
          : rect(topOf(this), ROW);
      }
    );
    listTop = -ROW * 10;
    const view = render(tree(todo(issues(20).slice(5)), null));
    await recorded();

    view.rerender(tree(todo(issues(20)), null));

    expect(scrolled).toHaveBeenCalledWith(0, ROW * 5);
  });
});

describe('ListRows scroll anchoring below a longer group', () => {
  /** The height of a foot that reserves no rows, in pixels. */
  const FOOT = 16;

  /** A page of the upper group that has more to read. */
  const upperLoad: StatusGroupLoad = {
    requested: true,
    total: 200,
    totalIsLowerBound: true,
    loadedCount: 140,
    hasMore: true,
    isFetching: false,
    error: null,
    fetchNext: () => undefined,
  };

  const all = issues(200);
  const upper = (count: number): IssueGroup => todo(all.slice(0, count));
  const lower: IssueGroup = {
    ...todo(all.slice(140)),
    key: 'started:doing',
    label: 'Doing',
    category: 'started',
  };

  /**
   * How tall one piece of the list stands.
   *
   * @param piece - A row, a gap, reserved rows or a foot.
   * @returns Its height in pixels.
   */
  const heightOf = (piece: HTMLElement): number => {
    const rows = piece.dataset['windowGap'] ?? piece.dataset['reservedRows'];
    if (rows !== undefined) return Number(rows) * ROW;
    return piece.dataset['groupFoot'] === undefined ? ROW : FOOT;
  };

  beforeEach(() => {
    const pieceSelector =
      '[data-row-id], [data-window-gap], [data-reserved-rows], [data-group-foot]';
    vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(
      function (this: HTMLElement) {
        const sum = (held: HTMLElement[]): number =>
          held.reduce((height, piece) => height + heightOf(piece), 0);
        const pieces = [
          ...document.querySelectorAll<HTMLElement>(pieceSelector),
        ];
        if (this.tagName === 'UL') {
          const above = pieces.filter(
            (piece) =>
              (this.compareDocumentPosition(piece) &
                Node.DOCUMENT_POSITION_PRECEDING) !==
              0
          );
          const own = [...this.querySelectorAll<HTMLElement>(pieceSelector)];
          return rect(listTop + sum(above), sum(own));
        }
        const at = pieces.indexOf(this);
        return at < 0
          ? rect(0, 0)
          : rect(listTop + sum(pieces.slice(0, at)), heightOf(this));
      }
    );
    scrolled.mockImplementation((_left: number, top: number) => {
      listTop -= top;
    });
  });

  /**
   * Where a row's top sits against the viewport.
   *
   * @param n - The issue's number.
   * @returns The top edge, or null when the row is not drawn.
   */
  const topOf = (n: number): number | null =>
    document
      .querySelector(`[data-row-id="iss-${String(n)}"]`)
      ?.getBoundingClientRect().top ?? null;

  /** Waits until the idle fill has drawn or held open every row. */
  const filled = (): Promise<void> =>
    waitFor(
      () => {
        expect(document.querySelector('[data-reserved-rows]')).toBeNull();
      },
      { timeout: 15_000 }
    );

  it('keeps the row in view still when the group above loads its next page', async () => {
    const doing = { ...lower, issues: all.slice(140, 160) };
    listTop = -ROW * 45;
    const view = render(treeOf([upper(40), doing], null));
    await recorded();

    view.rerender(treeOf([upper(140), doing], null));

    expect(topOf(146)).toBe(0);
    expect(scrolled).toHaveBeenCalledWith(0, ROW * 100);
  });

  it('keeps the row in view still when the list fills in after its first paint', async () => {
    listTop = -ROW * 30;
    const view = render(treeOf([upper(60)], null));
    await recorded();
    expect(windowOf(view.container).ids[0]).toBe('iss-27');
    expect(topOf(31)).toBe(0);

    await settled();

    expect(windowOf(view.container).ids[0]).toBe('iss-11');
    expect(topOf(31)).toBe(0);
    expect(scrolled).not.toHaveBeenCalled();
  });

  it('opens at the top when a lower group lands before the one above it', () => {
    const doing = { ...lower, issues: all.slice(140, 160) };
    const view = render(treeOf([upper(0), doing], null));
    expect(topOf(141)).toBe(0);

    view.rerender(treeOf([upper(100), doing], null));

    expect(scrolled).not.toHaveBeenCalled();
    expect(topOf(1)).toBe(0);
  });

  it("keeps the row in view still when the upper group's foot comes back", async () => {
    const doing = { ...lower, issues: all.slice(140, 160) };
    const loadOf = (key: string): StatusGroupLoad | undefined =>
      key === lower.key ? undefined : upperLoad;
    listTop = -ROW * 45 - FOOT;
    const view = render(treeOf([upper(40), doing], null, loadOf));
    await recorded();
    expect(topOf(146)).toBe(0);

    view.rerender(treeOf([upper(140), doing], null, loadOf));
    expect(document.querySelector('[data-group-foot]')).toBeNull();
    expect(topOf(146)).toBe(0);

    await filled();
    expect(document.querySelector('[data-group-foot]')).not.toBeNull();
    expect(topOf(146)).toBe(0);
  });

  it('keeps the row in view still after one jump to rows not drawn yet', async () => {
    const view = render(treeOf([upper(100), lower], null));
    await filled();
    await nextFrame();
    expect(topOf(146)).toBeNull();

    listTop = -ROW * 105;
    window.dispatchEvent(new Event('scroll'));
    await waitFor(() => {
      expect(topOf(146)).toBe(0);
    });

    view.rerender(treeOf([upper(140), lower], null));

    expect(topOf(146)).toBe(0);
    expect(scrolled).toHaveBeenCalledWith(0, ROW * 40);
  });

  it('leaves the reader where they jumped to when rows land before the next frame', async () => {
    const view = render(treeOf([upper(100), lower], null));
    await filled();
    await nextFrame();

    listTop = -ROW * 105;
    view.rerender(treeOf([upper(140), lower], null));

    expect(scrolled).not.toHaveBeenCalled();
    expect(listTop).toBe(-ROW * 105);
  });

  it('keeps the row in view still when a shrinking list pulls the scroll up', async () => {
    const doing = { ...lower, issues: all.slice(140, 180) };
    listTop = -ROW * 45;
    const view = render(treeOf([upper(40), doing], null));
    await recorded();
    expect(topOf(146)).toBe(0);

    scrollEnd = ROW * 40;
    listTop = -scrollEnd;
    view.rerender(treeOf([upper(20), doing], null));

    expect(topOf(146)).toBe(0);
    expect(scrolled).toHaveBeenCalledWith(0, -ROW * 15);
  });

  it('leaves the view where it is when the reader folds a group', () => {
    const doing = { ...lower, issues: all.slice(140, 160) };
    const loadOf = (): StatusGroupLoad => upperLoad;
    listTop = -ROW * 45 - FOOT;
    const view = render(treeOf([upper(40), doing], null, loadOf));

    view.rerender(
      treeOf([upper(40), doing], null, loadOf, new Set([upper(40).key]))
    );

    expect(scrolled).not.toHaveBeenCalled();
  });
});

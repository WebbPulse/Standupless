/**
 * A long list draws only the rows near the viewport, holds the height of the
 * rest, always draws the focused row, and keeps the rows in view still when
 * rows are added above them.
 */

import { act, render } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { OrderedIssueRead } from '../../../api/issues';
import {
  defaultViewState,
  type IssueContext,
  type IssueGroup,
} from '../../../lib/issueView';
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
 * @returns The tree.
 */
const treeOf = (groups: IssueGroup[], store: RowFocusStore | null) => (
  <MemoryRouter>
    <IssueViewEnvContext.Provider value={env}>
      <RowFocusContext.Provider value={store}>
        <ListRows
          sections={groups.map((group) => ({ group, subs: null }))}
          collapsed={new Set()}
          onToggle={vi.fn()}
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
 * @returns The tree.
 */
const tree = (group: IssueGroup, store: RowFocusStore | null) =>
  treeOf([group], store);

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
  scrolled.mockReset();
  intoView.mockReset();
  vi.stubGlobal('innerHeight', 720);
  Element.prototype.scrollIntoView = intoView;
  document.documentElement.scrollBy = scrolled;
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
  it('draws the rows near the viewport and holds the rest open', async () => {
    const view = render(tree(todo(issues(60)), null));
    expect(windowOf(view.container).ids).toHaveLength(60);

    await nextFrame();

    const { ids, gaps } = windowOf(view.container);
    expect(ids).toHaveLength(40);
    expect(ids[0]).toBe('iss-1');
    expect(ids.length + gaps).toBe(60);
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
    await nextFrame();

    const { ids, gaps } = windowOf(view.container);
    expect(ids).toHaveLength(41);
    expect(ids).toContain('iss-55');
    expect(ids.length + gaps).toBe(60);
    expect(intoView).toHaveBeenCalled();
  });
});

describe('ListRows scroll anchoring', () => {
  it('keeps the row in view still when rows land above it', () => {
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

    view.rerender(tree(todo(issues(20)), null));

    expect(scrolled).toHaveBeenCalledWith(0, ROW * 5);
  });

  it('keeps the row in view still when a group above loads its next page', () => {
    const rowsOf = (piece: HTMLElement): number =>
      Number(piece.dataset['windowGap'] ?? piece.dataset['reservedRows'] ?? 1);
    vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(
      function (this: HTMLElement) {
        const pieces = [
          ...document.querySelectorAll<HTMLElement>(
            '[data-row-id], [data-window-gap], [data-reserved-rows]'
          ),
        ];
        const at = pieces.indexOf(this);
        if (at < 0) return rect(0, 0);
        const above = pieces
          .slice(0, at)
          .reduce((sum, piece) => sum + rowsOf(piece), 0);
        return rect(listTop + above * ROW, rowsOf(this) * ROW);
      }
    );
    const all = issues(160);
    const lower: IssueGroup = {
      ...todo(all.slice(140)),
      key: 'started:doing',
      label: 'Doing',
      category: 'started',
    };
    listTop = -ROW * 45;
    const view = render(treeOf([todo(all.slice(0, 40)), lower], null));

    view.rerender(treeOf([todo(all.slice(0, 140)), lower], null));

    expect(
      view.container.querySelector('[data-row-id="iss-146"]')
    ).not.toBeNull();
    expect(scrolled).toHaveBeenCalledWith(0, ROW * 100);
  });
});

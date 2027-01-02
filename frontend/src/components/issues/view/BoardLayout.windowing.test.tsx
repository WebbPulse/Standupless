/**
 * A long board column draws only the cards near the viewport, holds the height
 * of the rest and of the cards still to read, and always draws the focused
 * card and the card being dragged.
 */

import { act, fireEvent, render, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { OrderedIssueRead } from '../../../api/issues';
import { defaultViewState, type IssueContext } from '../../../lib/issueView';
import type { StatusGroupLoad } from '../../../lib/statusGroupLoading';
import { BoardLayout } from './BoardLayout';
import {
  createRowFocusStore,
  IssueViewEnvContext,
  RowFocusContext,
  type IssueViewEnv,
  type RowFocusStore,
} from './IssueViewContext';
import { CARD_GAP, runHeight } from './windowCards';

const COUNT = 200;
const SHORT = 60;
const TALL = 100;
const MEAN = (SHORT + TALL) / 2;

/**
 * How tall an issue's card stands: odd numbers short, even ones tall.
 *
 * @param id - The issue's id.
 * @returns Its height in pixels.
 */
const heightOf = (id: string): number =>
  Number(id.replace('iss-', '')) % 2 === 1 ? SHORT : TALL;

const issues: OrderedIssueRead[] = Array.from(
  { length: COUNT },
  (_, index) => ({
    id: `iss-${index + 1}`,
    workspace_id: 'ws-1',
    team_id: 'team-1',
    key: `ENG-${index + 1}`,
    number: index + 1,
    title: `Issue ${index + 1}`,
    body: null,
    status_id: 'st-todo',
    priority: 'none',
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
    created_at: '2026-12-01T00:00:00Z',
    updated_at: '2026-12-01T00:00:00Z',
  })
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
      id: 'st-doing',
      name: 'Doing',
      category: 'started',
      position: 1,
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
  state: { ...defaultViewState('board'), groupBy: 'status', showEmpty: true },
  context,
  forTeam: () => context,
  scaleFor: () => 'off',
  canEdit: true,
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

/** A paging with more to read. */
const paging: StatusGroupLoad = {
  requested: true,
  total: COUNT + 50,
  totalIsLowerBound: false,
  loadedCount: COUNT,
  hasMore: true,
  isFetching: false,
  error: null,
  fetchNext: vi.fn(),
};

/**
 * Renders the board.
 *
 * @param extra - What the view's environment carries besides the defaults.
 * @param store - The focus store, or null.
 * @returns The rendered board.
 */
const renderBoard = (
  extra: Partial<IssueViewEnv> = {},
  store: RowFocusStore | null = null
) =>
  render(
    <MemoryRouter>
      <IssueViewEnvContext.Provider value={{ ...env, ...extra }}>
        <RowFocusContext.Provider value={store}>
          <BoardLayout
            issues={issues}
            collapsed={new Set()}
            onToggle={vi.fn()}
            onStateChange={vi.fn()}
          />
        </RowFocusContext.Provider>
      </IssueViewEnvContext.Provider>
    </MemoryRouter>
  );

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
 * Scrolls the board and lets it measure.
 *
 * @param top - Where the columns' top edge sits against the viewport.
 */
const scrollTo = async (top: number): Promise<void> => {
  columnTop = top;
  window.dispatchEvent(new Event('scroll'));
  await nextFrame();
};

/** One column, by name. */
const column = (name: string): HTMLElement => {
  const found = document.querySelector<HTMLElement>(`ul[aria-label="${name}"]`);
  if (found === null) throw new Error(`no column named ${name}`);
  return found;
};

/** The ids of the cards the Todo column draws. */
const drawn = (): string[] =>
  [...column('Todo').querySelectorAll<HTMLElement>('[data-row-id]')].map(
    (card) => card.dataset['rowId'] ?? ''
  );

/**
 * The position and set size a drawn card announces.
 *
 * @param id - The card's issue id.
 * @returns Both, as the attributes hold them.
 */
const placeOf = (id: string): (string | null | undefined)[] => {
  const card = document.querySelector(`[data-row-id="${id}"]`);
  return [
    card?.getAttribute('aria-posinset'),
    card?.getAttribute('aria-setsize'),
  ];
};

/** How many cards the Todo column's spacers stand for. */
const held = (): number =>
  [...column('Todo').querySelectorAll<HTMLElement>('[data-window-gap]')].reduce(
    (sum, gap) => sum + Number(gap.dataset['windowGap']),
    0
  );

/** Where the columns' top edge sits against the viewport. */
let columnTop = 0;

const intoView = vi.fn();

beforeEach(() => {
  columnTop = 0;
  intoView.mockReset();
  vi.stubGlobal('innerHeight', 720);
  Element.prototype.scrollIntoView = intoView;
  vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(
    function (this: HTMLElement) {
      const id = this.dataset['rowId'];
      const height =
        id !== undefined ? heightOf(id) : this.tagName === 'UL' ? 5000 : 0;
      const top = this.tagName === 'UL' ? columnTop : 0;
      return new DOMRect(0, top, 320, height);
    }
  );
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('BoardLayout windowing', () => {
  it('draws the cards near the viewport and holds the rest open', async () => {
    renderBoard();
    await nextFrame();

    const cards = drawn();
    expect(cards[0]).toBe('iss-1');
    expect(cards.length).toBeGreaterThan(12);
    expect(cards.length).toBeLessThan(30);
    expect(cards.length + held()).toBe(COUNT);
  });

  it('holds each gap at the height of the cards it stands for', async () => {
    renderBoard();
    await nextFrame();
    const seen = drawn();

    await scrollTo(-6000);

    const gap = column('Todo').querySelector<HTMLElement>('[data-window-gap]');
    const rows = Number(gap?.dataset['windowGap']);
    expect(rows).toBeGreaterThan(seen.length);
    const expected = runHeight(
      issues
        .slice(0, rows)
        .map(({ id }) => (seen.includes(id) ? heightOf(id) : MEAN))
    );
    expect(Number.parseFloat(gap?.style.height ?? '')).toBeCloseTo(expected);
    expect(drawn()).not.toContain('iss-1');
    expect(drawn().length).toBeLessThan(40);
    expect(drawn().length + held()).toBe(COUNT);
  });

  it('announces real positions and the full size of a partly drawn column', async () => {
    renderBoard();
    await nextFrame();

    await scrollTo(-6000);

    const ids = drawn();
    expect(ids).not.toContain('iss-1');
    expect(ids.map(placeOf)).toEqual(
      ids.map((id) => [id.replace('iss-', ''), String(COUNT)])
    );
  });

  it('counts the cards still on the server, and says when it cannot', async () => {
    const board = renderBoard({ groupLoad: () => paging });
    await nextFrame();
    expect(placeOf('iss-2')).toEqual(['2', String(COUNT + 50)]);
    board.unmount();

    renderBoard({ groupLoad: () => ({ ...paging, totalIsLowerBound: true }) });
    await nextFrame();

    expect(placeOf('iss-2')).toEqual(['2', '-1']);
  });

  it('leaves the size of a swimlane cell unknown while its column has more', async () => {
    renderBoard({
      state: { ...env.state, subGroupBy: 'priority' },
      groupLoad: () => paging,
    });
    await nextFrame();

    expect(placeOf('iss-2')).toEqual(['2', '-1']);
  });

  it('draws the focused card and scrolls to it', async () => {
    renderBoard({}, createRowFocusStore('iss-150', null));
    await nextFrame();

    expect(drawn()).toContain('iss-150');
    expect(drawn().length + held()).toBe(COUNT);
    expect(intoView).toHaveBeenCalled();
  });

  it('keeps the card being dragged while the board scrolls past it', async () => {
    renderBoard();
    await nextFrame();
    const card = column('Todo').querySelector('[data-row-id="iss-1"]');
    if (card === null) throw new Error('the first card is not drawn');
    const dataTransfer = {
      setData: vi.fn(),
      getData: vi.fn(),
      setDragImage: vi.fn(),
      effectAllowed: 'all',
      dropEffect: 'none',
    };
    fireEvent.dragStart(card, { dataTransfer });

    await scrollTo(-6000);

    expect(card.isConnected).toBe(true);
    expect(drawn()).toContain('iss-1');
    expect(drawn()).not.toContain('iss-2');

    fireEvent.dragEnd(card, { dataTransfer });
    await nextFrame();

    expect(drawn()).not.toContain('iss-1');
  });

  it('keeps the card holding the browser focus until focus leaves it', async () => {
    renderBoard();
    await nextFrame();
    const link = column('Todo').querySelector<HTMLElement>(
      '[data-row-id="iss-1"] a'
    );
    if (link === null) throw new Error('the first card has no link');
    act(() => {
      link.focus();
    });

    await scrollTo(-6000);

    expect(document.activeElement).toBe(link);
    expect(drawn()).toContain('iss-1');
    expect(drawn()).not.toContain('iss-2');

    act(() => {
      link.blur();
    });

    await waitFor(() => {
      expect(drawn()).not.toContain('iss-1');
    });
  });

  it('moves the drop slot to the column whose gap a drag is over', async () => {
    renderBoard();
    await nextFrame();
    const card = column('Todo').querySelector('[data-row-id="iss-1"]');
    if (card === null) throw new Error('the first card is not drawn');
    const dataTransfer = {
      setData: vi.fn(),
      getData: vi.fn(),
      setDragImage: vi.fn(),
      effectAllowed: 'all',
      dropEffect: 'none',
    };
    fireEvent.dragStart(card, { dataTransfer });
    fireEvent.dragOver(column('Doing'), { dataTransfer });
    expect(
      column('Doing').querySelector('[data-drop-placeholder]')
    ).not.toBeNull();

    const gap = column('Todo').querySelector('[data-window-gap]');
    if (gap === null) throw new Error('the column has no gap');
    fireEvent.dragOver(gap, { dataTransfer, clientY: 10 });

    expect(column('Doing').querySelector('[data-drop-placeholder]')).toBeNull();
    expect(
      column('Todo').querySelector('[data-drop-placeholder]')
    ).not.toBeNull();
  });
});

describe('BoardLayout reserved space', () => {
  /** The height of the Todo column's foot, in pixels. */
  const footHeight = (): number =>
    Number.parseFloat(
      column('Todo').querySelector<HTMLElement>('[data-reserved-rows]')?.style
        .height ?? ''
    );

  it('holds the cards a column has not read yet', async () => {
    renderBoard({
      groupLoad: (key) => (key.includes('todo') ? paging : undefined),
    });
    await nextFrame();

    expect(footHeight()).toBeCloseTo(MEAN * 50 + CARD_GAP * 49);
  });

  it('holds them in the column counted for a board read as one query', async () => {
    renderBoard({
      listLoad: { ...paging, unread: { 'st-todo': 50, 'st-doing': 0 } },
    });
    await nextFrame();

    expect(footHeight()).toBeCloseTo(MEAN * 50 + CARD_GAP * 49);
    expect(column('Doing').querySelector('[data-group-foot]')).toBeNull();
    expect(document.querySelectorAll('[data-group-foot]')).toHaveLength(1);
  });

  it('keeps one foot under the board when the columns were not counted', async () => {
    renderBoard({ listLoad: { ...paging, unread: null } });
    await nextFrame();

    const feet = [...document.querySelectorAll('[data-group-foot]')];
    expect(feet).toHaveLength(1);
    expect(feet[0]?.closest('ul')).toBeNull();
  });
});

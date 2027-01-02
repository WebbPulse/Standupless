/**
 * Windows a long issue list: each group's list draws only the rows near the
 * viewport and holds the height of the rest in spacers, so the page holds a
 * bounded number of rows however many have loaded. Every list row is one
 * `--spacing-row` tall, so a row's place follows from its index alone.
 *
 * The row the keyboard focus sits on is always drawn, even out of the window,
 * so the view can scroll to it. Rows added above the reader, as a group with
 * only a floor for its total reads more, keep the rows in view where they
 * are: the list holds its own scroll anchor rather than relying on the
 * browser's, which WebKit lacks.
 */

import {
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  useSyncExternalStore,
} from 'react';
import { RowFocusContext } from './IssueViewContext';

/** How many rows past each edge of the viewport a window draws. */
export const WINDOW_OVERSCAN_ROWS = 20;

/** The row height to assume where the `--spacing-row` token cannot be read. */
const FALLBACK_ROW_HEIGHT = 36;

/** A run of row indexes, `start` inclusive and `end` exclusive. */
export interface RowRange {
  start: number;
  end: number;
}

/** One piece of a windowed list: a run of rows drawn, or a gap held open. */
export type WindowPiece =
  { kind: 'rows'; start: number; end: number } | { kind: 'gap'; rows: number };

/** Where a list sits against the viewport, for {@link rowWindow}. */
export interface WindowPlace {
  /** The list's top edge, relative to the viewport's top, in pixels. */
  top: number;
  /** One row's height in pixels. */
  rowHeight: number;
  /** The viewport's height in pixels. */
  viewportHeight: number;
  /** How many rows the list holds. */
  count: number;
  /** How many rows past each edge to draw as well. */
  overscan: number;
}

/**
 * The rows of a list that fall within the viewport, widened by the overscan.
 * A list wholly above or below the viewport draws an empty run.
 *
 * @param place - Where the list sits and how its rows measure.
 * @returns The run of rows to draw.
 */
export const rowWindow = (place: WindowPlace): RowRange => {
  const { top, rowHeight, viewportHeight, count, overscan } = place;
  const height = rowHeight > 0 ? rowHeight : FALLBACK_ROW_HEIGHT;
  const clamp = (value: number, low: number): number =>
    Math.min(count, Math.max(low, value));
  const start = clamp(Math.floor(-top / height) - overscan, 0);
  const end = clamp(
    Math.ceil((viewportHeight - top) / height) + overscan,
    start
  );
  return { start, end };
};

/**
 * The pieces a windowed list draws: the window's rows, each pinned row that
 * falls outside the window, and gaps for every row between.
 *
 * @param range - The window, or null to draw every row; a window reaching
 *   past the rows held is cut to them.
 * @param count - How many rows the list holds.
 * @param pins - Rows to draw wherever they fall; an index the list does not
 *   hold is ignored.
 * @returns The pieces in order, covering every row once.
 */
export const windowPiecesWith = (
  range: RowRange | null,
  count: number,
  pins: readonly number[]
): WindowPiece[] => {
  if (range === null)
    return count > 0 ? [{ kind: 'rows', start: 0, end: count }] : [];
  const start = Math.min(range.start, count);
  const end = Math.min(range.end, count);
  const runs: RowRange[] = [];
  if (end > start) runs.push({ start, end });
  for (const pin of new Set(pins)) {
    if (pin >= 0 && pin < count && (pin < start || pin >= end)) {
      runs.push({ start: pin, end: pin + 1 });
    }
  }
  runs.sort((a, b) => a.start - b.start);
  const pieces: WindowPiece[] = [];
  let at = 0;
  for (const run of runs) {
    if (run.start > at) pieces.push({ kind: 'gap', rows: run.start - at });
    pieces.push({ kind: 'rows', start: run.start, end: run.end });
    at = run.end;
  }
  if (count > at) pieces.push({ kind: 'gap', rows: count - at });
  return pieces;
};

/**
 * The pieces a windowed list draws with at most one pinned row.
 *
 * @param range - The window, or null to draw every row.
 * @param count - How many rows the list holds.
 * @param pinned - A row to draw wherever it falls, or null.
 * @returns The pieces in order, covering every row once.
 */
export const windowPieces = (
  range: RowRange | null,
  count: number,
  pinned: number | null
): WindowPiece[] =>
  windowPiecesWith(range, count, pinned === null ? [] : [pinned]);

/**
 * One list row's height in pixels, from the `--spacing-row` token in force on
 * the element.
 *
 * @param node - An element inside the list.
 * @returns The row height.
 */
const rowHeightOf = (node: Element): number => {
  const value = Number.parseFloat(
    getComputedStyle(node).getPropertyValue('--spacing-row')
  );
  return Number.isFinite(value) && value > 0 ? value : FALLBACK_ROW_HEIGHT;
};

/** What {@link useRowWindow} hands back. */
export interface RowWindow {
  /** Attach to the list element whose rows are windowed. */
  ref: (node: HTMLElement | null) => void;
  /** The rows to draw, or null to draw every row. */
  range: RowRange | null;
  /** The list element, once attached. */
  node: HTMLElement | null;
}

/**
 * Tracks which of a list's rows are near the viewport, measuring again on
 * every scroll of any scroller and every resize, at most once a frame. The
 * first measurement runs before the list is painted, and until it has run only
 * the first rows are drawn, so regrouping a long list never builds every row.
 * Draws every row while windowing is off and where the page has no layout to
 * measure.
 *
 * @param count - How many rows the list holds.
 * @param enabled - False to draw every row, as during a drag.
 * @returns The list's ref, its window and its element.
 */
export const useRowWindow = (count: number, enabled: boolean): RowWindow => {
  const [node, setNode] = useState<HTMLElement | null>(null);
  const [range, setRange] = useState<RowRange | null | undefined>(undefined);
  const ref = useCallback((next: HTMLElement | null) => {
    setNode(next);
  }, []);

  useLayoutEffect(() => {
    if (!enabled || node === null) return undefined;
    let frame = 0;
    const measure = (): void => {
      frame = 0;
      const rect = node.getBoundingClientRect();
      if (rect.height === 0) {
        setRange(null);
        return;
      }
      const next = rowWindow({
        top: rect.top,
        rowHeight: rowHeightOf(node),
        viewportHeight: window.innerHeight,
        count,
        overscan: WINDOW_OVERSCAN_ROWS,
      });
      setRange((held) =>
        held?.start === next.start && held.end === next.end ? held : next
      );
    };
    const schedule = (): void => {
      if (frame === 0) frame = requestAnimationFrame(measure);
    };
    // eslint-disable-next-line react-x/set-state-in-effect -- the list must be measured before it is painted, and only a layout effect can
    measure();
    window.addEventListener('scroll', schedule, {
      capture: true,
      passive: true,
    });
    window.addEventListener('resize', schedule);
    return () => {
      if (frame !== 0) cancelAnimationFrame(frame);
      window.removeEventListener('scroll', schedule, { capture: true });
      window.removeEventListener('resize', schedule);
    };
  }, [node, enabled, count]);

  const drawn =
    range === undefined
      ? { start: 0, end: Math.min(count, WINDOW_OVERSCAN_ROWS) }
      : range;
  return { ref, range: enabled ? drawn : null, node };
};

/** A subscription for a view with no focus store, which never changes. */
const noSubscribe = (): (() => void) => () => undefined;

/**
 * The index of the focused row when it is one of the given rows but falls
 * outside the window, so the list draws it anyway. Re-renders only when that
 * answer changes, not on every focus move.
 *
 * @param ids - The list's row ids, in order.
 * @param range - The window, or null when every row is drawn.
 * @returns The index to pin, or null.
 */
export const usePinnedFocus = (
  ids: readonly string[],
  range: RowRange | null
): number | null => {
  const store = useContext(RowFocusContext);
  const subscribe = store?.subscribe ?? noSubscribe;
  const pinned = (): number => {
    if (range === null) return -1;
    const id = store?.focusedId() ?? null;
    if (id === null) return -1;
    const index = ids.indexOf(id);
    return index >= range.start && index < range.end ? -1 : index;
  };
  const index = useSyncExternalStore(subscribe, pinned, pinned);
  return index < 0 ? null : index;
};

/**
 * Scrolls a pinned row into view when the focus moves to it from elsewhere,
 * so focus moved past the window by the keyboard lands on a visible row. A
 * row the reader scrolls away from keeps the focus and is still drawn, but the
 * view stays where the reader took it.
 *
 * @param node - The list element.
 * @param ids - The list's row ids, in order.
 * @param range - The window, or null when every row is drawn.
 * @param id - The pinned row's id, or null.
 */
export const useRevealPinned = (
  node: HTMLElement | null,
  ids: readonly string[],
  range: RowRange | null,
  id: string | null
): void => {
  const store = useContext(RowFocusContext);
  const drawn = useRef({ ids, range });
  const unseen = useRef(store?.focusedId() ?? null);

  useLayoutEffect(() => {
    drawn.current = { ids, range };
  });

  useLayoutEffect(() => {
    if (store === null) return undefined;
    let last = store.focusedId();
    return store.subscribe(() => {
      const next = store.focusedId();
      if (next === last) return;
      last = next;
      const { ids: held, range: shown } = drawn.current;
      const index = next === null ? -1 : held.indexOf(next);
      const outside =
        shown !== null &&
        index >= 0 &&
        (index < shown.start || index >= shown.end);
      unseen.current = outside ? next : null;
    });
  }, [store]);

  useLayoutEffect(() => {
    if (node === null || range === null) return;
    const wanted = unseen.current;
    unseen.current = null;
    if (id === null || id !== wanted) return;
    const row = node.querySelector<HTMLElement>(
      `[data-row-id="${CSS.escape(id)}"]`
    );
    if (typeof row?.scrollIntoView === 'function') {
      row.scrollIntoView({ block: 'nearest' });
    }
  }, [node, range, id]);
};

/**
 * The element that scrolls a node: its nearest ancestor that scrolls on the
 * vertical axis, or the document's scroller.
 *
 * @param node - The node.
 * @returns The scroller.
 */
const scrollerOf = (node: HTMLElement): Element => {
  for (let at = node.parentElement; at !== null; at = at.parentElement) {
    const { overflowY } = getComputedStyle(at);
    if (overflowY === 'auto' || overflowY === 'scroll') return at;
  }
  return document.scrollingElement ?? document.documentElement;
};

/**
 * Reads {@link scrollerOf} for a list, walking its ancestors once and again
 * only after the window resizes, where a breakpoint can change what scrolls.
 * A list changes layout far more often than that, and each walk reads the
 * computed style of every ancestor.
 *
 * @param node - The list, or null before it is attached.
 * @returns A function that answers what scrolls the given node.
 */
const useScroller = (
  node: HTMLElement | null
): ((of: HTMLElement) => Element) => {
  const held = useRef<{ node: HTMLElement; scroller: Element } | null>(null);

  useEffect(() => {
    if (node === null) return undefined;
    const forget = (): void => {
      held.current = null;
    };
    window.addEventListener('resize', forget);
    return () => {
      forget();
      window.removeEventListener('resize', forget);
    };
  }, [node]);

  return useCallback((of: HTMLElement): Element => {
    if (held.current?.node !== of) {
      held.current = { node: of, scroller: scrollerOf(of) };
    }
    return held.current.scroller;
  }, []);
};

/** A row the reader can see, where its top sat, and how far down the list was scrolled. */
interface Anchor {
  id: string;
  top: number;
  scrollTop: number;
}

/**
 * The first row whose bottom is below the scroller's top edge.
 *
 * @param node - The list.
 * @param scroller - What scrolls it.
 * @returns The row and its top, or null when no row is in view.
 */
const anchorIn = (node: HTMLElement, scroller: Element): Anchor | null => {
  const edge =
    scroller === document.scrollingElement
      ? 0
      : scroller.getBoundingClientRect().top;
  for (const row of node.querySelectorAll<HTMLElement>('[data-row-id]')) {
    const rect = row.getBoundingClientRect();
    if (rect.bottom > edge) {
      const id = row.dataset['rowId'];
      return id === undefined
        ? null
        : { id, top: rect.top, scrollTop: scroller.scrollTop };
    }
  }
  return null;
};

/**
 * How far the reader has scrolled since a row was remembered. A list that
 * shrank to less than where they were is pulled up by the browser, which is
 * not their scrolling and counts for nothing.
 *
 * @param scroller - What scrolls the list.
 * @param from - How far down it was scrolled then.
 * @returns The distance in pixels, negative for upwards.
 */
const scrolledSince = (scroller: Element, from: number): number => {
  const end = scroller.scrollHeight - scroller.clientHeight;
  return scroller.scrollTop - Math.min(from, end);
};

/**
 * Keeps the rows in view still when the list's layout changes under the
 * reader: before the change it remembers the first row in view, and after it
 * scrolls by however far that row moved. A group growing above the reader then
 * leaves the reader's rows where they were. A change the reader made, such as
 * folding a group, moves nothing, so what they clicked stays under the pointer.
 *
 * The row is remembered again on every scroll and whenever rows are drawn or
 * dropped, since a long jump lands where no row is drawn yet. Rows can also
 * land between a scroll and the frame that reports it, so the distance scrolled
 * since then is left out, or the reader would be carried back to where they
 * were.
 *
 * A list at its very top stays there, as with the browser's own anchoring.
 * Groups are read separately, so on opening a lower group can land first and
 * must not carry the reader down with it when the ones above it arrive.
 *
 * @param node - The list, which should set `overflow-anchor: none` so the
 *   browser's own anchoring does not move it twice.
 * @param layout - A value that changes whenever the height of the list may,
 *   as rows are read or a group's foot comes and goes.
 * @param choices - A value that changes whenever the reader folds or regroups
 *   the list.
 */
export const useScrollAnchor = (
  node: HTMLElement | null,
  layout: string,
  choices: string
): void => {
  const anchor = useRef<Anchor | null>(null);
  const chosen = useRef(choices);
  const scrollerFor = useScroller(node);

  useEffect(() => {
    if (node === null) return undefined;
    let frame = 0;
    const record = (): void => {
      frame = 0;
      anchor.current = anchorIn(node, scrollerFor(node));
    };
    const schedule = (): void => {
      if (frame === 0) frame = requestAnimationFrame(record);
    };
    record();
    const drawn = new MutationObserver(record);
    drawn.observe(node, { childList: true, subtree: true });
    window.addEventListener('scroll', schedule, {
      capture: true,
      passive: true,
    });
    return () => {
      if (frame !== 0) cancelAnimationFrame(frame);
      drawn.disconnect();
      window.removeEventListener('scroll', schedule, { capture: true });
    };
  }, [node, scrollerFor]);

  useLayoutEffect(() => {
    const kept = chosen.current === choices;
    chosen.current = choices;
    if (node === null) return;
    const scroller = scrollerFor(node);
    const last = anchor.current;
    if (kept && last !== null && scroller.scrollTop > 0) {
      const row = node.querySelector<HTMLElement>(
        `[data-row-id="${CSS.escape(last.id)}"]`
      );
      const moved =
        row === null
          ? 0
          : row.getBoundingClientRect().top -
            last.top +
            scrolledSince(scroller, last.scrollTop);
      if (Math.abs(moved) >= 1 && 'scrollBy' in scroller) {
        scroller.scrollBy(0, moved);
      }
    }
    anchor.current = anchorIn(node, scroller);
  }, [node, layout, choices, scrollerFor]);
};

/**
 * Draws a long issue list or board a viewport at a time. The first commit
 * draws only what fills the screen, so the page's reads start and its first
 * rows paint without waiting on every row of a large team. The rest is drawn
 * in small chunks while the browser is idle, until every row is in the page
 * again, so find in page, the end to end ready marker and any row a test or a
 * person looks for still turn up. Group headers and counts read the full
 * rows and never wait on the fill.
 *
 * A drag, or the keyboard focus reaching a row not drawn yet, draws the rest
 * at once, so a drop slot or a focused row is never missing.
 */

import {
  startTransition,
  useContext,
  useEffect,
  useLayoutEffect,
  useState,
  useSyncExternalStore,
} from 'react';
import { RowFocusContext } from './IssueViewContext';

/** How many list rows the first commit draws, more than a tall screen holds. */
export const FIRST_PAINT_ROWS = 60;

/** How many more list rows each idle moment draws. */
export const FILL_ROWS_STEP = 60;

/** How many cards each board cell draws on the first commit. */
export const FIRST_PAINT_CARDS = 12;

/** How many more cards each board cell draws in each idle moment. */
export const FILL_CARDS_STEP = 12;

/** The longest wait for an idle moment before the next chunk is drawn anyway. */
export const FILL_IDLE_TIMEOUT_MS = 200;

/**
 * Runs a callback when the browser is next idle, or on the next task where
 * idle callbacks are not supported.
 *
 * @param run - What to run.
 * @returns A call that cancels it.
 */
const whenIdle = (run: () => void): (() => void) => {
  if ('requestIdleCallback' in globalThis) {
    const handle = globalThis.requestIdleCallback(run, {
      timeout: FILL_IDLE_TIMEOUT_MS,
    });
    return () => {
      globalThis.cancelIdleCallback(handle);
    };
  }
  const handle = globalThis.setTimeout(run, 0);
  return () => {
    globalThis.clearTimeout(handle);
  };
};

/** How far a progressive render has drawn. */
export interface ProgressiveLimit {
  /** How many items to draw, never more than the total. */
  limit: number;
  /** True once every item is drawn and stays drawn. */
  complete: boolean;
}

/**
 * How many of `total` items to draw. Starts at `first`, grows by `step` each
 * idle moment until it covers the total, and never shrinks, so rows drawn
 * once stay drawn when the data changes under them. Once `drawAll` has been
 * true the limit covers every item from then on.
 *
 * @param total - How many items there are now.
 * @param first - How many the first commit draws.
 * @param step - How many more each idle moment draws.
 * @param drawAll - True to draw every item at once.
 * @returns The limit and whether it covers everything for good.
 */
export const useProgressiveLimit = (
  total: number,
  first: number,
  step: number,
  drawAll: boolean
): ProgressiveLimit => {
  const [drawn, setDrawn] = useState(first);
  const [all, setAll] = useState(drawAll);
  if (drawAll && !all) setAll(true);
  const settled = all || drawAll;
  const pending = !settled && drawn < total;

  useEffect(() => {
    if (!pending) return undefined;
    return whenIdle(() => {
      startTransition(() => {
        setDrawn((held) => held + step);
      });
    });
  }, [pending, drawn, step]);

  return settled
    ? { limit: total, complete: true }
    : { limit: Math.min(drawn, total), complete: false };
};

/** One group's rows, in order, for {@link progressiveLimits}. */
export interface ProgressiveGroup {
  /** The group's key. */
  key: string;
  /** Its row ids, in order. */
  ids: readonly string[];
}

/**
 * Shares a progressive limit between groups. Each group first keeps every row
 * it has drawn, so rows landing in a group above never take a lower group's
 * rows out of the page; what is left of the limit then goes to the groups from
 * the top down. The groups together may draw more than the limit when the rows
 * already drawn exceed it.
 *
 * @param groups - The groups, top down.
 * @param limit - How many rows the groups share.
 * @param drawn - The ids of the rows drawn last.
 * @returns How many rows each group draws, by its key.
 */
export const progressiveLimits = (
  groups: readonly ProgressiveGroup[],
  limit: number,
  drawn: ReadonlySet<string>
): Map<string, number> => {
  const limits = new Map<string, number>();
  let budget = limit;
  for (const { key, ids } of groups) {
    const kept = ids.reduce(
      (last, id, index) => (drawn.has(id) ? index + 1 : last),
      0
    );
    limits.set(key, kept);
    budget -= kept;
  }
  for (const { key, ids } of groups) {
    if (budget <= 0) break;
    const kept = limits.get(key) ?? 0;
    const more = Math.min(budget, ids.length - kept);
    limits.set(key, kept + more);
    budget -= more;
  }
  return limits;
};

/**
 * Whether the view's keyboard focus sits on a row that is not drawn. Reads
 * the view's focus store as a boolean, so the list re-renders only when the
 * answer flips, not on every focus move.
 *
 * @param isDrawn - Whether a row id is drawn now.
 * @returns True when the focused row is not drawn.
 */
export const useFocusBeyondDrawn = (
  isDrawn: (id: string) => boolean
): boolean => {
  const store = useContext(RowFocusContext);
  const subscribe = store?.subscribe ?? noSubscribe;
  const beyond = (): boolean => {
    const id = store?.focusedId() ?? null;
    return id !== null && !isDrawn(id);
  };
  return useSyncExternalStore(subscribe, beyond, beyond);
};

/** A subscription for a view with no focus store, which never changes. */
const noSubscribe = (): (() => void) => () => undefined;

/**
 * Scrolls the focused row into view once a progressive render has drawn the
 * rest because the focus moved past what it had drawn, since the view's own
 * scroll ran before that row existed.
 *
 * @param revealed - True once the rest was drawn for the focus.
 */
export const useScrollFocusedIntoView = (revealed: boolean): void => {
  const store = useContext(RowFocusContext);
  useLayoutEffect(() => {
    if (!revealed) return;
    const id = store?.focusedId() ?? null;
    if (id === null) return;
    const row = document.querySelector<HTMLElement>(
      `[data-row-id="${CSS.escape(id)}"]`
    );
    if (typeof row?.scrollIntoView === 'function') {
      row.scrollIntoView({ block: 'nearest' });
    }
  }, [revealed, store]);
};

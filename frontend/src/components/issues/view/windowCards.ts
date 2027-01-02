/**
 * Windows a long board column: each column draws only the cards near the
 * viewport and holds the height of the rest in spacers, so the page holds a
 * bounded number of cards however many have loaded. Cards differ in height, so
 * each one is measured while it is drawn, and a card never drawn stands at the
 * average height of the first cards measured. That average is settled once and
 * kept, so the space held for cards not drawn yet does not drift while the
 * board scrolls.
 */

import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type FocusEvent,
} from 'react';
import type { RowRange } from './windowRows';

/** How far past each edge of the viewport a column draws cards, in pixels. */
export const WINDOW_OVERSCAN_PX = 800;

/** How many cards a column draws before it has been measured. */
export const FIRST_PAINT_CARDS = 12;

/** The space between two cards in a column, in pixels. */
export const CARD_GAP = 6;

/** The card height to assume before any card has been measured, in pixels. */
export const FALLBACK_CARD_HEIGHT = 76;

/** The measured heights of a board's cards, shared by its columns. */
export class CardHeights {
  private readonly held = new Map<string, number>();

  private average: number | null = null;

  /** The height a card not measured yet is taken to have. */
  get estimate(): number {
    return this.average ?? FALLBACK_CARD_HEIGHT;
  }

  /**
   * Records the heights of cards drawn now. The first cards recorded settle
   * the estimate.
   *
   * @param cards - Each card's id and height; a card with no height is skipped.
   */
  record(cards: readonly (readonly [string, number])[]): void {
    const measured = cards.filter(([, height]) => height > 0);
    for (const [id, height] of measured) this.held.set(id, height);
    if (this.average === null && measured.length > 0) {
      this.average =
        measured.reduce((sum, [, height]) => sum + height, 0) / measured.length;
    }
  }

  /**
   * One card's height.
   *
   * @param id - The card's issue id.
   * @returns Its measured height, or the estimate.
   */
  of(id: string): number {
    return this.held.get(id) ?? this.estimate;
  }
}

/**
 * The space a run of cards takes up, with the gaps between them.
 *
 * @param heights - The cards' heights.
 * @returns The height in pixels, zero for no cards.
 */
export const runHeight = (heights: readonly number[]): number =>
  heights.length === 0
    ? 0
    : heights.reduce((sum, height) => sum + height, 0) +
      CARD_GAP * (heights.length - 1);

/** Where a column sits against the viewport, for {@link cardWindow}. */
export interface CardPlace {
  /** The column's top edge, relative to the viewport's top, in pixels. */
  top: number;
  /** The viewport's height in pixels. */
  viewportHeight: number;
  /** Each card's height, in order. */
  heights: readonly number[];
  /** How far past each edge to draw as well, in pixels. */
  overscan: number;
}

/**
 * The cards of a column that fall within the viewport, widened by the
 * overscan. A column wholly above or below it draws an empty run.
 *
 * @param place - Where the column sits and how its cards measure.
 * @returns The run of cards to draw.
 */
export const cardWindow = (place: CardPlace): RowRange => {
  const { top, viewportHeight, heights, overscan } = place;
  let edge = top;
  let start = heights.length;
  let end = heights.length;
  for (const [index, height] of heights.entries()) {
    const bottom = edge + height;
    if (start === heights.length && bottom >= -overscan) start = index;
    if (edge > viewportHeight + overscan) {
      end = index;
      break;
    }
    edge = bottom + CARD_GAP;
  }
  return { start: Math.min(start, end), end };
};

/** What {@link useCardWindow} hands back. */
export interface CardWindow {
  /** Attach to the column element whose cards are windowed. */
  ref: (node: HTMLElement | null) => void;
  /** The cards to draw, or null to draw every card. */
  range: RowRange | null;
  /** The height a card not measured yet is taken to have. */
  estimate: number;
  /** The column element, once attached. */
  node: HTMLElement | null;
}

/** A column's window and the estimate its spacers are drawn with. */
interface Measured {
  range: RowRange | null;
  estimate: number;
}

/**
 * Whether two measurements draw the same column.
 *
 * @param a - One measurement.
 * @param b - The other.
 * @returns True when the window and the estimate agree.
 */
const sameMeasure = (a: Measured, b: Measured): boolean =>
  a.estimate === b.estimate &&
  (a.range === null || b.range === null
    ? a.range === b.range
    : a.range.start === b.range.start && a.range.end === b.range.end);

/**
 * Tracks which of a column's cards are near the viewport, measuring again on
 * every scroll of any scroller, every resize and every render of the column,
 * at most once a frame. Draws the first cards until the column has been
 * measured, and every card where the page has no layout to measure.
 *
 * @param ids - The column's card ids, in order.
 * @param heights - The board's card heights, which the column adds to.
 * @returns The column's ref, its window and its element.
 */
export const useCardWindow = (
  ids: readonly string[],
  heights: CardHeights
): CardWindow => {
  const [node, setNode] = useState<HTMLElement | null>(null);
  const [measured, setMeasured] = useState<Measured>(() => ({
    range: { start: 0, end: FIRST_PAINT_CARDS },
    estimate: heights.estimate,
  }));
  const ref = useCallback((next: HTMLElement | null) => {
    setNode(next);
  }, []);
  const latest = useRef({ ids, heights });
  const frame = useRef(0);

  const schedule = useCallback((): void => {
    if (node === null || frame.current !== 0) return;
    frame.current = requestAnimationFrame(() => {
      frame.current = 0;
      const { ids: held, heights: known } = latest.current;
      const rect = node.getBoundingClientRect();
      if (rect.height > 0) {
        known.record(
          [...node.querySelectorAll<HTMLElement>(':scope > [data-row-id]')].map(
            (card) => [
              card.dataset['rowId'] ?? '',
              card.getBoundingClientRect().height,
            ]
          )
        );
      }
      const next: Measured = {
        range:
          rect.height > 0
            ? cardWindow({
                top: rect.top,
                viewportHeight: window.innerHeight,
                heights: held.map((id) => known.of(id)),
                overscan: WINDOW_OVERSCAN_PX,
              })
            : null,
        estimate: known.estimate,
      };
      setMeasured((last) => (sameMeasure(last, next) ? last : next));
    });
  }, [node]);

  useLayoutEffect(() => {
    latest.current = { ids, heights };
    schedule();
  });

  useLayoutEffect(() => {
    window.addEventListener('scroll', schedule, {
      capture: true,
      passive: true,
    });
    window.addEventListener('resize', schedule);
    return () => {
      if (frame.current !== 0) cancelAnimationFrame(frame.current);
      frame.current = 0;
      window.removeEventListener('scroll', schedule, { capture: true });
      window.removeEventListener('resize', schedule);
    };
  }, [schedule]);

  return { ref, node, ...measured };
};

/** How long focus may be on its way elsewhere before its card is let go, in ms. */
const FOCUS_SETTLE_MS = 100;

/** The focus handlers a windowed card passes to its element. */
export interface CardFocusHandlers {
  onFocus: () => void;
  onBlur: (event: FocusEvent) => void;
}

/** What {@link useHeldFocus} hands back. */
export interface HeldFocus {
  /** The card holding the browser's focus, or null. */
  id: string | null;
  /** Makes the handlers for one card. */
  handlersFor: (id: string) => CardFocusHandlers;
}

/**
 * Tracks which card holds the browser's focus, so a column can keep it drawn
 * however far the board scrolls. React carries focus events out of portals, so
 * a card also counts as focused while a picker it opened is. A card is let go
 * a moment after focus leaves it, which covers focus moving between a card's
 * own controls, and is kept while the window itself is in the background.
 *
 * @returns The card's id and the handlers each card takes.
 */
export const useHeldFocus = (): HeldFocus => {
  const [id, setId] = useState<string | null>(null);
  const timer = useRef<number | undefined>(undefined);

  useEffect(
    () => () => {
      window.clearTimeout(timer.current);
    },
    []
  );

  const handlersFor = (card: string): CardFocusHandlers => ({
    onFocus: () => {
      window.clearTimeout(timer.current);
      setId(card);
    },
    onBlur: (event) => {
      if (document.activeElement === event.target) return;
      window.clearTimeout(timer.current);
      timer.current = window.setTimeout(() => {
        setId(null);
      }, FOCUS_SETTLE_MS);
    },
  });

  return { id, handlersFor };
};

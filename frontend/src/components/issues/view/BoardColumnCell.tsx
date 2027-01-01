/**
 * One cell of the board: a column's cards, or one swimlane's share of them.
 * Draws the cards near the viewport and holds the height of the rest in
 * spacers. The focused card, the card holding the browser's focus and the card
 * a drag started on are always drawn, so the keyboard can scroll to the first,
 * Tab carries on from the second and the browser never loses the source of the
 * third.
 */

import React, { useMemo } from 'react';
import type { OrderedIssueRead } from '../../../api/issues';
import {
  FALLBACK_CARD_HEIGHT,
  runHeight,
  useCardWindow,
  useHeldFocus,
  type CardFocusHandlers,
  type CardHeights,
} from './windowCards';
import {
  usePinnedFocus,
  useRevealPinned,
  windowPiecesWith,
} from './windowRows';

/** Props for {@link BoardColumnCell}. */
export interface BoardColumnCellProps {
  /** The cell's accessible name. */
  label: string;
  /** The cell's cards, in order. */
  issues: readonly OrderedIssueRead[];
  /** The board's card heights. */
  heights: CardHeights;
  /** The issue a drag started on in this cell, or null. */
  draggedId: string | null;
  /** Where the drop placeholder stands, or null when it is not in this cell. */
  slot: number | null;
  /** The drop placeholder. */
  placeholder: React.ReactNode;
  /** Draws one card at its index, which passes on the focus handlers given. */
  renderCard: (
    issue: OrderedIssueRead,
    index: number,
    focusHandlers: CardFocusHandlers
  ) => React.ReactNode;
  /**
   * Draws what follows the cards, told the height to hold open for a number of
   * cards still to read.
   */
  renderFoot: (heightFor: (cards: number) => number) => React.ReactNode;
  onDragOver: (event: React.DragEvent) => void;
  /** Makes the drag handler of a spacer from its first card and card count. */
  onDragOverGap: (
    index: number,
    cards: number
  ) => (event: React.DragEvent) => void;
  onDrop: (event: React.DragEvent) => void;
  className: string;
}

/** One cell of the board. */
export const BoardColumnCell: React.FC<BoardColumnCellProps> = ({
  label,
  issues,
  heights,
  draggedId,
  slot,
  placeholder,
  renderCard,
  renderFoot,
  onDragOver,
  onDragOverGap,
  onDrop,
  className,
}) => {
  const ids = useMemo(() => issues.map((issue) => issue.id), [issues]);
  const view = useCardWindow(ids, heights);
  const pinned = usePinnedFocus(ids, view.range);
  useRevealPinned(
    view.node,
    ids,
    view.range,
    pinned === null ? null : (ids[pinned] ?? null)
  );
  const heldFocus = useHeldFocus();
  const pins = [
    pinned ?? -1,
    ...[draggedId, heldFocus.id].map((id) =>
      id === null ? -1 : ids.indexOf(id)
    ),
  ];
  const estimate = view.estimate > 0 ? view.estimate : FALLBACK_CARD_HEIGHT;
  const drawn: React.ReactNode[] = [];
  let at = 0;
  for (const piece of windowPiecesWith(view.range, ids.length, pins)) {
    if (piece.kind === 'gap') {
      if (slot === at) {
        drawn.push(
          <React.Fragment key="placeholder">{placeholder}</React.Fragment>
        );
      }
      drawn.push(
        <li
          key={`gap-${ids[at] ?? ''}`}
          aria-hidden="true"
          data-window-gap={piece.rows}
          className="shrink-0"
          style={{
            height: runHeight(
              ids.slice(at, at + piece.rows).map((id) => heights.of(id))
            ),
          }}
          onDragOver={onDragOverGap(at, piece.rows)}
        />
      );
      at += piece.rows;
      continue;
    }
    for (const issue of issues.slice(piece.start, piece.end)) {
      if (slot === at) {
        drawn.push(
          <React.Fragment key="placeholder">{placeholder}</React.Fragment>
        );
      }
      drawn.push(
        <React.Fragment key={issue.id}>
          {renderCard(issue, at, heldFocus.handlersFor(issue.id))}
        </React.Fragment>
      );
      at += 1;
    }
  }
  return (
    <ul
      ref={view.ref}
      aria-label={label}
      onDragOver={onDragOver}
      onDrop={onDrop}
      className={className}
    >
      {drawn}
      {slot !== null && slot >= ids.length && placeholder}
      {renderFoot((cards) =>
        runHeight(Array.from({ length: cards }, () => estimate))
      )}
    </ul>
  );
};

export default BoardColumnCell;

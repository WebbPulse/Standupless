/**
 * A windowed list draws the rows near the viewport and holds the rest open
 * in gaps, covering every row exactly once.
 */

import { act, renderHook } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import {
  rowWindow,
  useRowWindow,
  windowPieces,
  windowPiecesWith,
  type RowRange,
  type WindowPiece,
} from './windowRows';

/**
 * How many rows a list's pieces cover in all.
 *
 * @param pieces - The pieces.
 * @returns The rows covered.
 */
const covered = (pieces: WindowPiece[]): number =>
  pieces.reduce(
    (sum, piece) =>
      sum + (piece.kind === 'gap' ? piece.rows : piece.end - piece.start),
    0
  );

describe('rowWindow', () => {
  const place = {
    rowHeight: 36,
    viewportHeight: 720,
    count: 500,
    overscan: 10,
  };

  it('draws the rows in view and the overscan below them', () => {
    expect(rowWindow({ ...place, top: 0 })).toEqual({ start: 0, end: 30 });
  });

  it('follows the list as it scrolls up past the viewport', () => {
    expect(rowWindow({ ...place, top: -36 * 100 })).toEqual({
      start: 90,
      end: 130,
    });
  });

  it('draws nothing for a list wholly below or above the viewport', () => {
    const below = rowWindow({ ...place, top: 5000 });
    const above = rowWindow({ ...place, top: -36 * 1000 });
    expect(below.end - below.start).toBe(0);
    expect(above.end - above.start).toBe(0);
  });

  it('stays within the rows held', () => {
    expect(rowWindow({ ...place, count: 12, top: 0 })).toEqual({
      start: 0,
      end: 12,
    });
  });
});

describe('windowPieces', () => {
  it('draws every row with no window', () => {
    expect(windowPieces(null, 5, null)).toEqual([
      { kind: 'rows', start: 0, end: 5 },
    ]);
  });

  it('holds gaps on both sides of the window', () => {
    const pieces = windowPieces({ start: 10, end: 20 }, 50, null);
    expect(pieces).toEqual([
      { kind: 'gap', rows: 10 },
      { kind: 'rows', start: 10, end: 20 },
      { kind: 'gap', rows: 30 },
    ]);
    expect(covered(pieces)).toBe(50);
  });

  it('draws a pinned row outside the window on its own', () => {
    const pieces = windowPieces({ start: 10, end: 20 }, 50, 3);
    expect(pieces).toEqual([
      { kind: 'gap', rows: 3 },
      { kind: 'rows', start: 3, end: 4 },
      { kind: 'gap', rows: 6 },
      { kind: 'rows', start: 10, end: 20 },
      { kind: 'gap', rows: 30 },
    ]);
    expect(covered(pieces)).toBe(50);
  });

  it('cuts a window that reaches past the rows held', () => {
    expect(windowPieces({ start: 0, end: 40 }, 25, null)).toEqual([
      { kind: 'rows', start: 0, end: 25 },
    ]);
  });
});

describe('windowPiecesWith', () => {
  it('draws every pinned row outside the window once', () => {
    const pieces = windowPiecesWith(
      { start: 10, end: 20 },
      50,
      [40, 2, 15, 40, -1, 90]
    );
    expect(pieces).toEqual([
      { kind: 'gap', rows: 2 },
      { kind: 'rows', start: 2, end: 3 },
      { kind: 'gap', rows: 7 },
      { kind: 'rows', start: 10, end: 20 },
      { kind: 'gap', rows: 20 },
      { kind: 'rows', start: 40, end: 41 },
      { kind: 'gap', rows: 9 },
    ]);
    expect(covered(pieces)).toBe(50);
  });
});

describe('useRowWindow', () => {
  /**
   * Mounts the window of a 3,000 row list of the given height.
   *
   * @param height - The list's height, zero where the page has no layout.
   * @returns Every window it asked to draw, in order.
   */
  const windowsOf = (height: number): (RowRange | null)[] => {
    const list = document.createElement('ul');
    vi.spyOn(list, 'getBoundingClientRect').mockReturnValue(
      new DOMRect(0, 0, 800, height)
    );
    const asked: (RowRange | null)[] = [];
    const hook = renderHook(() => {
      const view = useRowWindow(3000, true);
      asked.push(view.range);
      return view;
    });
    act(() => {
      hook.result.current.ref(list);
    });
    return asked;
  };

  it('never draws every row of a long list before measuring it', () => {
    const asked = windowsOf(3000 * 36);

    expect(asked[0]).toEqual({ start: 0, end: 20 });
    expect(asked).not.toContain(null);
    expect(asked.at(-1)?.end).toBeLessThan(100);
  });

  it('draws every row where the page has no layout', () => {
    expect(windowsOf(0).at(-1)).toBeNull();
  });
});

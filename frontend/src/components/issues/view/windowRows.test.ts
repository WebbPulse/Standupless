/**
 * A windowed list draws the rows near the viewport and holds the rest open
 * in gaps, covering every row exactly once.
 */

import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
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
  /** Runs the work the hook left for an idle moment. */
  let idle: (() => void)[] = [];

  /** Runs the frames the hook asked for. */
  let frames: (() => void)[] = [];

  /** Where the list's top edge sits against the viewport. */
  let top = 0;

  beforeEach(() => {
    idle = [];
    frames = [];
    top = 0;
    vi.stubGlobal('innerHeight', 720);
    vi.stubGlobal('requestAnimationFrame', (run: () => void) =>
      frames.push(run)
    );
    vi.stubGlobal('cancelAnimationFrame', (handle: number) => {
      frames[handle - 1] = () => undefined;
    });
    vi.stubGlobal('requestIdleCallback', (run: () => void) => idle.push(run));
    vi.stubGlobal('cancelIdleCallback', (handle: number) => {
      idle[handle - 1] = () => undefined;
    });
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  /** Lets the next frame run. */
  const frame = (): void => {
    act(() => {
      frames.splice(0).forEach((run) => {
        run();
      });
    });
  };

  /** Lets the page paint and then go idle. */
  const settle = (): void => {
    frame();
    act(() => {
      idle.splice(0).forEach((run) => {
        run();
      });
    });
  };

  /**
   * Mounts the window of a long list of the given height.
   *
   * @param height - The list's height, zero where the page has no layout.
   * @returns Every window it asked to draw, in order, and ways to change it.
   */
  const mounted = (height: number) => {
    const list = document.createElement('ul');
    vi.spyOn(list, 'getBoundingClientRect').mockImplementation(
      () => new DOMRect(0, top, 800, height)
    );
    const asked: (RowRange | null)[] = [];
    const hook = renderHook(
      ({ count, enabled }: { count: number; enabled: boolean }) => {
        const view = useRowWindow(count, enabled);
        asked.push(view.range);
        return view;
      },
      { initialProps: { count: 3000, enabled: true } }
    );
    act(() => {
      hook.result.current.ref(list);
    });
    return { asked, hook };
  };

  it('draws little more than the screen until the first paint', () => {
    const { asked } = mounted(3000 * 36);

    expect(asked[0]).toEqual({ start: 0, end: 4 });
    expect(asked).not.toContain(null);
    expect(asked.at(-1)).toEqual({ start: 0, end: 24 });

    frame();
    expect(asked.at(-1)).toEqual({ start: 0, end: 24 });
  });

  it('fills in the rows past the screen after the paint, with no scroll', () => {
    const { asked } = mounted(3000 * 36);

    settle();

    expect(asked.at(-1)).toEqual({ start: 0, end: 40 });
  });

  it('widens at once when the reader scrolls before the page is idle', () => {
    const { asked } = mounted(3000 * 36);

    top = -36 * 100;
    window.dispatchEvent(new Event('scroll'));
    frame();

    expect(asked.at(-1)).toEqual({ start: 80, end: 140 });
  });

  it('covers a tall screen from its first paint', () => {
    vi.stubGlobal('innerHeight', 2880);

    expect(mounted(3000 * 36).asked.at(-1)).toEqual({ start: 0, end: 84 });
  });

  it('covers the screen when the list opens already scrolled', () => {
    top = -36 * 100;

    expect(mounted(3000 * 36).asked.at(-1)).toEqual({ start: 96, end: 124 });
  });

  it('stays wide when the count grows and after a drag', () => {
    const { asked, hook } = mounted(3000 * 36);
    settle();
    asked.length = 0;

    hook.rerender({ count: 3050, enabled: true });
    hook.rerender({ count: 3050, enabled: false });
    hook.rerender({ count: 3050, enabled: true });

    expect(asked.filter((range) => range !== null)).not.toHaveLength(0);
    for (const range of asked.filter((held) => held !== null))
      expect(range).toEqual({ start: 0, end: 40 });
  });

  it('still widens when the count changes before the page is idle', () => {
    const { asked, hook } = mounted(3000 * 36);
    hook.rerender({ count: 3050, enabled: true });

    settle();

    expect(asked.at(-1)).toEqual({ start: 0, end: 40 });
  });

  it('draws every row where the page has no layout', () => {
    expect(mounted(0).asked.at(-1)).toBeNull();
  });
});

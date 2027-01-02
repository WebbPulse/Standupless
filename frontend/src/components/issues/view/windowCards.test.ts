/**
 * A windowed board column draws the cards near the viewport, going by each
 * card's own height, and estimates the cards it has not drawn.
 */

import { describe, expect, it } from 'vitest';
import {
  CARD_GAP,
  CardHeights,
  cardWindow,
  FALLBACK_CARD_HEIGHT,
  runHeight,
} from './windowCards';

describe('cardWindow', () => {
  const heights = [94, 44, 94, 44, 94, 44];
  const place = { viewportHeight: 200, heights, overscan: 0 };

  it('draws the cards in view, whatever their heights', () => {
    expect(cardWindow({ ...place, top: 0 })).toEqual({ start: 0, end: 3 });
  });

  it('follows the column as it scrolls up past the viewport', () => {
    expect(cardWindow({ ...place, top: -160 })).toEqual({ start: 2, end: 5 });
  });

  it('widens the window by the overscan', () => {
    expect(cardWindow({ ...place, top: -160, overscan: 100 })).toEqual({
      start: 0,
      end: 6,
    });
  });

  it('draws nothing for a column wholly below or above the viewport', () => {
    const below = cardWindow({ ...place, top: 900 });
    const above = cardWindow({ ...place, top: -900 });
    expect(below.end - below.start).toBe(0);
    expect(above.end - above.start).toBe(0);
  });
});

describe('CardHeights', () => {
  it('estimates from the first cards measured and keeps that estimate', () => {
    const heights = new CardHeights();
    expect(heights.of('a')).toBe(FALLBACK_CARD_HEIGHT);

    heights.record([
      ['a', 60],
      ['b', 100],
      ['c', 0],
    ]);
    heights.record([['d', 400]]);

    expect(heights.of('a')).toBe(60);
    expect(heights.of('c')).toBe(80);
    expect(heights.of('d')).toBe(400);
    expect(heights.estimate).toBe(80);
  });
});

describe('runHeight', () => {
  it('counts the space between cards but not around them', () => {
    expect(runHeight([])).toBe(0);
    expect(runHeight([50])).toBe(50);
    expect(runHeight([50, 70, 30])).toBe(150 + CARD_GAP * 2);
  });
});

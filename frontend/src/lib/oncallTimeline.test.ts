/**
 * The timeline layout: the window starts at local midnight, a span is placed
 * by its share of the window and clipped to it, and the datetime-local values
 * round-trip through ISO instants.
 */

import { describe, expect, it } from 'vitest';
import {
  dayStarts,
  fromLocalInput,
  placeSpan,
  timelineWindow,
  toLocalInput,
} from './oncallTimeline';

describe('timelineWindow', () => {
  it('runs from local midnight today for the given days', () => {
    const window = timelineWindow(new Date(2026, 11, 9, 15, 30), 14);
    expect(window.from).toEqual(new Date(2026, 11, 9));
    expect(window.to).toEqual(new Date(2026, 11, 23));
    expect(dayStarts(window)).toHaveLength(14);
  });
});

describe('placeSpan', () => {
  const window = {
    from: new Date('2026-12-01T00:00:00Z'),
    to: new Date('2026-12-03T00:00:00Z'),
  };

  it('places a span by its share of the window', () => {
    expect(
      placeSpan('2026-12-01T12:00:00Z', '2026-12-02T00:00:00Z', window)
    ).toEqual({ left: 25, width: 25 });
  });

  it('clips a span that reaches past either edge', () => {
    expect(
      placeSpan('2026-11-30T00:00:00Z', '2026-12-05T00:00:00Z', window)
    ).toEqual({ left: 0, width: 100 });
  });

  it('drops a span outside the window', () => {
    expect(
      placeSpan('2026-12-04T00:00:00Z', '2026-12-05T00:00:00Z', window)
    ).toBeNull();
  });
});

describe('local input values', () => {
  it('round-trip through an ISO instant', () => {
    const iso = new Date(2026, 11, 9, 8, 15).toISOString();
    expect(toLocalInput(iso)).toBe('2026-12-09T08:15');
    expect(fromLocalInput('2026-12-09T08:15')).toBe(iso);
  });

  it('read an empty or malformed value as nothing', () => {
    expect(fromLocalInput('')).toBeNull();
    expect(fromLocalInput('not a time')).toBeNull();
  });
});

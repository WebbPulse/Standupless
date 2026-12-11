/**
 * Layout for the on-call timeline: the window it shows, where a span sits in
 * it as percentages, the day columns, and the form values the schedule and
 * override editors trade with the API. Kept apart from the components so they
 * export only components.
 */

/** How many days the timeline shows from the start of today. */
export const TIMELINE_DAYS = 14;

/** A span's place on the timeline, as percentages of the window's width. */
export interface SpanPlacement {
  left: number;
  width: number;
}

/** The window the timeline reads: local midnight today to midnight `days` later. */
export interface TimelineWindow {
  from: Date;
  to: Date;
}

/**
 * The window from the viewer's local midnight today through `days` days.
 *
 * @param now - The current instant.
 * @param days - How many days the window spans.
 * @returns The window's start and end.
 */
export const timelineWindow = (
  now: Date,
  days: number = TIMELINE_DAYS
): TimelineWindow => {
  const from = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const to = new Date(
    from.getFullYear(),
    from.getMonth(),
    from.getDate() + days
  );
  return { from, to };
};

/**
 * Where a span from `startsAt` to `endsAt` sits in the window, clipped to it.
 *
 * @param startsAt - The span's start, as an ISO instant.
 * @param endsAt - The span's end, as an ISO instant.
 * @param window - The window shown.
 * @returns The span's left edge and width in percent, or null when it falls outside.
 */
export const placeSpan = (
  startsAt: string,
  endsAt: string,
  window: TimelineWindow
): SpanPlacement | null => {
  const origin = window.from.getTime();
  const total = window.to.getTime() - origin;
  if (total <= 0) return null;
  const start = Math.max(new Date(startsAt).getTime(), origin);
  const end = Math.min(new Date(endsAt).getTime(), window.to.getTime());
  if (!(end > start)) return null;
  return {
    left: ((start - origin) / total) * 100,
    width: ((end - start) / total) * 100,
  };
};

/**
 * Each local midnight in the window, its first day included.
 *
 * @param window - The window shown.
 * @returns The start of every day the window covers.
 */
export const dayStarts = (window: TimelineWindow): Date[] => {
  const days: Date[] = [];
  let cursor = new Date(
    window.from.getFullYear(),
    window.from.getMonth(),
    window.from.getDate()
  );
  while (cursor < window.to) {
    days.push(cursor);
    cursor = new Date(
      cursor.getFullYear(),
      cursor.getMonth(),
      cursor.getDate() + 1
    );
  }
  return days;
};

/**
 * Two digits, zero padded.
 *
 * @param value - A number from 0 to 99.
 * @returns The padded text.
 */
const pad = (value: number): string => String(value).padStart(2, '0');

/**
 * An instant as the viewer's local `YYYY-MM-DDTHH:MM`, the value a
 * `datetime-local` input holds.
 *
 * @param value - An ISO instant.
 * @returns The local wall-clock value.
 */
export const toLocalInput = (value: string): string => {
  const date = new Date(value);
  return `${String(date.getFullYear())}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
};

/**
 * A `datetime-local` value, read in the viewer's timezone, as an ISO instant.
 *
 * @param value - The local wall-clock value.
 * @returns The ISO instant, or null when the value is empty or malformed.
 */
export const fromLocalInput = (value: string): string | null => {
  if (value === '') return null;
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? null : date.toISOString();
};

/**
 * A date as the viewer's local `YYYY-MM-DD`, the value a `date` input holds.
 *
 * @param date - The date.
 * @returns The local calendar day.
 */
export const toLocalDay = (date: Date): string =>
  `${String(date.getFullYear())}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;

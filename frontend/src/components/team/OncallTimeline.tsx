/**
 * One on-call schedule's next days as a timeline: a row per layer showing its
 * own rotation, a row of overrides, and the row that matters, who is actually
 * on call once the higher layers and the overrides have had their say. Spans
 * decided by an override read in the warning tint wherever they appear, so an
 * override is told apart from a layer at a glance.
 */

import type React from 'react';
import type { OncallTimelineRead, OncallTimelineSpan } from '../../types/Api';
import { cn } from '@webbpulse/ui';
import {
  dayStarts,
  placeSpan,
  type TimelineWindow,
} from '../../lib/oncallTimeline';

/** Props for OncallTimeline. */
export interface OncallTimelineProps {
  /** The resolved timeline the API answered. */
  timeline: OncallTimelineRead;
  /** The window to draw, which the timeline was read for. */
  window: TimelineWindow;
  /** Reads a user id as the name to show. */
  nameOf: (userId: string) => string;
}

const DAY_LABEL = new Intl.DateTimeFormat(undefined, {
  weekday: 'short',
  day: 'numeric',
});

const SPAN_TIME = new Intl.DateTimeFormat(undefined, {
  weekday: 'short',
  month: 'short',
  day: 'numeric',
  hour: 'numeric',
  minute: '2-digit',
});

/**
 * The words a span is read out as: who, from when, until when, and why.
 *
 * @param span - The span.
 * @param name - The person's name.
 * @returns The span's accessible label.
 */
const describeSpan = (span: OncallTimelineSpan, name: string): string =>
  `${name}, ${SPAN_TIME.format(new Date(span.starts_at))} to ${SPAN_TIME.format(new Date(span.ends_at))}${span.source === 'override' ? ', override' : ''}`;

/** Props for TimelineRow. */
interface TimelineRowProps {
  label: string;
  spans: OncallTimelineSpan[];
  window: TimelineWindow;
  nameOf: (userId: string) => string;
  emphasis?: boolean;
}

/**
 * One labelled lane of spans, each placed by its share of the window.
 *
 * @param props - The lane's label, spans, window and name reader.
 * @returns The lane.
 */
const TimelineRow: React.FC<TimelineRowProps> = ({
  label,
  spans,
  window,
  nameOf,
  emphasis = false,
}) => (
  <div className="grid grid-cols-[8rem_minmax(0,1fr)] items-center gap-2">
    <span
      className={cn(
        'truncate text-xs',
        emphasis ? 'font-semibold text-text' : 'text-text-muted'
      )}
    >
      {label}
    </span>
    <ul
      aria-label={label}
      className="relative h-7 overflow-hidden rounded-sm border border-line bg-surface"
    >
      {spans.map((span) => {
        const placement = placeSpan(span.starts_at, span.ends_at, window);
        if (placement === null) return null;
        const name = nameOf(span.user_id);
        const label = describeSpan(span, name);
        return (
          <li
            key={`${span.starts_at}-${span.override_id ?? span.layer_id ?? ''}`}
            aria-label={label}
            title={label}
            data-source={span.source}
            className={cn(
              'absolute inset-y-0.5 truncate rounded-sm border px-1 text-[11px] leading-6',
              span.source === 'override'
                ? 'border-warning bg-warning-soft text-warning'
                : 'border-accent bg-accent-soft text-accent'
            )}
            style={{
              left: `${String(placement.left)}%`,
              width: `${String(placement.width)}%`,
            }}
          >
            {name}
          </li>
        );
      })}
    </ul>
  </div>
);

/**
 * Draws a schedule's layers, overrides and resolved on-call lane over the window.
 *
 * @param props - The timeline, its window and the name reader.
 * @returns The timeline.
 */
export const OncallTimeline: React.FC<OncallTimelineProps> = ({
  timeline,
  window,
  nameOf,
}) => {
  const days = dayStarts(window);
  return (
    <div className="space-y-1.5" aria-label="On-call timeline" role="group">
      <div className="grid grid-cols-[8rem_minmax(0,1fr)] gap-2">
        <span />
        <ol aria-label="Days" className="relative h-4">
          {days.map((day) => {
            const placement = placeSpan(
              day.toISOString(),
              new Date(
                day.getFullYear(),
                day.getMonth(),
                day.getDate() + 1
              ).toISOString(),
              window
            );
            if (placement === null) return null;
            return (
              <li
                key={day.toISOString()}
                className="absolute truncate border-l border-line pl-0.5 text-[10px] text-text-faint"
                style={{
                  left: `${String(placement.left)}%`,
                  width: `${String(placement.width)}%`,
                }}
              >
                {DAY_LABEL.format(day)}
              </li>
            );
          })}
        </ol>
      </div>
      {timeline.layers.map((layer, index) => (
        <TimelineRow
          key={layer.layer_id}
          label={layer.name === '' ? `Layer ${String(index + 1)}` : layer.name}
          spans={layer.spans}
          window={window}
          nameOf={nameOf}
        />
      ))}
      <TimelineRow
        label="Overrides"
        spans={timeline.overrides}
        window={window}
        nameOf={nameOf}
      />
      <TimelineRow
        label="On call"
        spans={timeline.spans}
        window={window}
        nameOf={nameOf}
        emphasis
      />
      <p className="text-xs text-text-faint">
        Times in your timezone. The schedule rotates in {timeline.timezone}.
        Higher layers win over lower ones, and an override wins over every
        layer.
      </p>
    </div>
  );
};

export default OncallTimeline;

/**
 * How agent sessions read in the issue timeline: the words each state shows,
 * which activities a card draws, how an action reads as one line, and where the
 * session cards fall among the timeline's rows. Kept out of the components so a
 * component file exports only components.
 */

import type {
  AgentActivity,
  AgentActivityType,
  AgentSession,
  AgentSessionState,
} from '../api/agentSessions';
import type { BadgeTone } from '../components/ui/badge';
import type { TimelineRow } from './issueTimeline';

/** The words and tint a session's state chip shows. */
export const STATE_CHIPS: Record<
  AgentSessionState,
  { label: string; tone: BadgeTone }
> = {
  pending: { label: 'Pending', tone: 'neutral' },
  active: { label: 'Working', tone: 'accent' },
  awaiting_input: { label: 'Awaiting input', tone: 'warning' },
  error: { label: 'Error', tone: 'danger' },
  complete: { label: 'Done', tone: 'success' },
};

/** The activity types a card always shows, even with its steps folded away. */
const PROMINENT: ReadonlySet<AgentActivityType> = new Set([
  'response',
  'elicitation',
  'error',
  'prompt',
]);

/**
 * Whether an activity is one a card shows with its steps folded away.
 *
 * @param activity - The activity.
 * @returns True for responses, elicitations, errors and prompts.
 */
export const isProminent = (activity: AgentActivity): boolean =>
  PROMINENT.has(activity.content.type);

/**
 * The activities a card draws: every lasting one, plus the newest ephemeral
 * one only while nothing has come after it.
 *
 * @param activities - The session's activity, oldest first.
 * @returns The activities to draw, oldest first.
 */
export const visibleActivities = (
  activities: AgentActivity[]
): AgentActivity[] => {
  const lasting = activities.filter((activity) => !activity.ephemeral);
  const last = activities[activities.length - 1];
  return last?.ephemeral === true ? [...lasting, last] : lasting;
};

/**
 * Reads an action as one line, "action: parameter → result", leaving out the
 * parts it does not have yet.
 *
 * @param activity - An action activity.
 * @returns The line.
 */
export const actionLine = (activity: AgentActivity): string => {
  const { action, parameter, result } = activity.content;
  const head = action ?? 'action';
  const withParameter =
    parameter === null || parameter === '' ? head : `${head}: ${parameter}`;
  return result === null || result === ''
    ? withParameter
    : `${withParameter} → ${result}`;
};

/** A session card's place in the timeline. */
export interface TimelineSession {
  type: 'session';
  id: string;
  at: string;
  session: AgentSession;
}

/** A timeline row, or a session card among them. */
export type TimelineRowWithSessions = TimelineRow | TimelineSession;

/**
 * The time a row sorts by: its own, or for a fold the newest row inside it,
 * so a session never lands inside a folded stretch of history.
 *
 * @param row - The row.
 * @returns An ISO time, or null for an empty fold.
 */
const rowTime = (row: TimelineRow): string | null => {
  if (row.type !== 'fold') return row.at;
  return row.items[row.items.length - 1]?.at ?? null;
};

/**
 * Places each session card among the timeline's rows by when it started,
 * after every row from the same moment or earlier.
 *
 * @param rows - The timeline's rows, oldest first.
 * @param sessions - The issue's sessions, in any order.
 * @returns The rows with the session cards placed among them.
 */
export const withSessions = (
  rows: TimelineRow[],
  sessions: AgentSession[]
): TimelineRowWithSessions[] => {
  const pending: TimelineSession[] = sessions
    .map((session) => ({
      type: 'session' as const,
      id: `session-${session.id}`,
      at: session.created_at,
      session,
    }))
    .sort((left, right) => left.at.localeCompare(right.at));
  const out: TimelineRowWithSessions[] = [];
  let next = 0;
  for (const row of rows) {
    const at = rowTime(row);
    let card = pending[next];
    while (at !== null && card !== undefined && card.at < at) {
      out.push(card);
      next += 1;
      card = pending[next];
    }
    out.push(row);
  }
  out.push(...pending.slice(next));
  return out;
};

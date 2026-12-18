/**
 * A session's activity read: the card draws after one request however long
 * the session is, earlier pages load on request, and a poll that lands after
 * them neither repeats an activity nor loses one it pushed out of the newest
 * page.
 */

import type React from 'react';
import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { invalidateQueries } from '@webbpulse/api-client/react';
import {
  agentActivitiesKey,
  type AgentActivity,
  type AgentSession,
} from '../api/agentSessions';
import {
  carryPushedOut,
  joinActivity,
  useAgentActivities,
} from './useAgentSessions';

const get = vi.fn<
  (
    path: string,
    options?: { query?: Record<string, unknown> }
  ) => Promise<{
    data: unknown;
  }>
>();

vi.mock('../api/client', () => ({
  default: {
    get: (path: string, options?: { query?: Record<string, unknown> }) =>
      get(path, options),
  },
}));

vi.mock('@webbpulse/auth/react', async () => {
  const actual = await vi.importActual<typeof import('@webbpulse/auth/react')>(
    '@webbpulse/auth/react'
  );
  return {
    ...actual,
    useQueryAuth: () => ({ waitForToken: () => Promise.resolve(null) }),
  };
});

/**
 * Builds one activity.
 *
 * @param id - Its id, which also orders it.
 * @param ephemeral - Whether it shows only while it is the latest.
 * @returns The activity.
 */
const activity = (id: string, ephemeral = false): AgentActivity => ({
  id,
  session_id: 'ses',
  issue_id: 'iss-1',
  author_id: 'agent-1',
  actor_kind: 'app',
  content: {
    type: 'thought',
    body: id,
    action: null,
    parameter: null,
    result: null,
  },
  signal: null,
  ephemeral,
  source_comment_id: null,
  created_at: '2026-12-10T10:00:00Z',
});

/**
 * Builds a session that is still working.
 *
 * @param id - The session id, unique per test so the polled cache is fresh.
 * @returns The session.
 */
const session = (id: string): AgentSession => ({
  id,
  workspace_id: 'ws-1',
  issue_id: 'iss-1',
  agent_id: 'agent-1',
  creator_id: 'user-1',
  source_comment_id: null,
  state: 'active',
  plan: [],
  external_urls: [],
  created_at: '2026-12-10T10:00:00Z',
  updated_at: '2026-12-10T10:00:00Z',
  started_at: null,
  ended_at: null,
});

/**
 * Builds a stored stream of activities named a000 upward, oldest first.
 *
 * @param count - How many there are.
 * @returns The stream.
 */
const stream = (count: number): AgentActivity[] =>
  Array.from({ length: count }, (_, place) =>
    activity(`a${String(place).padStart(3, '0')}`)
  );

/**
 * Answers the activities route from a stored stream the way the server
 * does: newest first, a page of `limit`, the cursor naming the last id read.
 *
 * @param stored - The stream, oldest first, read at the moment of the call.
 */
const serve = (stored: () => AgentActivity[]): void => {
  get.mockImplementation((_path, options) => {
    const query = options?.query ?? {};
    const limit = typeof query['limit'] === 'number' ? query['limit'] : 50;
    const cursor = typeof query['cursor'] === 'string' ? query['cursor'] : null;
    const newestFirst = [...stored()].reverse();
    const start =
      cursor === null ? 0 : newestFirst.findIndex((row) => row.id < cursor);
    const items = start < 0 ? [] : newestFirst.slice(start, start + limit);
    const last = items[items.length - 1];
    const more = start >= 0 && start + limit < newestFirst.length;
    return Promise.resolve({
      data: {
        items,
        next_cursor: more && last !== undefined ? last.id : null,
      },
    });
  });
};

/** Draws the hook's activity ids and its earlier-page control. */
const Probe: React.FC<{ current: AgentSession }> = ({ current }) => {
  const read = useAgentActivities('ws-1', current);
  return (
    <div>
      <span data-testid="count">{String(read.data.length)}</span>
      <span data-testid="first">{read.data[0]?.id ?? 'none'}</span>
      <span data-testid="last">
        {read.data[read.data.length - 1]?.id ?? 'none'}
      </span>
      <span data-testid="unique">
        {String(new Set(read.data.map((row) => row.id)).size)}
      </span>
      {read.hasEarlier && (
        <button type="button" onClick={read.loadEarlier}>
          Earlier
        </button>
      )}
    </div>
  );
};

beforeEach(() => {
  get.mockReset();
});

describe('useAgentActivities', () => {
  it('draws a 500 activity session after one request', async () => {
    const stored = stream(500);
    serve(() => stored);
    render(<Probe current={session('ses-long')} />);

    await waitFor(() => {
      expect(screen.getByTestId('count')).toHaveTextContent('100');
    });
    expect(screen.getByTestId('last')).toHaveTextContent('a499');
    expect(screen.getByTestId('first')).toHaveTextContent('a400');
    expect(get).toHaveBeenCalledTimes(1);
    expect(get.mock.calls[0]?.[1]?.query).toMatchObject({ order: 'newest' });
    expect(screen.getByRole('button', { name: 'Earlier' })).toBeInTheDocument();
  });

  it('loads earlier pages on request and keeps them through a poll', async () => {
    let stored = stream(150);
    serve(() => stored);
    render(<Probe current={session('ses-poll')} />);
    await waitFor(() => {
      expect(screen.getByTestId('count')).toHaveTextContent('100');
    });

    await userEvent.click(screen.getByRole('button', { name: 'Earlier' }));
    await waitFor(() => {
      expect(screen.getByTestId('count')).toHaveTextContent('150');
    });
    expect(screen.getByTestId('first')).toHaveTextContent('a000');
    expect(
      screen.queryByRole('button', { name: 'Earlier' })
    ).not.toBeInTheDocument();

    stored = [...stored, activity('a150'), activity('a151')];
    act(() => {
      invalidateQueries(agentActivitiesKey('ses-poll'));
    });

    await waitFor(() => {
      expect(screen.getByTestId('last')).toHaveTextContent('a151');
    });
    expect(screen.getByTestId('count')).toHaveTextContent('152');
    expect(screen.getByTestId('unique')).toHaveTextContent('152');
    expect(screen.getByTestId('first')).toHaveTextContent('a000');
  });
});

describe('carryPushedOut', () => {
  it('keeps lasting activities a poll pushed out and lets ephemeral ones go', () => {
    const earlier = {
      sessionId: 'ses',
      rows: [activity('a1')],
      nextCursor: null,
    };
    const carried = carryPushedOut(
      earlier,
      [activity('a4', true), activity('a3'), activity('a2')],
      [activity('a5'), activity('a3')]
    );
    expect(carried.rows.map((row) => row.id)).toEqual(['a2', 'a1']);
  });

  it('answers the same pages when nothing was pushed out', () => {
    const earlier = {
      sessionId: 'ses',
      rows: [activity('a1')],
      nextCursor: 'x',
    };
    expect(carryPushedOut(earlier, [activity('a2')], [activity('a2')])).toBe(
      earlier
    );
  });
});

describe('joinActivity', () => {
  it('answers each activity once, oldest first', () => {
    expect(
      joinActivity(
        [activity('a3'), activity('a2')],
        [activity('a2'), activity('a1')]
      ).map((row) => row.id)
    ).toEqual(['a1', 'a2', 'a3']);
  });
});

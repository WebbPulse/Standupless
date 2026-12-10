/**
 * How agent sessions read: an ephemeral activity shows only while it is the
 * newest, an action reads as one line, and session cards fall among the
 * timeline's rows by when they started, never inside a fold.
 */

import { describe, expect, it } from 'vitest';
import type { AgentActivity, AgentSession } from '../api/agentSessions';
import {
  actionLine,
  visibleActivities,
  withSessions,
} from './agentSessionDisplay';
import type { TimelineRow } from './issueTimeline';

const activity = (
  id: string,
  overrides: Partial<AgentActivity> = {}
): AgentActivity => ({
  id,
  session_id: 'ses-1',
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
  ephemeral: false,
  source_comment_id: null,
  created_at: '2026-12-10T10:00:00Z',
  ...overrides,
});

const session = (id: string, at: string): AgentSession => ({
  id,
  workspace_id: 'ws-1',
  issue_id: 'iss-1',
  agent_id: 'agent-1',
  creator_id: 'user-1',
  source_comment_id: null,
  state: 'active',
  plan: [],
  external_urls: [],
  created_at: at,
  updated_at: at,
  started_at: null,
  ended_at: null,
});

describe('visibleActivities', () => {
  it('shows the newest ephemeral activity while it is last', () => {
    const shown = visibleActivities([
      activity('a'),
      activity('b', { ephemeral: true }),
      activity('c', { ephemeral: true }),
    ]);
    expect(shown.map((row) => row.id)).toEqual(['a', 'c']);
  });

  it('hides an ephemeral activity once something follows it', () => {
    const shown = visibleActivities([
      activity('a', { ephemeral: true }),
      activity('b'),
    ]);
    expect(shown.map((row) => row.id)).toEqual(['b']);
  });
});

describe('actionLine', () => {
  const action = (parameter: string | null, result: string | null): string =>
    actionLine(
      activity('x', {
        content: {
          type: 'action',
          body: null,
          action: 'Ran',
          parameter,
          result,
        },
      })
    );

  it('reads action, parameter and result', () => {
    expect(action('npm test', 'passed')).toBe('Ran: npm test → passed');
  });

  it('leaves out the parts the action does not have yet', () => {
    expect(action('npm test', null)).toBe('Ran: npm test');
    expect(action(null, null)).toBe('Ran');
  });
});

describe('withSessions', () => {
  const thread = (id: string, at: string): TimelineRow => ({
    type: 'thread',
    id,
    at,
    comment: {
      comment_id: id,
      issue_id: 'iss-1',
      workspace_id: 'ws-1',
      team_id: 't-1',
      body: id,
      parent_comment_id: null,
      author_id: 'user-2',
      author: { user_id: 'user-2', display_name: 'Ada', email: 'a@x.com' },
      mentions: [],
      reactions: [],
      reply_count: 0,
      created_at: at,
      edited_at: null,
    },
    replies: [],
  });

  it('places each session by time and the rest at the end', () => {
    const rows = [
      thread('c1', '2026-12-10T09:00:00Z'),
      thread('c2', '2026-12-10T11:00:00Z'),
    ];
    const placed = withSessions(rows, [
      session('late', '2026-12-10T12:00:00Z'),
      session('mid', '2026-12-10T10:00:00Z'),
    ]);
    expect(placed.map((row) => row.id)).toEqual([
      'c1',
      'session-mid',
      'c2',
      'session-late',
    ]);
  });
});

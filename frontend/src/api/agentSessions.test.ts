/**
 * The agent session routes: the paths under the workspace, bodies narrowed at
 * the boundary so a malformed row is dropped, the activity stream read a page
 * at a time from the newest back, and a prompt posted with or without the stop signal.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';
import {
  listIssueAgentSessions,
  listNewestAgentActivities,
  listWorkspaceAgents,
  parseAgentActivity,
  parseAgentSession,
  postAgentPrompt,
} from './agentSessions';
import { withoutParse } from '../test/clientOptions';

const get = vi.fn<(path: string, options?: unknown) => Promise<unknown>>();
const post = vi.fn<(path: string, body?: unknown) => Promise<unknown>>();

vi.mock('./client', () => ({
  default: {
    get: (path: string, options?: unknown) => get(path, withoutParse(options)),
    post: (path: string, body?: unknown) => post(path, body),
  },
}));

beforeEach(() => {
  get.mockReset();
  post.mockReset();
});

const rawSession = (id: string, at: string): Record<string, unknown> => ({
  id,
  workspace_id: 'ws-1',
  issue_id: 'iss-1',
  agent_id: 'agent-1',
  creator_id: 'user-1',
  source_comment_id: null,
  state: 'active',
  plan: [
    { content: 'Read the code', status: 'completed' },
    { content: 'bad step', status: 'unknown' },
  ],
  external_urls: [{ label: 'Run', url: 'https://example.com/run' }],
  created_at: at,
  updated_at: at,
  started_at: at,
  ended_at: null,
});

const rawActivity = (id: string): Record<string, unknown> => ({
  id,
  session_id: 'ses-1',
  issue_id: 'iss-1',
  author_id: 'agent-1',
  actor_kind: 'app',
  content: { type: 'thought', body: 'Thinking' },
  signal: null,
  ephemeral: false,
  source_comment_id: null,
  created_at: '2026-12-10T10:00:00Z',
});

describe('parseAgentSession', () => {
  it('keeps a well formed session and drops malformed plan steps', () => {
    const session = parseAgentSession(
      rawSession('ses-1', '2026-12-10T10:00:00Z')
    );
    expect(session?.state).toBe('active');
    expect(session?.plan).toEqual([
      { content: 'Read the code', status: 'completed' },
    ]);
    expect(session?.external_urls).toHaveLength(1);
  });

  it('rejects a session with an unknown state', () => {
    expect(
      parseAgentSession({ ...rawSession('ses-1', 'x'), state: 'sleeping' })
    ).toBeNull();
  });
});

describe('parseAgentActivity', () => {
  it('fills absent content fields with null', () => {
    const activity = parseAgentActivity(rawActivity('act-1'));
    expect(activity?.content).toEqual({
      type: 'thought',
      body: 'Thinking',
      action: null,
      parameter: null,
      result: null,
    });
  });

  it('rejects an activity without content', () => {
    const { content: _dropped, ...rest } = rawActivity('act-1');
    expect(parseAgentActivity(rest)).toBeNull();
  });
});

describe('listIssueAgentSessions', () => {
  it('reads the issue route, drops malformed rows and sorts oldest first', async () => {
    get.mockResolvedValue({
      data: {
        items: [
          rawSession('late', '2026-12-10T11:00:00Z'),
          { id: 'broken' },
          rawSession('early', '2026-12-10T09:00:00Z'),
        ],
      },
    });

    const sessions = await listIssueAgentSessions('ws-1', 'iss-1');

    expect(get).toHaveBeenCalledWith(
      '/workspaces/ws-1/issues/iss-1/agent-sessions',
      undefined
    );
    expect(sessions.map((session) => session.id)).toEqual(['early', 'late']);
  });

  it('answers an empty list for a body without items', async () => {
    get.mockResolvedValue({ data: null });
    expect(await listIssueAgentSessions('ws-1', 'iss-1')).toEqual([]);
  });
});

describe('listNewestAgentActivities', () => {
  it('reads one newest-first page and stops', async () => {
    get.mockResolvedValue({
      data: { items: [rawActivity('b'), rawActivity('a')], next_cursor: 'c' },
    });

    const page = await listNewestAgentActivities('ws-1', 'ses-1');

    expect(page.items.map((activity) => activity.id)).toEqual(['b', 'a']);
    expect(page.next_cursor).toBe('c');
    expect(get).toHaveBeenCalledTimes(1);
    expect(get).toHaveBeenCalledWith(
      '/workspaces/ws-1/agent-sessions/ses-1/activities',
      { query: { limit: 100, order: 'newest' } }
    );
  });

  it('continues from a cursor', async () => {
    get.mockResolvedValue({ data: { items: [], next_cursor: null } });

    await listNewestAgentActivities('ws-1', 'ses-1', 'c');

    expect(get).toHaveBeenCalledWith(
      '/workspaces/ws-1/agent-sessions/ses-1/activities',
      { query: { limit: 100, order: 'newest', cursor: 'c' } }
    );
  });
});

describe('postAgentPrompt', () => {
  it('posts a prompt without a signal', async () => {
    post.mockResolvedValue({ data: rawActivity('p') });
    await postAgentPrompt('ws-1', 'ses-1', 'Try again');
    expect(post).toHaveBeenCalledWith(
      '/workspaces/ws-1/agent-sessions/ses-1/activities',
      { content: { type: 'prompt', body: 'Try again' } }
    );
  });

  it('posts a stop prompt with the stop signal', async () => {
    post.mockResolvedValue({ data: rawActivity('p') });
    await postAgentPrompt('ws-1', 'ses-1', 'Stop', 'stop');
    expect(post).toHaveBeenCalledWith(
      '/workspaces/ws-1/agent-sessions/ses-1/activities',
      { content: { type: 'prompt', body: 'Stop' }, signal: 'stop' }
    );
  });
});

describe('listWorkspaceAgents', () => {
  it('reads the agents list and defaults missing fields', async () => {
    get.mockResolvedValue({
      data: { agents: [{ id: 'agent-1', name: 'claude' }, { name: 'x' }] },
    });
    expect(await listWorkspaceAgents('ws-1')).toEqual([
      {
        id: 'agent-1',
        name: 'claude',
        full_name: '',
        avatar_url: null,
        status: 'active',
      },
    ]);
  });
});

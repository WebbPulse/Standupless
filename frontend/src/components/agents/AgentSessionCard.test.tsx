/**
 * The agent session card: the state chip for every state, the plan and links,
 * each activity type drawn its own way, steps folding away on a finished
 * session, and the reply and stop controls posting prompts, hidden from a
 * caller who cannot comment.
 */

import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type {
  AgentActivity,
  AgentActivityContent,
  AgentActivityPage,
  AgentSession,
  AgentSessionState,
  WorkspaceAgent,
} from '../../api/agentSessions';
import type { Assignable } from '../../lib/issuePeople';
import AgentSessionCard from './AgentSessionCard';

const listNewestAgentActivities =
  vi.fn<(cursor: string | undefined) => Promise<AgentActivityPage>>();
const postAgentPrompt =
  vi.fn<
    (
      workspaceId: string,
      sessionId: string,
      body: string,
      signal?: 'stop' | null
    ) => Promise<AgentActivity | null>
  >();

vi.mock('../../api/agentSessions', async () => {
  const actual = await vi.importActual<
    typeof import('../../api/agentSessions')
  >('../../api/agentSessions');
  return {
    ...actual,
    listNewestAgentActivities: (
      _workspaceId: string,
      _sessionId: string,
      cursor?: string
    ) => listNewestAgentActivities(cursor),
    postAgentPrompt: (
      workspaceId: string,
      sessionId: string,
      body: string,
      signal?: 'stop' | null
    ) => postAgentPrompt(workspaceId, sessionId, body, signal),
  };
});

vi.mock('@webbpulse/auth/react', async () => {
  const actual = await vi.importActual<typeof import('@webbpulse/auth/react')>(
    '@webbpulse/auth/react'
  );
  return {
    ...actual,
    useQueryAuth: () => ({ waitForToken: () => Promise.resolve(null) }),
  };
});

const agent: WorkspaceAgent = {
  id: 'agent-1',
  name: 'claude',
  full_name: 'Claude',
  avatar_url: null,
  status: 'active',
};

const session = (
  state: AgentSessionState,
  overrides: Partial<AgentSession> = {}
): AgentSession => ({
  id: 'ses-1',
  workspace_id: 'ws-1',
  issue_id: 'iss-1',
  agent_id: 'agent-1',
  creator_id: 'user-1',
  source_comment_id: null,
  state,
  plan: [],
  external_urls: [],
  created_at: '2026-12-10T10:00:00Z',
  updated_at: '2026-12-10T10:00:00Z',
  started_at: null,
  ended_at: null,
  ...overrides,
});

const activity = (
  id: string,
  content: Partial<AgentActivityContent> & Pick<AgentActivityContent, 'type'>,
  overrides: Partial<AgentActivity> = {}
): AgentActivity => ({
  id,
  session_id: 'ses-1',
  issue_id: 'iss-1',
  author_id: 'agent-1',
  actor_kind: 'app',
  content: {
    body: null,
    action: null,
    parameter: null,
    result: null,
    ...content,
  },
  signal: null,
  ephemeral: false,
  source_comment_id: null,
  created_at: '2026-12-10T10:00:00Z',
  ...overrides,
});

/**
 * Builds the newest page the route answers for activities listed oldest first.
 *
 * @param rows - The activities, oldest first.
 * @param nextCursor - The cursor to the page before, or null at the start.
 * @returns The page, newest first.
 */
const newestPage = (
  rows: AgentActivity[],
  nextCursor: string | null = null
): AgentActivityPage => ({
  items: [...rows].reverse(),
  next_cursor: nextCursor,
});

const people: Assignable[] = [
  {
    user_id: 'user-1',
    email: 'ada@example.com',
    display_name: 'Ada',
    avatar_url: null,
    full_name: '',
  },
];

const renderCard = (
  current: AgentSession,
  canComment = true
): ReturnType<typeof render> =>
  render(
    <AgentSessionCard
      workspaceId="ws-1"
      session={current}
      agent={agent}
      people={people}
      canComment={canComment}
    />
  );

beforeEach(() => {
  listNewestAgentActivities.mockReset();
  listNewestAgentActivities.mockResolvedValue(newestPage([]));
  postAgentPrompt.mockReset();
  postAgentPrompt.mockResolvedValue(null);
});

describe('AgentSessionCard', () => {
  it.each([
    ['pending', 'Pending'],
    ['active', 'Working'],
    ['awaiting_input', 'Awaiting input'],
    ['error', 'Error'],
    ['complete', 'Done'],
  ] as const)('shows the %s state as %s', (state, label) => {
    renderCard(session(state));
    expect(screen.getByTestId('session-state')).toHaveTextContent(label);
  });

  it('names the agent with the Agent badge', () => {
    renderCard(session('active'));
    const card = screen.getByRole('article', { name: 'Claude session' });
    expect(within(card).getByText('Claude')).toBeInTheDocument();
    expect(within(card).getByText('Agent')).toBeInTheDocument();
  });

  it('lists the plan and the external links', () => {
    renderCard(
      session('active', {
        plan: [
          { content: 'Read the code', status: 'completed' },
          { content: 'Write the fix', status: 'in_progress' },
        ],
        external_urls: [{ label: 'Pull request', url: 'https://x.test/pr/1' }],
      })
    );
    const plan = screen.getByRole('list', { name: 'Plan' });
    expect(within(plan).getByText('Read the code')).toBeInTheDocument();
    expect(within(plan).getByText('Completed:')).toBeInTheDocument();
    expect(within(plan).getByText('In progress:')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Pull request' })).toHaveAttribute(
      'href',
      'https://x.test/pr/1'
    );
  });

  it('draws each activity type its own way', async () => {
    listNewestAgentActivities.mockResolvedValue(
      newestPage([
        activity('t', { type: 'thought', body: 'Looking at the parser' }),
        activity('a', {
          type: 'action',
          action: 'Ran',
          parameter: 'npm test',
          result: 'passed',
        }),
        activity('e', { type: 'elicitation', body: 'Which branch?' }),
        activity(
          'p',
          { type: 'prompt', body: 'Use staging' },
          { actor_kind: 'user', author_id: 'user-1' }
        ),
        activity('x', { type: 'error', body: 'Tests failed' }),
        activity('r', { type: 'response', body: 'Opened the pull request' }),
      ])
    );
    const { container } = renderCard(session('active'));

    expect(
      await screen.findByText('Looking at the parser')
    ).toBeInTheDocument();
    expect(screen.getByText('Ran: npm test → passed')).toBeInTheDocument();
    expect(screen.getByText('Needs your input')).toBeInTheDocument();
    expect(screen.getByText('Which branch?')).toBeInTheDocument();
    expect(
      container.querySelector('[data-activity="prompt"]')
    ).toHaveTextContent('AdaUse staging');
    expect(
      container.querySelector('[data-activity="error"]')
    ).toHaveTextContent('Tests failed');
    expect(screen.getByText('Opened the pull request')).toBeInTheDocument();
  });

  it('folds thoughts and actions away on a finished session', async () => {
    listNewestAgentActivities.mockResolvedValue(
      newestPage([
        activity('t', { type: 'thought', body: 'Looking around' }),
        activity('r', { type: 'response', body: 'All done' }),
      ])
    );
    renderCard(session('complete'));

    expect(await screen.findByText('All done')).toBeInTheDocument();
    expect(screen.queryByText('Looking around')).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Show 1 step' }));
    expect(screen.getByText('Looking around')).toBeInTheDocument();
  });

  it('shows only the newest ephemeral activity while it is last', async () => {
    listNewestAgentActivities.mockResolvedValue(
      newestPage([
        activity(
          'a',
          { type: 'thought', body: 'Old ephemeral' },
          { ephemeral: true }
        ),
        activity('b', { type: 'thought', body: 'Lasting' }),
        activity(
          'c',
          { type: 'thought', body: 'New ephemeral' },
          { ephemeral: true }
        ),
      ])
    );
    renderCard(session('active'));

    expect(await screen.findByText('New ephemeral')).toBeInTheDocument();
    expect(screen.getByText('Lasting')).toBeInTheDocument();
    expect(screen.queryByText('Old ephemeral')).not.toBeInTheDocument();
  });

  it('loads earlier activity above the newest on request', async () => {
    listNewestAgentActivities.mockImplementation((cursor) =>
      Promise.resolve(
        cursor === undefined
          ? newestPage(
              [activity('r', { type: 'response', body: 'Latest reply' })],
              'older'
            )
          : newestPage([
              activity('q', { type: 'response', body: 'First reply' }),
            ])
      )
    );
    const { container } = renderCard(session('active'));

    expect(await screen.findByText('Latest reply')).toBeInTheDocument();
    expect(listNewestAgentActivities).toHaveBeenCalledTimes(1);
    await userEvent.click(
      screen.getByRole('button', { name: 'Show earlier activity' })
    );

    expect(await screen.findByText('First reply')).toBeInTheDocument();
    expect(listNewestAgentActivities).toHaveBeenLastCalledWith('older');
    expect(
      Array.from(container.querySelectorAll('[data-activity="response"]')).map(
        (row) => row.textContent
      )
    ).toEqual(['First reply', 'Latest reply']);
    expect(
      screen.queryByRole('button', { name: 'Show earlier activity' })
    ).not.toBeInTheDocument();
  });

  it('posts a reply as a prompt', async () => {
    renderCard(session('awaiting_input'));
    await userEvent.type(
      screen.getByLabelText('Reply to the agent'),
      'Use the staging branch'
    );
    await userEvent.click(screen.getByRole('button', { name: 'Reply' }));

    await waitFor(() => {
      expect(postAgentPrompt).toHaveBeenCalledWith(
        'ws-1',
        'ses-1',
        'Use the staging branch',
        null
      );
    });
    await waitFor(() => {
      expect(screen.getByLabelText('Reply to the agent')).toHaveValue('');
    });
  });

  it('stops a working session with the stop signal', async () => {
    renderCard(session('active'));
    await userEvent.click(screen.getByRole('button', { name: 'Stop' }));
    await waitFor(() => {
      expect(postAgentPrompt).toHaveBeenCalledWith(
        'ws-1',
        'ses-1',
        'Stop',
        'stop'
      );
    });
  });

  it('offers no stop on a finished session but still takes a reply', () => {
    renderCard(session('complete'));
    expect(
      screen.queryByRole('button', { name: 'Stop' })
    ).not.toBeInTheDocument();
    expect(screen.getByLabelText('Reply to the agent')).toBeInTheDocument();
  });

  it('hides the reply and stop controls from a caller who cannot comment', () => {
    renderCard(session('active'), false);
    expect(
      screen.queryByLabelText('Reply to the agent')
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Stop' })
    ).not.toBeInTheDocument();
  });
});

/**
 * What the app asks for before it has the answer it used to wait on. Driven
 * through the real app, the real API client and a stubbed `fetch` that holds
 * the team list back, so a read that goes out while the list is held did not
 * wait for it.
 */

import { act, render, waitFor } from '@testing-library/react';
import { StrictMode } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { clearPolledQueryCache } from '@webbpulse/api-client/react';
import {
  createAuthWrapper,
  createStubAuthClient,
  type StubAuthSession,
} from '@webbpulse/auth/testing';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AuthContextType } from './contexts/AuthContextDefinition';
import App from './App';

const USER = { id: 'user-1' };

const loadedChunks = vi.hoisted(() => new Set<string>());

vi.mock('./pages/planning/ProjectDetail', () => {
  loadedChunks.add('ProjectDetail');
  return { default: () => <p>Project page</p> };
});

vi.mock('./components/workspace/SettingsLayout', () => {
  loadedChunks.add('SettingsLayout');
  return { default: () => <p>Settings frame</p> };
});

vi.mock('./pages/workspaces/BillingSettings', () => {
  loadedChunks.add('BillingSettings');
  return { default: () => <p>Billing page</p> };
});

vi.mock('@webbpulse/auth/react', async () => {
  const actual = await vi.importActual<typeof import('@webbpulse/auth/react')>(
    '@webbpulse/auth/react'
  );
  return {
    ...actual,
    useQueryAuth: () => ({ waitForToken: () => Promise.resolve(null) }),
    useDismissedUntilSignIn: () => ({ dismissed: true, dismiss: vi.fn() }),
  };
});

vi.mock('./hooks/useAuth', () => ({
  useAuth: (): AuthContextType => ({
    isAuthenticated: true,
    isLoading: false,
    isBusy: false,
    user: {
      id: USER.id,
      email: 'maya@example.com',
      display_name: 'Maya Chen',
      email_verified: true,
    },
    login: vi.fn(),
    logout: vi.fn(() => Promise.resolve()),
    checkAuthStatus: vi.fn(() => Promise.resolve()),
  }),
}));

const TEAM = {
  id: 'team-1',
  workspace_id: 'ws-1',
  name: 'Engineering',
  key_prefix: 'ENG',
  description: null,
  estimate_scale: 'off',
  created_at: '2026-12-01T00:00:00Z',
  updated_at: '2026-12-01T00:00:00Z',
  role: 'admin',
  member_count: 1,
  is_member: true,
};

const WORKSPACE = {
  id: 'ws-1',
  name: 'Acme',
  slug: 'acme',
  plan: 'free',
  created_at: '2026-12-01T00:00:00Z',
  role: 'owner',
};

const STATUSES = [
  { id: 'st-todo', name: 'Todo', category: 'unstarted', position: 0 },
  { id: 'st-doing', name: 'Doing', category: 'started', position: 1 },
];

/** The team reads the backend refuses, by path under `/teams`. */
const refused = new Set<string>();

/** Every GET sent so far, as its path under the workspace with its query. */
const gets: string[] = [];

/** Lets the held team list answer. */
let releaseTeams: () => void = () => undefined;

/**
 * Answers one GET with a body shaped like the backend's.
 *
 * @param path - The path under the workspace.
 * @returns The body.
 */
const answer = (path: string): unknown => {
  if (/\/workspaces\/?$/.test(path)) return { workspaces: [WORKSPACE] };
  if (path === '/teams') return { teams: [TEAM] };
  if (path === '/teams/config') return { teams: [] };
  if (path.endsWith('/statuses')) return { statuses: STATUSES };
  if (path.endsWith('/display-defaults')) {
    return {
      team_id: TEAM.id,
      list_display: null,
      board_display: null,
      updated_by: null,
      updated_at: null,
    };
  }
  if (path === '/issues') {
    return {
      issues: [],
      next_cursor: null,
      synced_at: '2026-12-01T00:00:00Z',
      total: 0,
      total_is_lower_bound: false,
    };
  }
  return {};
};

/**
 * The sent GETs whose path ends as given.
 *
 * @param pattern - What the path and query must match.
 * @returns The matching requests, in the order sent.
 */
const sent = (pattern: RegExp): string[] =>
  gets.filter((url) => pattern.test(url));

/**
 * Opens the app at a path.
 *
 * @param path - The path and query to open.
 * @param session - The session the guards see. Defaults to signed in.
 */
const open = (
  path: string,
  session: StubAuthSession<typeof USER> = { user: USER }
): void => {
  const AuthWrapper = createAuthWrapper(createStubAuthClient(session));
  render(
    <StrictMode>
      <AuthWrapper>
        <MemoryRouter initialEntries={[path]}>
          <App />
        </MemoryRouter>
      </AuthWrapper>
    </StrictMode>
  );
};

/** Lets the team list answer and the page react to it. */
const landTeams = async (): Promise<void> => {
  await act(async () => {
    releaseTeams();
    await Promise.resolve();
  });
};

/** Gives any further request time to go out. */
const settle = async (): Promise<void> => {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 100));
  });
};

beforeEach(() => {
  clearPolledQueryCache();
  globalThis.localStorage.clear();
  gets.length = 0;
  refused.clear();
  loadedChunks.clear();
  const teamsHeld = new Promise<void>((resolve) => {
    releaseTeams = resolve;
  });
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL): Promise<Response> => {
      const url = new URL(
        input instanceof Request ? input.url : input,
        'http://localhost'
      );
      const path = url.pathname.replace(/^.*\/workspaces\/ws-1/, '');
      gets.push(`${path}${url.search}`);
      if (path === '/teams') await teamsHeld;
      const refusal = refused.has(path);
      return new Response(
        JSON.stringify(refusal ? { message: 'No team' } : answer(path)),
        {
          status: refusal ? 404 : 200,
          headers: { 'content-type': 'application/json' },
        }
      );
    })
  );
});

afterEach(() => {
  releaseTeams();
  vi.unstubAllGlobals();
});

describe('team list and board boot', () => {
  it.each(['/w/acme/team/ENG', '/w/acme/team/ENG/board'])(
    'reads the statuses and display defaults of %s before the team list answers',
    async (path) => {
      open(path);

      await waitFor(() => {
        expect(sent(/^\/teams$/)).toHaveLength(1);
        expect(sent(/^\/teams\/ENG\/statuses$/)).toHaveLength(1);
        expect(sent(/^\/teams\/ENG\/display-defaults$/)).toHaveLength(1);
      });
      expect(sent(/^\/issues\?/)).toHaveLength(0);

      await landTeams();
      await waitFor(() => {
        expect(sent(/^\/issues\?.*status_id=st-todo/)).toHaveLength(1);
      });
      await settle();

      expect(sent(/^\/teams\/.*\/statuses(\?|$)/)).toHaveLength(1);
      expect(sent(/\/display-defaults$/)).toHaveLength(1);
    }
  );

  it('reads by team id when the early reads are refused', async () => {
    refused.add('/teams/ENG/statuses').add('/teams/ENG/display-defaults');
    open('/w/acme/team/ENG');
    await waitFor(() => {
      expect(sent(/^\/teams\/ENG\//)).toHaveLength(2);
    });

    await landTeams();

    await waitFor(() => {
      expect(sent(/^\/issues\?.*status_id=st-todo/)).toHaveLength(1);
    });
    expect(sent(/^\/teams\/team-1\/statuses$/)).toHaveLength(1);
    expect(sent(/^\/teams\/team-1\/display-defaults$/)).toHaveLength(1);
  });

  it('leaves the statuses unread for a list not grouped by status', async () => {
    open('/w/acme/team/ENG?group=none');

    await waitFor(() => {
      expect(sent(/^\/teams\/ENG\/display-defaults$/)).toHaveLength(1);
    });
    await landTeams();
    await waitFor(() => {
      expect(sent(/^\/issues\?/)).not.toHaveLength(0);
    });
    await settle();

    expect(sent(/^\/teams\/.*\/statuses(\?|$)/)).toHaveLength(0);
  });

  it('starts no team read on a page that is not a list or board', async () => {
    open('/w/acme');
    await waitFor(() => {
      expect(sent(/^\/teams$/)).toHaveLength(1);
    });
    await settle();

    expect(sent(/^\/teams\/[^/]+\//)).toHaveLength(0);
  });
});

describe('lazy page boot', () => {
  it('loads the page chunk while the session is still being restored', async () => {
    open('/w/acme/projects/p-1', 'loading');

    await waitFor(() => {
      expect(loadedChunks).toEqual(new Set(['ProjectDetail']));
    });
    expect(gets).toEqual([]);
  });

  it('loads a lazy layout beside the lazy page inside it', async () => {
    open('/w/acme/settings/billing', 'loading');

    await waitFor(() => {
      expect(loadedChunks).toEqual(
        new Set(['SettingsLayout', 'BillingSettings'])
      );
    });
  });
});

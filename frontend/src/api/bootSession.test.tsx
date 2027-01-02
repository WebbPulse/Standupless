/**
 * The boot read: a restored session reads the profile and the workspace list
 * side by side after the refresh, seeds the polled query cache with the list,
 * and the workspace provider then paints from that seed without reading the
 * list again.
 */

import { render, screen } from '@testing-library/react';
import type { FC } from 'react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  clearPolledQueryCache,
  getPolledQueryData,
} from '@webbpulse/api-client/react';
import {
  jsonResponse,
  mockFetch,
  stubAccessToken,
  stubAuthClient,
  tokenResponse,
} from '@webbpulse/auth/testing';
import WorkspaceProvider from '../contexts/WorkspaceContext';
import { useWorkspace } from '../hooks/useWorkspace';
import { WORKSPACES_KEY } from '../lib/queryKeys';
import type { UserRead, WorkspaceRead } from '../types/Api';
import {
  BOOT_WORKSPACES_PATH,
  CURRENT_USER_PATH,
  clearSessionBoot,
  loadBootSession,
  sessionBootReceiver,
} from './bootSession';
import { UserReadSchema } from './schemas.generated';

vi.mock('@webbpulse/auth/react', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  useQueryAuth: () => ({}),
}));

vi.mock('../hooks/useAuth', () => ({
  useAuth: () => ({ user: { id: 'u-1' } }),
}));

vi.mock('../hooks/useWorkspaceAccent', () => ({
  useWorkspaceAccent: () => undefined,
}));

const USER = {
  id: 'u-1',
  email: 'me@example.com',
  display_name: 'Me',
  email_verified: true,
  email_notifications: true,
  notification_preferences: {},
  timezone: 'UTC',
};

const WORKSPACE: WorkspaceRead = {
  id: 'ws-1',
  name: 'Acme',
  slug: 'acme',
  plan: 'free',
  created_at: '2026-10-01T00:00:00Z',
  role: 'admin',
};

/**
 * Builds a fetch double that serves the refresh, the profile and the
 * workspace list.
 *
 * @param workspaces - What the workspace list route answers with.
 * @returns The double and its recorded requests.
 */
const bootApi = (workspaces: () => Response) =>
  mockFetch({
    'POST /api/auth/refresh': () => tokenResponse(),
    [`GET ${CURRENT_USER_PATH}`]: () => jsonResponse(USER),
    [`GET ${BOOT_WORKSPACES_PATH}`]: workspaces,
  });

/** Prints the workspace the provider resolved from the route slug. */
const Resolved: FC = () => {
  const { workspace } = useWorkspace();
  return <p>{workspace?.name ?? 'none'}</p>;
};

afterEach(() => {
  clearPolledQueryCache();
  vi.unstubAllGlobals();
});

describe('loadBootSession', () => {
  it('reads the profile and the workspace list after one refresh and seeds the list', async () => {
    const api = bootApi(() => jsonResponse({ workspaces: [WORKSPACE] }));
    const client = stubAuthClient<UserRead>({
      fetch: api.fetch,
      loadUser: loadBootSession,
    });

    const user = await client.initialize();

    expect(user).toEqual(
      expect.objectContaining({ id: USER.id, email: USER.email })
    );
    const paths = api.requests.map(
      (request) => `${request.method} ${request.path}`
    );
    expect(paths[0]).toBe('POST /api/auth/refresh');
    expect([...paths.slice(1)].sort()).toEqual(
      [`GET ${BOOT_WORKSPACES_PATH}`, `GET ${CURRENT_USER_PATH}`].sort()
    );
    expect(getPolledQueryData(WORKSPACES_KEY)).toEqual([
      expect.objectContaining({ id: 'ws-1', slug: 'acme' }),
    ]);
  });

  it('sends the profile read while the workspace list read is still open', async () => {
    const api = bootApi(() => jsonResponse({ workspaces: [WORKSPACE] }));
    let releaseList: () => void = () => undefined;
    const listHeld = new Promise<void>((resolve) => {
      releaseList = resolve;
    });
    const sentWhileListOpen: string[] = [];
    let listOpen = false;
    const heldFetch: typeof globalThis.fetch = async (input, init) => {
      const path = new URL(
        input instanceof Request ? input.url : String(input),
        'https://api.test'
      ).pathname;
      if (listOpen) {
        sentWhileListOpen.push(path);
      }
      if (path === BOOT_WORKSPACES_PATH) {
        listOpen = true;
        await listHeld;
        listOpen = false;
      }
      return api.fetch(input, init);
    };
    const client = stubAuthClient<UserRead>({
      fetch: heldFetch,
      loadUser: loadBootSession,
    });

    const booted = client.initialize();
    await vi.waitFor(() => {
      expect(sentWhileListOpen).toContain(CURRENT_USER_PATH);
    });
    releaseList();

    expect(await booted).toEqual(
      expect.objectContaining({ id: USER.id, email: USER.email })
    );
  });

  it('signs in with the profile and leaves the cache empty when the list read fails', async () => {
    const api = bootApi(() => jsonResponse({ detail: 'down' }, 500));
    const client = stubAuthClient<UserRead>({
      fetch: api.fetch,
      loadUser: loadBootSession,
    });

    const user = await client.initialize();

    expect(user).toEqual(
      expect.objectContaining({ id: USER.id, email: USER.email })
    );
    expect(client.getState().status).toBe('authenticated');
    expect(getPolledQueryData(WORKSPACES_KEY)).toBeUndefined();
  });

  it('lets the workspace provider paint from the seed without reading the list again', async () => {
    const api = bootApi(() => jsonResponse({ workspaces: [WORKSPACE] }));
    const client = stubAuthClient<UserRead>({
      fetch: api.fetch,
      loadUser: loadBootSession,
    });
    await client.initialize();
    const appFetch = vi.fn<typeof globalThis.fetch>(() =>
      Promise.resolve(jsonResponse({ workspaces: [] }))
    );
    vi.stubGlobal('fetch', appFetch);

    render(
      <MemoryRouter initialEntries={['/w/acme']}>
        <Routes>
          <Route path="/w/:slug" element={<WorkspaceProvider />}>
            <Route index element={<Resolved />} />
          </Route>
        </Routes>
      </MemoryRouter>
    );

    expect(await screen.findByText('Acme')).toBeInTheDocument();
    expect(appFetch).not.toHaveBeenCalled();
  });
});

/**
 * A token response that embeds the profile and, when given, the boot data,
 * as the identity routes answer once the session payload is on.
 *
 * @param boot - The `boot` field, or undefined to leave it out.
 * @returns The response.
 */
const embeddedTokenResponse = (boot?: unknown): Response =>
  jsonResponse({
    access_token: stubAccessToken(USER.id),
    token_type: 'Bearer',
    expires_in: 900,
    user: USER,
    ...(boot === undefined ? {} : { boot }),
  });

/**
 * A client wired as the web app wires its identity client: it trusts the
 * embedded profile, seeds from the boot data, and clears on session end.
 *
 * @param fetch - The fetch double.
 * @returns The client.
 */
const embeddedClient = (fetch: typeof globalThis.fetch) =>
  stubAuthClient<UserRead>({
    fetch,
    parseUser: UserReadSchema,
    loadUser: loadBootSession,
    bootData: sessionBootReceiver(),
    onSessionEnded: clearSessionBoot,
  });

describe('booting from the token response', () => {
  it('takes the profile and the workspace list from the refresh with no further read', async () => {
    const api = mockFetch({
      'POST /api/auth/refresh': () =>
        embeddedTokenResponse({ workspaces: [WORKSPACE] }),
    });
    const client = embeddedClient(api.fetch);

    const user = await client.initialize();

    expect(user).toEqual(
      expect.objectContaining({ id: USER.id, email: USER.email })
    );
    expect(
      api.requests.map((request) => `${request.method} ${request.path}`)
    ).toEqual(['POST /api/auth/refresh']);
    expect(getPolledQueryData(WORKSPACES_KEY)).toEqual([
      expect.objectContaining({ id: 'ws-1', slug: 'acme' }),
    ]);
  });

  it('lets the workspace provider paint from the boot data without reading the list', async () => {
    const api = mockFetch({
      'POST /api/auth/refresh': () =>
        embeddedTokenResponse({ workspaces: [WORKSPACE] }),
    });
    await embeddedClient(api.fetch).initialize();
    const appFetch = vi.fn<typeof globalThis.fetch>(() =>
      Promise.resolve(jsonResponse({ workspaces: [] }))
    );
    vi.stubGlobal('fetch', appFetch);

    render(
      <MemoryRouter initialEntries={['/w/acme']}>
        <Routes>
          <Route path="/w/:slug" element={<WorkspaceProvider />}>
            <Route index element={<Resolved />} />
          </Route>
        </Routes>
      </MemoryRouter>
    );

    expect(await screen.findByText('Acme')).toBeInTheDocument();
    expect(appFetch).not.toHaveBeenCalled();
  });

  it('seeds nothing when the boot data leaves the list out, and reads no profile', async () => {
    const api = mockFetch({
      'POST /api/auth/refresh': () => embeddedTokenResponse({}),
    });
    const client = embeddedClient(api.fetch);

    await client.initialize();

    expect(
      api.requests.map((request) => `${request.method} ${request.path}`)
    ).toEqual(['POST /api/auth/refresh']);
    expect(getPolledQueryData(WORKSPACES_KEY)).toBeUndefined();
  });

  it('ignores boot data that fails to parse and still signs in', async () => {
    const api = mockFetch({
      'POST /api/auth/refresh': () =>
        embeddedTokenResponse({ workspaces: 'not a list' }),
    });
    const client = embeddedClient(api.fetch);

    await client.initialize();

    expect(client.getState().status).toBe('authenticated');
    expect(getPolledQueryData(WORKSPACES_KEY)).toBeUndefined();
  });

  it('falls back to the side by side reads when the refresh embeds no profile', async () => {
    const api = bootApi(() => jsonResponse({ workspaces: [WORKSPACE] }));
    const client = embeddedClient(api.fetch);

    await client.initialize();

    expect(
      api.requests.map((request) => `${request.method} ${request.path}`)
    ).toContain(`GET ${CURRENT_USER_PATH}`);
    expect(getPolledQueryData(WORKSPACES_KEY)).toEqual([
      expect.objectContaining({ id: 'ws-1' }),
    ]);
  });

  it('clears the seeded list when the session ends', async () => {
    const api = mockFetch({
      'POST /api/auth/refresh': () =>
        embeddedTokenResponse({ workspaces: [WORKSPACE] }),
      'POST /api/auth/logout': () => jsonResponse(null, 204),
    });
    const client = embeddedClient(api.fetch);
    await client.initialize();
    expect(getPolledQueryData(WORKSPACES_KEY)).toBeDefined();

    await client.logout();

    expect(getPolledQueryData(WORKSPACES_KEY)).toBeUndefined();
  });

  it('clears the seeded list when a signed-in password reset ends the session', async () => {
    const api = mockFetch({
      'POST /api/auth/refresh': () =>
        embeddedTokenResponse({ workspaces: [WORKSPACE] }),
      'POST /api/auth/reset/confirm': () => jsonResponse(null, 204),
    });
    const client = embeddedClient(api.fetch);
    await client.initialize();
    expect(getPolledQueryData(WORKSPACES_KEY)).toBeDefined();

    const outcome = await client.confirmPasswordReset({
      token: 'reset-token',
      newPassword: 'a new password',
    });

    expect(outcome).toEqual({ ok: true });
    expect(getPolledQueryData(WORKSPACES_KEY)).toBeUndefined();
  });
});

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
  loadBootSession,
} from './bootSession';

vi.mock('@webbpulse/auth/react', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  useQueryAuth: () => ({}),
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

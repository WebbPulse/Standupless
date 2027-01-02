/**
 * A page belongs to the account it was loaded with. The real identity client,
 * provider, route guards and login page run here against a stubbed `fetch`, so
 * each case covers the package's account check and the tab's own one together.
 */

import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  getPolledQueryData,
  setPolledQueryData,
} from '@webbpulse/api-client/react';
import {
  errorResponse,
  jsonResponse,
  mockFetch,
  stubAccessToken,
  unauthorizedResponse,
  type MockFetch,
} from '@webbpulse/auth/testing';
import GuestRoute from '../components/routes/GuestRoute';
import { RequireAuth } from '@webbpulse/auth/react-router';
import { AuthProvider } from '../contexts/AuthContext';
import {
  DEVICE_SESSION_STORAGE_KEY,
  resetDeviceSession,
} from '../lib/deviceSession';
import Login from '../pages/authentication/Login';
import {
  getIdentityClient,
  identityOrigin,
  resetIdentityClientForTests,
  type IdentityClient,
} from './identityClient';

const reloadPage = vi.hoisted(() => vi.fn());
vi.mock('../lib/reloadPage', () => ({ reloadPage }));

const REFRESH = 'POST /api/auth/refresh';
const LOGIN = 'POST /api/auth/login';
const LOGOUT = 'POST /api/auth/logout';
const PASSKEYS = 'GET /api/auth/passkeys/availability';
const PASSKEY_OPTIONS = 'POST /api/auth/login/passkey/options';

/** What the login page says when the page load lost the session. */
const NOT_RESTORED = 'We could not restore your session. Sign in to continue.';

/** A cached key that names no user, as a team's statuses do. */
const STATUSES_KEY = ['statuses', 'team-1'];

/**
 * The profile of one account.
 *
 * @param id - The account.
 * @returns The profile.
 */
const profile = (id: string) => ({
  id,
  email: `${id}@example.com`,
  display_name: id,
  email_verified: true,
  timezone: 'UTC',
  theme: 'dark',
  email_notifications: true,
  notification_preferences: {},
});

/**
 * A token answer for one account.
 *
 * @param id - The account.
 * @param token - The token to send, which names the account by default.
 * @returns The answer.
 */
const signedInAs = (id: string, token = stubAccessToken(id)): Response =>
  jsonResponse({ access_token: token, expires_in: 900, user: profile(id) });

let api: MockFetch;

/** How many requests one route received. */
const sent = (key: string): number =>
  api.requests.filter((request) => `${request.method} ${request.path}` === key)
    .length;

/** The client the page shares, which these tests always can build. */
const client = (): IdentityClient => {
  const built = getIdentityClient();
  if (built === null) throw new Error('The identity client was not built.');
  return built;
};

/** The account the browser's session names now. */
const storedOwner = (): unknown => {
  const entry: unknown = JSON.parse(
    globalThis.localStorage.getItem(DEVICE_SESSION_STORAGE_KEY) ?? '{}'
  );
  return typeof entry === 'object' && entry !== null && 'owner' in entry
    ? entry.owner
    : undefined;
};

/** Tells this tab, as another one does, that `account` lost the session. */
const replaceFromAnotherTab = async (account: string): Promise<void> => {
  const origin = identityOrigin() || globalThis.location.origin;
  const other = new BroadcastChannel(`webbpulse-auth:${origin}`);
  other.postMessage({ type: 'account-changed', accountId: account });
  await waitFor(() => {
    expect(client().getState().status).toBe('anonymous');
  });
  other.close();
};

/** Mounts a guarded page beside the real login page. */
const openPage = () =>
  render(
    <MemoryRouter initialEntries={['/inbox']}>
      <AuthProvider>
        <Routes>
          <Route element={<GuestRoute />}>
            <Route path="/login" element={<Login />} />
          </Route>
          <Route element={<RequireAuth signInPath="/login" fallback={null} />}>
            <Route path="/inbox" element={<p>inbox page</p>} />
            <Route path="/workspaces" element={<p>workspaces page</p>} />
          </Route>
        </Routes>
      </AuthProvider>
    </MemoryRouter>
  );

/** Fills and submits the password form. */
const submitPassword = async (): Promise<void> => {
  fireEvent.change(await screen.findByTestId('login-email'), {
    target: { value: 'person@example.com' },
  });
  fireEvent.change(screen.getByTestId('login-password'), {
    target: { value: 'made up password' },
  });
  fireEvent.click(screen.getByTestId('login-submit'));
};

beforeEach(() => {
  globalThis.localStorage.clear();
  globalThis.sessionStorage.clear();
  resetDeviceSession();
  resetIdentityClientForTests();
  reloadPage.mockClear();
  api = mockFetch({
    [REFRESH]: () => signedInAs('u-1'),
    [LOGOUT]: { status: 204 },
  });
  vi.stubGlobal('fetch', api.fetch);
});

afterEach(() => {
  getIdentityClient()?.dispose();
  vi.unstubAllGlobals();
});

describe('another account taking over the session', () => {
  it('clears the page and reloads once, without signing that account out', async () => {
    openPage();
    await screen.findByText('inbox page');
    setPolledQueryData(STATUSES_KEY, [{ id: 'st-1' }]);

    await replaceFromAnotherTab('u-1');

    await waitFor(() => {
      expect(reloadPage).toHaveBeenCalledTimes(1);
    });
    expect(getPolledQueryData(STATUSES_KEY)).toBeUndefined();
    expect(sent(LOGOUT)).toBe(0);
    expect(storedOwner()).toBe('u-1');
  });

  it('reloads once when a refresh brings the other account', async () => {
    openPage();
    await screen.findByText('inbox page');
    api.route(REFRESH, () => signedInAs('u-2'));

    await act(() =>
      client()
        .refresh()
        .catch(() => null)
    );

    await waitFor(() => {
      expect(reloadPage).toHaveBeenCalledTimes(1);
    });
    expect(sent(LOGOUT)).toBe(0);
  });

  it('reloads once when it happened before the app was on the page', async () => {
    await client().initialize();
    await replaceFromAnotherTab('u-1');
    expect(reloadPage).not.toHaveBeenCalled();

    openPage();

    await waitFor(() => {
      expect(reloadPage).toHaveBeenCalledTimes(1);
    });
  });
});

it('clears the cache and stays on the page when the session expires', async () => {
  openPage();
  await screen.findByText('inbox page');
  setPolledQueryData(STATUSES_KEY, [{ id: 'st-1' }]);
  api.route(REFRESH, () => unauthorizedResponse());

  await act(() =>
    client()
      .refresh()
      .catch(() => null)
  );

  expect(await screen.findByTestId('login-email')).toBeInTheDocument();
  expect(getPolledQueryData(STATUSES_KEY)).toBeUndefined();
  expect(reloadPage).not.toHaveBeenCalled();
});

it('signs in as another account in the same tab without a reload', async () => {
  openPage();
  await screen.findByText('inbox page');
  api.route(REFRESH, () => unauthorizedResponse());
  await act(() =>
    client()
      .refresh()
      .catch(() => null)
  );
  api.route(LOGIN, () => signedInAs('u-2'));
  api.route(REFRESH, () => signedInAs('u-2'));

  await submitPassword();

  await waitFor(() => {
    expect(screen.queryByTestId('login-email')).not.toBeInTheDocument();
  });
  expect(client().getState().user?.id).toBe('u-2');
  expect(storedOwner()).toBe('u-2');
  await act(() => client().refresh());
  expect(client().getState().status).toBe('authenticated');
  expect(reloadPage).not.toHaveBeenCalled();
});

it('keeps a sign in as another account made while one is signed in', async () => {
  openPage();
  await screen.findByText('inbox page');
  api.route(LOGIN, () => signedInAs('u-2'));
  api.route(REFRESH, () => signedInAs('u-2'));

  await act(() =>
    client().login({ email: 'u-2@example.com', password: 'made up password' })
  );
  await act(() =>
    client()
      .refresh()
      .catch(() => null)
  );

  expect(client().getState().user?.id).toBe('u-2');
  expect(storedOwner()).toBe('u-2');
  expect(reloadPage.mock.calls.length).toBeLessThanOrEqual(1);
});

describe('the passkey prompt the login page opens by itself', () => {
  afterEach(() => {
    Reflect.deleteProperty(globalThis.navigator, 'credentials');
  });

  /** Mounts the page in a browser that offers passkeys as autofill. */
  const openWithAutofill = async (): Promise<void> => {
    vi.stubGlobal(
      'PublicKeyCredential',
      class {
        /** Says autofill is offered, which arms the prompt on mount. */
        static isConditionalMediationAvailable(): Promise<boolean> {
          return Promise.resolve(true);
        }
      }
    );
    Object.defineProperty(globalThis.navigator, 'credentials', {
      configurable: true,
      value: {
        get: () => Promise.reject(new DOMException('no', 'NotAllowedError')),
        create: vi.fn(),
      },
    });
    api.route(PASSKEYS, () =>
      jsonResponse({ enabled: true, passwordless: true })
    );
    openPage();
    await screen.findByTestId('login-email');
    await waitFor(() => {
      expect(sent(PASSKEY_OPTIONS)).toBe(1);
    });
    await waitFor(() => {
      expect(client().getState().status).toBe('anonymous');
    });
    await act(() => new Promise((resolve) => setTimeout(resolve, 50)));
  };

  it('says nothing about a session to a visitor who never had one', async () => {
    api.route(REFRESH, () => unauthorizedResponse());
    api.route(PASSKEY_OPTIONS, () => errorResponse(503, 'down'));

    await openWithAutofill();

    expect(client().getState().error).not.toBeNull();
    expect(screen.queryByText(NOT_RESTORED)).not.toBeInTheDocument();
  });

  it('keeps the reason the page load failed when the prompt fails', async () => {
    api.route(REFRESH, () => signedInAs('u-1', 'opaque'));
    api.route(PASSKEY_OPTIONS, () => errorResponse(503, 'down'));

    await openWithAutofill();

    expect(screen.getByText(NOT_RESTORED)).toBeInTheDocument();
  });

  it('keeps it when a refused prompt clears the error', async () => {
    api.route(REFRESH, () => signedInAs('u-1', 'opaque'));
    api.route(PASSKEY_OPTIONS, () =>
      jsonResponse({
        challenge_id: 'c-1',
        publicKey: { challenge: 'AAAA' },
      })
    );

    await openWithAutofill();

    expect(client().getState().error).toBeNull();
    expect(screen.getByText(NOT_RESTORED)).toBeInTheDocument();
  });
});

describe('a token that names no account', () => {
  it('leads a page load to the login page with the reason and no loop', async () => {
    api.route(REFRESH, () => signedInAs('u-1', 'opaque'));

    openPage();

    expect(await screen.findByText(NOT_RESTORED)).toBeInTheDocument();
    expect(sent(REFRESH)).toBe(1);
    expect(reloadPage).not.toHaveBeenCalled();
  });

  it('is refused at sign in without blaming the password', async () => {
    api.route(REFRESH, () => unauthorizedResponse());
    api.route(LOGIN, () => signedInAs('u-1', 'opaque'));
    openPage();

    await submitPassword();

    expect(
      await screen.findByText('Sign-in could not be completed. Try again.')
    ).toBeInTheDocument();
    expect(screen.queryByText(NOT_RESTORED)).not.toBeInTheDocument();
    expect(client().getState().status).toBe('anonymous');
    expect(reloadPage).not.toHaveBeenCalled();
  });

  it('ends a session it arrives in with one reload', async () => {
    openPage();
    await screen.findByText('inbox page');
    api.route(REFRESH, () => signedInAs('u-1', 'opaque'));

    await act(() =>
      client()
        .refresh()
        .catch(() => null)
    );

    await waitFor(() => {
      expect(reloadPage).toHaveBeenCalledTimes(1);
    });
    expect(client().getState().status).toBe('anonymous');
    expect(client().getAccessToken()).toBeNull();
  });
});

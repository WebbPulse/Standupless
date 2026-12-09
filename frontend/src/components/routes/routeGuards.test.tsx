/**
 * The behaviour the guards must hold to: a protected guard holds the tree back
 * on `isLoading` and redirects on `!isAuthenticated`, and a guest guard waits on
 * `!isBusy` before bouncing a signed in user away, so a sign in already in
 * flight is not unmounted mid-request.
 */

import { act, render, screen } from '@testing-library/react';
import globalStyles from '../../index.css?raw';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AuthContextType } from '../../contexts/AuthContextDefinition';
import type { UserRead } from '../../types/Api';
import {
  reportEmailNotVerified,
  resetEmailNotVerifiedForTests,
} from '../../api/emailNotVerified';
import {
  currentToasts,
  dismissAllToasts,
  showErrorToast,
} from '../../lib/toast';
import GuestRoute from './GuestRoute';
import ProtectedRoute from './ProtectedRoute';

/** A signed in account whose address is confirmed. */
const VERIFIED: UserRead = {
  id: 'user-1',
  email: 'someone@example.com',
  display_name: 'Someone',
  email_verified: true,
};

const useAuthMock = vi.fn<() => AuthContextType>();

vi.mock('../../hooks/useAuth', () => ({
  useAuth: () => useAuthMock(),
}));

const accessToken = vi.fn<() => string | null>(() => 'token-1');

vi.mock('../../api/identityClient', () => ({
  identityOrigin: () => 'https://api.standupless.dev',
  getIdentityClient: () => ({ getAccessToken: () => accessToken() }),
}));

vi.mock('../auth/PendingVerification', () => ({
  default: () => <p>pending verification</p>,
}));

vi.mock('../auth/ProfileUnavailable', () => ({
  default: () => <p>profile unavailable</p>,
}));

/** Builds a session value with every flag defaulted to a settled signed-out one. */
const session = (
  overrides: Partial<AuthContextType> = {}
): AuthContextType => ({
  isAuthenticated: false,
  isLoading: false,
  isBusy: false,
  user: null,
  login: vi.fn(),
  logout: vi.fn(() => Promise.resolve()),
  checkAuthStatus: vi.fn(() => Promise.resolve()),
  ...overrides,
});

/** Mounts a protected route at `/workspaces` with a login page to land on. */
const renderProtected = (initialPath = '/workspaces') =>
  render(
    <MemoryRouter initialEntries={[initialPath]}>
      <Routes>
        <Route element={<ProtectedRoute />}>
          <Route path="/workspaces" element={<p>workspaces page</p>} />
        </Route>
        <Route path="/login" element={<p>login page</p>} />
      </Routes>
    </MemoryRouter>
  );

/** Mounts a guest route at `initialPath` with a workspaces page to land on. */
const renderGuest = (initialPath = '/login') =>
  render(
    <MemoryRouter initialEntries={[initialPath]}>
      <Routes>
        <Route element={<GuestRoute />}>
          <Route path="/login" element={<p>login page</p>} />
        </Route>
        <Route path="/workspaces" element={<p>workspaces page</p>} />
        <Route path="/settings" element={<p>settings page</p>} />
      </Routes>
    </MemoryRouter>
  );

beforeEach(() => {
  useAuthMock.mockReset();
  accessToken.mockReset();
  accessToken.mockReturnValue('token-1');
  resetEmailNotVerifiedForTests();
  dismissAllToasts();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

const AUTHORIZE =
  'https://api.standupless.dev/api/auth/authorize?response_type=code&client_id=abc';

describe('ProtectedRoute', () => {
  it('contains and clips everything below it so the document never scrolls', () => {
    useAuthMock.mockReturnValue(
      session({ isAuthenticated: true, user: VERIFIED })
    );
    renderProtected();

    const shell = screen.getByTestId('app-shell');
    expect(shell).toHaveAttribute('data-app-shell');
    expect(shell).toHaveClass('relative', 'h-dvh', 'overflow-clip');
    expect(screen.getByTestId('app-shell-body')).toHaveClass(
      'relative',
      'min-h-0',
      'overflow-y-auto'
    );
    expect(globalStyles).toMatch(
      /html:has\(\[data-app-shell\]\)\s*\{\s*overflow:\s*hidden;/
    );
  });

  it('leaves the document no taller than the shell so it has nothing to scroll', () => {
    expect(globalStyles).toMatch(
      /html:has\(\[data-app-shell\]\) body\s*\{\s*min-height:\s*0;/
    );
    expect(globalStyles).toMatch(/min-height:\s*100dvh;/);
  });

  it('scrolls the document back when script moves it under the shell', () => {
    useAuthMock.mockReturnValue(
      session({ isAuthenticated: true, user: VERIFIED })
    );
    const scrollTo = vi.fn();
    const savedScrollTo = Object.getOwnPropertyDescriptor(window, 'scrollTo');
    const savedScrollY = Object.getOwnPropertyDescriptor(window, 'scrollY');
    Object.defineProperty(window, 'scrollTo', {
      configurable: true,
      writable: true,
      value: scrollTo,
    });
    Object.defineProperty(window, 'scrollY', { configurable: true, value: 64 });
    try {
      renderProtected();
      expect(scrollTo).toHaveBeenCalledWith(0, 0);
    } finally {
      for (const [name, descriptor] of [
        ['scrollTo', savedScrollTo],
        ['scrollY', savedScrollY],
      ] as const) {
        if (descriptor === undefined) {
          Reflect.deleteProperty(window, name);
        } else {
          Object.defineProperty(window, name, descriptor);
        }
      }
    }
  });

  it('holds an unverified account on the pending screen instead of the route', () => {
    useAuthMock.mockReturnValue(
      session({
        isAuthenticated: true,
        user: {
          id: 'user-1',
          email: 'new@example.com',
          display_name: 'New',
          email_verified: false,
        },
      })
    );
    renderProtected();

    expect(screen.getByText('pending verification')).toBeInTheDocument();
    expect(screen.queryByText('workspaces page')).not.toBeInTheDocument();
    expect(screen.queryByTestId('app-shell')).not.toBeInTheDocument();
  });

  it('renders the route once the account is verified', () => {
    useAuthMock.mockReturnValue(
      session({
        isAuthenticated: true,
        user: {
          id: 'user-1',
          email: 'new@example.com',
          display_name: 'New',
          email_verified: true,
        },
      })
    );
    renderProtected();

    expect(screen.getByText('workspaces page')).toBeInTheDocument();
    expect(screen.queryByText('pending verification')).not.toBeInTheDocument();
  });

  it('holds a session whose profile failed to load on the retry screen', () => {
    useAuthMock.mockReturnValue(session({ isAuthenticated: true }));
    renderProtected();

    expect(screen.getByText('profile unavailable')).toBeInTheDocument();
    expect(screen.queryByText('workspaces page')).not.toBeInTheDocument();
    expect(screen.queryByTestId('app-shell')).not.toBeInTheDocument();
  });

  it('swaps the route for the pending screen once the API refuses the current token', () => {
    useAuthMock.mockReturnValue(
      session({ isAuthenticated: true, user: VERIFIED })
    );
    renderProtected();
    expect(screen.getByText('workspaces page')).toBeInTheDocument();

    act(() => {
      showErrorToast('Confirm your email address first.');
      reportEmailNotVerified('token-1');
    });

    expect(screen.getByText('pending verification')).toBeInTheDocument();
    expect(screen.queryByText('workspaces page')).not.toBeInTheDocument();
    expect(currentToasts()).toEqual([]);
  });

  it('renders the route once the session holds a token the API has not refused', () => {
    reportEmailNotVerified('token-1');
    accessToken.mockReturnValue('token-2');
    useAuthMock.mockReturnValue(
      session({ isAuthenticated: true, user: VERIFIED })
    );
    renderProtected();

    expect(screen.getByText('workspaces page')).toBeInTheDocument();
    expect(screen.queryByText('pending verification')).not.toBeInTheDocument();
  });

  it('shows a spinner while the session has never settled', () => {
    useAuthMock.mockReturnValue(session({ isLoading: true }));
    renderProtected();

    expect(screen.getByRole('status')).toBeInTheDocument();
    expect(screen.queryByText('workspaces page')).not.toBeInTheDocument();
    expect(screen.queryByText('login page')).not.toBeInTheDocument();
  });

  it('redirects to login once the session settles with no user', () => {
    useAuthMock.mockReturnValue(session());
    renderProtected();

    expect(screen.getByText('login page')).toBeInTheDocument();
  });

  it('renders the route for a signed in user', () => {
    useAuthMock.mockReturnValue(
      session({ isAuthenticated: true, user: VERIFIED })
    );
    renderProtected();

    expect(screen.getByText('workspaces page')).toBeInTheDocument();
  });

  it('keeps a signed in user mounted while a session call is in flight', () => {
    useAuthMock.mockReturnValue(
      session({ isAuthenticated: true, isBusy: true, user: VERIFIED })
    );
    renderProtected();

    expect(screen.getByText('workspaces page')).toBeInTheDocument();
  });
});

describe('GuestRoute', () => {
  it('holds a session whose profile failed to load on the retry screen', () => {
    useAuthMock.mockReturnValue(session({ isAuthenticated: true }));
    renderProtected();

    expect(screen.getByText('profile unavailable')).toBeInTheDocument();
    expect(screen.queryByText('workspaces page')).not.toBeInTheDocument();
    expect(screen.queryByTestId('app-shell')).not.toBeInTheDocument();
  });

  it('swaps the route for the pending screen once the API refuses the current token', () => {
    useAuthMock.mockReturnValue(
      session({ isAuthenticated: true, user: VERIFIED })
    );
    renderProtected();
    expect(screen.getByText('workspaces page')).toBeInTheDocument();

    act(() => {
      showErrorToast('Confirm your email address first.');
      reportEmailNotVerified('token-1');
    });

    expect(screen.getByText('pending verification')).toBeInTheDocument();
    expect(screen.queryByText('workspaces page')).not.toBeInTheDocument();
    expect(currentToasts()).toEqual([]);
  });

  it('renders the route once the session holds a token the API has not refused', () => {
    reportEmailNotVerified('token-1');
    accessToken.mockReturnValue('token-2');
    useAuthMock.mockReturnValue(
      session({ isAuthenticated: true, user: VERIFIED })
    );
    renderProtected();

    expect(screen.getByText('workspaces page')).toBeInTheDocument();
    expect(screen.queryByText('pending verification')).not.toBeInTheDocument();
  });

  it('shows a spinner while the session has never settled', () => {
    useAuthMock.mockReturnValue(session({ isLoading: true }));
    renderGuest();

    expect(screen.getByRole('status')).toBeInTheDocument();
    expect(screen.queryByText('login page')).not.toBeInTheDocument();
  });

  it('renders the guest page for a signed out visitor', () => {
    useAuthMock.mockReturnValue(session());
    renderGuest();

    expect(screen.getByText('login page')).toBeInTheDocument();
  });

  it('bounces a settled signed in user to the workspaces list', () => {
    useAuthMock.mockReturnValue(session({ isAuthenticated: true }));
    renderGuest();

    expect(screen.getByText('workspaces page')).toBeInTheDocument();
  });

  it('holds the login page mounted while a sign in is still in flight', () => {
    useAuthMock.mockReturnValue(
      session({ isAuthenticated: true, isBusy: true })
    );
    renderGuest();

    expect(screen.getByText('login page')).toBeInTheDocument();
    expect(screen.queryByText('workspaces page')).not.toBeInTheDocument();
  });

  it('honours a same-origin returnTo', () => {
    useAuthMock.mockReturnValue(session({ isAuthenticated: true }));
    renderGuest('/login?returnTo=/settings');

    expect(screen.getByText('settings page')).toBeInTheDocument();
  });

  it.each(['//evil.example', '/\\evil.example'])(
    'ignores the off-site returnTo %s',
    (returnTo) => {
      useAuthMock.mockReturnValue(session({ isAuthenticated: true }));
      renderGuest(`/login?returnTo=${encodeURIComponent(returnTo)}`);

      expect(screen.getByText('workspaces page')).toBeInTheDocument();
    }
  );

  it('hands a signed in user straight back to an MCP authorize URL', () => {
    const assign = vi.fn();
    vi.stubGlobal('location', { assign });
    useAuthMock.mockReturnValue(session({ isAuthenticated: true }));
    renderGuest(`/login?returnTo=${encodeURIComponent(AUTHORIZE)}`);

    expect(assign).toHaveBeenCalledWith(AUTHORIZE);
    expect(screen.queryByText('workspaces page')).not.toBeInTheDocument();
  });

  it('shows the login form when the API asks for a fresh sign in', () => {
    const assign = vi.fn();
    vi.stubGlobal('location', { assign });
    useAuthMock.mockReturnValue(session({ isAuthenticated: true }));
    renderGuest(
      `/login?returnTo=${encodeURIComponent(AUTHORIZE)}&prompt=login`
    );

    expect(screen.getByText('login page')).toBeInTheDocument();
    expect(assign).not.toHaveBeenCalled();
  });

  it('never hands off to an authorize URL on another origin', () => {
    const assign = vi.fn();
    vi.stubGlobal('location', { assign });
    useAuthMock.mockReturnValue(session({ isAuthenticated: true }));
    renderGuest(
      `/login?returnTo=${encodeURIComponent('https://evil.example.com/api/auth/authorize')}`
    );

    expect(assign).not.toHaveBeenCalled();
    expect(screen.getByText('workspaces page')).toBeInTheDocument();
  });
});

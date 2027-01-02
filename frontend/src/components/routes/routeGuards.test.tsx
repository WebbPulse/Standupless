/**
 * The behaviour the guards must hold to: a protected guard holds the tree back
 * on `isLoading` and redirects on `!isAuthenticated`, and a guest guard waits on
 * `!isBusy` before bouncing a signed in user away, so a sign in already in
 * flight is not unmounted mid-request.
 */

import { act, render, screen } from '@testing-library/react';
import globalStyles from '../../index.css?raw';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import {
  createAuthWrapper,
  createStubAuthClient,
  type AuthWrapper,
} from '@webbpulse/auth/testing';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AuthContextType } from '../../contexts/AuthContextDefinition';
import type { UserRead } from '../../types/Api';
import {
  reportEmailNotVerified,
  resetEmailNotVerifiedForTests,
} from '../../lib/emailNotVerified';
import { clearSignedIn, markSignedIn } from '../../lib/signedInHint';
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

let AuthWrapper: AuthWrapper = createAuthWrapper(
  createStubAuthClient('signed-out')
);

/**
 * Stands up a session for both the app's hooks and the shared guards, holding
 * a stub client in the same session so the two agree.
 *
 * @param value - The session to hold.
 */
const holdSession = (value: AuthContextType): void => {
  useAuthMock.mockReturnValue(value);
  const client = value.isLoading
    ? createStubAuthClient('loading')
    : createStubAuthClient(
        value.isAuthenticated ? { user: value.user } : 'signed-out'
      );
  if (value.isBusy && !value.isLoading) {
    client.patch({ status: 'loading' });
  }
  AuthWrapper = createAuthWrapper(client);
};

/** The login page, showing the query it was reached with. */
const LoginProbe = () => {
  const { search } = useLocation();
  return <p data-testid="login-search">{search}</p>;
};

/** Mounts a protected route at `/workspaces` with a login page to land on. */
const renderProtected = (initialPath = '/workspaces') =>
  render(
    <AuthWrapper>
      <MemoryRouter initialEntries={[initialPath]}>
        <Routes>
          <Route element={<ProtectedRoute />}>
            <Route path="/workspaces" element={<p>workspaces page</p>} />
            <Route path="/w/:slug" element={<p>workspace page</p>} />
          </Route>
          <Route path="/login" element={<p>login page</p>} />
        </Routes>
      </MemoryRouter>
    </AuthWrapper>
  );

/** Mounts a guest route at `initialPath` with a workspaces page to land on. */
const renderGuest = (initialPath = '/login') =>
  render(
    <AuthWrapper>
      <MemoryRouter initialEntries={[initialPath]}>
        <Routes>
          <Route element={<GuestRoute />}>
            <Route path="/login" element={<p>login page</p>} />
          </Route>
          <Route path="/workspaces" element={<p>workspaces page</p>} />
          <Route path="/settings" element={<p>settings page</p>} />
        </Routes>
      </MemoryRouter>
    </AuthWrapper>
  );

beforeEach(() => {
  useAuthMock.mockReset();
  accessToken.mockReset();
  accessToken.mockReturnValue('token-1');
  resetEmailNotVerifiedForTests();
  dismissAllToasts();
  clearSignedIn();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

const AUTHORIZE =
  'https://api.standupless.dev/api/auth/authorize?response_type=code&client_id=abc';

describe('ProtectedRoute', () => {
  it('draws the workspace chrome, and not the page, for a returning person while the session settles', () => {
    markSignedIn();
    holdSession(session({ isLoading: true }));
    renderProtected('/w/acme');
    expect(screen.getByTestId('workspace-skeleton')).toBeInTheDocument();
    expect(screen.queryByTestId('boot-splash')).toBeNull();
    expect(screen.queryByText('workspace page')).toBeNull();
  });

  it('keeps the cold start screen for a browser that holds no signed in marker', () => {
    holdSession(session({ isLoading: true }));
    renderProtected('/w/acme');
    expect(screen.getByTestId('boot-splash')).toBeInTheDocument();
    expect(screen.queryByTestId('workspace-skeleton')).toBeNull();
  });

  it('keeps the cold start screen outside a workspace', () => {
    markSignedIn();
    holdSession(session({ isLoading: true }));
    renderProtected('/workspaces');
    expect(screen.getByTestId('boot-splash')).toBeInTheDocument();
  });

  it('sends a person whose marker is stale to sign in once the session settles', () => {
    markSignedIn();
    holdSession(session());
    renderProtected('/w/acme');
    expect(screen.getByText('login page')).toBeInTheDocument();
    expect(screen.queryByTestId('workspace-skeleton')).toBeNull();
  });

  it('contains and clips everything below it so the document never scrolls', () => {
    holdSession(session({ isAuthenticated: true, user: VERIFIED }));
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
    holdSession(session({ isAuthenticated: true, user: VERIFIED }));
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
    holdSession(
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
    holdSession(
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
    holdSession(session({ isAuthenticated: true }));
    renderProtected();

    expect(screen.getByText('profile unavailable')).toBeInTheDocument();
    expect(screen.queryByText('workspaces page')).not.toBeInTheDocument();
    expect(screen.queryByTestId('app-shell')).not.toBeInTheDocument();
  });

  it('swaps the route for the pending screen once the API refuses the current token', () => {
    holdSession(session({ isAuthenticated: true, user: VERIFIED }));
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
    holdSession(session({ isAuthenticated: true, user: VERIFIED }));
    renderProtected();

    expect(screen.getByText('workspaces page')).toBeInTheDocument();
    expect(screen.queryByText('pending verification')).not.toBeInTheDocument();
  });

  it('shows a spinner while the session has never settled', () => {
    holdSession(session({ isLoading: true }));
    renderProtected();

    expect(screen.getByRole('status')).toBeInTheDocument();
    expect(screen.queryByText('workspaces page')).not.toBeInTheDocument();
    expect(screen.queryByText('login page')).not.toBeInTheDocument();
  });

  it('redirects to login once the session settles with no user', () => {
    holdSession(session());
    renderProtected();

    expect(screen.getByText('login page')).toBeInTheDocument();
  });

  it('renders the route for a signed in user', () => {
    holdSession(session({ isAuthenticated: true, user: VERIFIED }));
    renderProtected();

    expect(screen.getByText('workspaces page')).toBeInTheDocument();
  });

  it('keeps a signed in user mounted while a session call is in flight', () => {
    holdSession(
      session({ isAuthenticated: true, isBusy: true, user: VERIFIED })
    );
    renderProtected();

    expect(screen.getByText('workspaces page')).toBeInTheDocument();
  });
  it('carries a prefilled new issue link to login in returnTo', () => {
    holdSession(session());
    render(
      <AuthWrapper>
        <MemoryRouter initialEntries={['/w/acme/new?title=Bug']}>
          <Routes>
            <Route element={<ProtectedRoute />}>
              <Route path="/w/:slug/new" element={<p>new issue</p>} />
            </Route>
            <Route path="/login" element={<LoginProbe />} />
          </Routes>
        </MemoryRouter>
      </AuthWrapper>
    );

    expect(screen.getByTestId('login-search')).toHaveTextContent(
      `?returnTo=${encodeURIComponent('/w/acme/new?title=Bug')}`
    );
  });
});

describe('GuestRoute', () => {
  it('shows a spinner while the session has never settled', () => {
    holdSession(session({ isLoading: true }));
    renderGuest();

    expect(screen.getByRole('status')).toBeInTheDocument();
    expect(screen.queryByText('login page')).not.toBeInTheDocument();
  });

  it('renders the guest page for a signed out visitor', () => {
    holdSession(session());
    renderGuest();

    expect(screen.getByText('login page')).toBeInTheDocument();
  });

  it('bounces a settled signed in user to the workspaces list', () => {
    holdSession(session({ isAuthenticated: true }));
    renderGuest();

    expect(screen.getByText('workspaces page')).toBeInTheDocument();
  });

  it('holds the login page mounted while a sign in is still in flight', () => {
    holdSession(session({ isAuthenticated: true, isBusy: true }));
    renderGuest();

    expect(screen.getByText('login page')).toBeInTheDocument();
    expect(screen.queryByText('workspaces page')).not.toBeInTheDocument();
  });

  it('honours a same-origin returnTo', () => {
    holdSession(session({ isAuthenticated: true }));
    renderGuest('/login?returnTo=/settings');

    expect(screen.getByText('settings page')).toBeInTheDocument();
  });

  it.each(['//evil.example', '/\\evil.example'])(
    'ignores the off-site returnTo %s',
    (returnTo) => {
      holdSession(session({ isAuthenticated: true }));
      renderGuest(`/login?returnTo=${encodeURIComponent(returnTo)}`);

      expect(screen.getByText('workspaces page')).toBeInTheDocument();
    }
  );

  it('hands a signed in user straight back to an MCP authorize URL', () => {
    const assign = vi.fn();
    vi.stubGlobal('location', { assign });
    holdSession(session({ isAuthenticated: true }));
    renderGuest(`/login?returnTo=${encodeURIComponent(AUTHORIZE)}`);

    expect(assign).toHaveBeenCalledWith(AUTHORIZE);
    expect(screen.queryByText('workspaces page')).not.toBeInTheDocument();
  });

  it('shows the login form when the API asks for a fresh sign in', () => {
    const assign = vi.fn();
    vi.stubGlobal('location', { assign });
    holdSession(session({ isAuthenticated: true }));
    renderGuest(
      `/login?returnTo=${encodeURIComponent(AUTHORIZE)}&prompt=login`
    );

    expect(screen.getByText('login page')).toBeInTheDocument();
    expect(assign).not.toHaveBeenCalled();
  });

  it('never hands off to an authorize URL on another origin', () => {
    const assign = vi.fn();
    vi.stubGlobal('location', { assign });
    holdSession(session({ isAuthenticated: true }));
    renderGuest(
      `/login?returnTo=${encodeURIComponent('https://evil.example.com/api/auth/authorize')}`
    );

    expect(assign).not.toHaveBeenCalled();
    expect(screen.getByText('workspaces page')).toBeInTheDocument();
  });
});

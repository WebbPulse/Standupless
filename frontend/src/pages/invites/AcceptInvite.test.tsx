/**
 * The invite redemption page. The load-bearing behaviour is the signed-out
 * round trip: the page is outside the protected routes, so a visitor following
 * an invite link is sent to login carrying a `returnTo` that brings the token
 * back, and the token is redeemed exactly once when they land.
 */

import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { ApiError } from '@webbpulse/api-client';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { AuthContextType } from '../../contexts/AuthContextDefinition';
import type { MemberRead, UserRead, WorkspaceRead } from '../../types/Api';
import { keptInviteToken } from '../../lib/inviteToken';
import AcceptInvite from './AcceptInvite';

const listWorkspaces = vi.fn<() => Promise<WorkspaceRead[]>>();
const acceptInvite = vi.fn<(token: string) => Promise<MemberRead>>();

vi.mock('@webbpulse/auth/react', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  useQueryAuth: () => ({}),
}));

vi.mock('../../api/workspaces', () => ({
  listWorkspaces: () => listWorkspaces(),
  acceptInvite: (token: string) => acceptInvite(token),
}));

vi.mock('../../components/auth/ProfileUnavailable', () => ({
  default: () => <p>profile unavailable</p>,
}));

/** The refusal the API answers a session whose address is not confirmed. */
const UNVERIFIED_REFUSAL = new ApiError({
  status: 403,
  statusText: 'Forbidden',
  body: {
    success: false,
    status: 403,
    message: 'Confirm your email address first.',
    request_id: 'req-1',
    error_code: 'EMAIL_NOT_VERIFIED',
  },
  url: '/api/invites/accept',
  method: 'POST',
});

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

/** A session value with every flag defaulted to a settled signed-out one. */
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

/** One workspace row as the list route answers it. */
const workspace = (id: string, slug: string): WorkspaceRead => ({
  id,
  name: slug === 'joined' ? 'Joined' : 'Existing',
  slug,
  plan: 'free',
  created_at: '2026-09-17T00:00:00Z',
  role: 'member',
});

/** The member row the accept route answers with. */
const member: MemberRead = {
  user_id: 'user-1',
  email: 'someone@example.com',
  display_name: 'Someone',
  role: 'member',
  joined_at: '2026-09-17T00:00:00Z',
};

/** Reports the path the router settled on, so a redirect can be asserted. */
const LoginProbe = () => {
  const location = useLocation();
  return <p>{`login ${location.search}`}</p>;
};

/**
 * A refusal the API answers with this status and code.
 *
 * @param status - The HTTP status.
 * @param code - The envelope's error code.
 * @returns The error the client throws for it.
 */
const refusal = (status: number, code: string): ApiError =>
  new ApiError({
    status,
    statusText: 'Refused',
    body: {
      success: false,
      status,
      message: 'Refused.',
      request_id: 'req-2',
      error_code: code,
    },
    url: '/api/invites/accept',
    method: 'POST',
  });

/** Shows the address the router holds, so a rewrite can be asserted. */
const AddressProbe = () => {
  const { pathname, search, hash } = useLocation();
  return <p data-testid="address">{`${pathname}${search}${hash}`}</p>;
};

/** Mounts the page at `path` with a login route to be redirected onto. */
const renderPage = (path: string) =>
  render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/invites/accept" element={<AcceptInvite />} />
        <Route path="/login" element={<LoginProbe />} />
      </Routes>
      <AddressProbe />
    </MemoryRouter>
  );

beforeEach(() => {
  listWorkspaces.mockReset();
  acceptInvite.mockReset();
  useAuthMock.mockReset();
  globalThis.sessionStorage.clear();
});

describe('AcceptInvite', () => {
  it('asks for the link again when the token is missing', () => {
    useAuthMock.mockReturnValue(
      session({ isAuthenticated: true, user: VERIFIED })
    );
    renderPage('/invites/accept');

    expect(screen.getByText(/missing its invite token/)).toBeInTheDocument();
    expect(acceptInvite).not.toHaveBeenCalled();
  });

  it('waits rather than redirecting while the session is still settling', () => {
    useAuthMock.mockReturnValue(session({ isLoading: true }));
    renderPage('/invites/accept#token=tok-abc');

    expect(screen.getByRole('status')).toBeInTheDocument();
    expect(screen.queryByText(/^login /)).not.toBeInTheDocument();
    expect(acceptInvite).not.toHaveBeenCalled();
  });

  it('sends a signed out visitor to login with a returnTo that leaves the token out', () => {
    useAuthMock.mockReturnValue(session());
    renderPage('/invites/accept#token=tok-abc');

    expect(
      screen.getByText(
        `login ?returnTo=${encodeURIComponent('/invites/accept')}`
      )
    ).toBeInTheDocument();
    expect(acceptInvite).not.toHaveBeenCalled();
  });

  it.each([
    { label: 'the URL fragment', address: '/invites/accept#token=tok-abc' },
    { label: 'the query string', address: '/invites/accept?token=tok-abc' },
  ])(
    'redeems the token from $label once the visitor is back from signing in',
    async ({ address }) => {
      useAuthMock.mockReturnValue(session());
      const signedOut = renderPage(address);
      expect(screen.getByText(/^login /)).not.toHaveTextContent('tok-abc');
      signedOut.unmount();

      useAuthMock.mockReturnValue(
        session({ isAuthenticated: true, user: VERIFIED })
      );
      acceptInvite.mockResolvedValue(member);
      listWorkspaces.mockResolvedValue([]);
      const returned = renderPage('/invites/accept');

      await screen.findByText(/You have joined/);
      expect(acceptInvite).toHaveBeenCalledWith('tok-abc');
      returned.unmount();

      renderPage('/invites/accept');
      expect(screen.getByText(/missing its invite token/)).toBeInTheDocument();
    }
  );

  it('redeems the token and points at the workspace that appeared', async () => {
    useAuthMock.mockReturnValue(
      session({ isAuthenticated: true, user: VERIFIED })
    );
    acceptInvite.mockResolvedValue(member);
    listWorkspaces
      .mockResolvedValueOnce([workspace('ws-old', 'existing')])
      .mockResolvedValueOnce([
        workspace('ws-old', 'existing'),
        workspace('ws-new', 'joined'),
      ]);
    renderPage('/invites/accept#token=tok-abc');

    expect(
      await screen.findByText(/You have joined Joined/)
    ).toBeInTheDocument();
    expect(acceptInvite).toHaveBeenCalledWith('tok-abc');
    expect(
      screen.getByRole('link', { name: 'Open the workspace' })
    ).toHaveAttribute('href', '/w/joined');
  });

  it('redeems the token only once', async () => {
    useAuthMock.mockReturnValue(
      session({ isAuthenticated: true, user: VERIFIED })
    );
    acceptInvite.mockResolvedValue(member);
    listWorkspaces.mockResolvedValue([]);
    const { rerender } = renderPage('/invites/accept#token=tok-abc');

    await screen.findByText(/You have joined/);
    rerender(
      <MemoryRouter initialEntries={['/invites/accept#token=tok-abc']}>
        <Routes>
          <Route path="/invites/accept" element={<AcceptInvite />} />
        </Routes>
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(acceptInvite).toHaveBeenCalledTimes(1);
    });
  });

  it('falls back to the workspace list when no new workspace can be told apart', async () => {
    useAuthMock.mockReturnValue(
      session({ isAuthenticated: true, user: VERIFIED })
    );
    acceptInvite.mockResolvedValue(member);
    listWorkspaces.mockResolvedValue([workspace('ws-old', 'existing')]);
    renderPage('/invites/accept#token=tok-abc');

    expect(
      await screen.findByText(/You have joined the workspace/)
    ).toBeInTheDocument();
    expect(
      screen.getByRole('link', { name: 'Go to your workspaces' })
    ).toHaveAttribute('href', '/workspaces');
  });

  it('explains a token that is expired or already spent', async () => {
    useAuthMock.mockReturnValue(
      session({ isAuthenticated: true, user: VERIFIED })
    );
    listWorkspaces.mockResolvedValue([]);
    acceptInvite.mockRejectedValue(new Error('gone'));
    renderPage('/invites/accept#token=tok-abc');

    expect(
      await screen.findByText(/That invite could not be accepted/)
    ).toBeInTheDocument();
  });

  it('holds a session whose profile failed to load without redeeming', () => {
    useAuthMock.mockReturnValue(session({ isAuthenticated: true }));
    renderPage('/invites/accept#token=tok-abc');

    expect(screen.getByText('profile unavailable')).toBeInTheDocument();
    expect(acceptInvite).not.toHaveBeenCalled();
    expect(listWorkspaces).not.toHaveBeenCalled();
  });

  it('shows no raw error when the API refuses an unconfirmed address', async () => {
    useAuthMock.mockReturnValue(
      session({ isAuthenticated: true, user: VERIFIED })
    );
    listWorkspaces.mockResolvedValue([]);
    acceptInvite.mockRejectedValue(UNVERIFIED_REFUSAL);
    renderPage('/invites/accept#token=tok-abc');

    await waitFor(() => {
      expect(acceptInvite).toHaveBeenCalledTimes(1);
    });
    expect(
      screen.queryByText(/That invite could not be accepted/)
    ).not.toBeInTheDocument();
    expect(
      screen.queryByText('Confirm your email address first.')
    ).not.toBeInTheDocument();
    expect(keptInviteToken('invite')).toBe('tok-abc');
  });

  it.each([
    { label: 'the fragment', address: '/invites/accept#token=tok-abc' },
    { label: 'the query', address: '/invites/accept?token=tok-abc' },
  ])('takes the token out of the address from $label', ({ address }) => {
    useAuthMock.mockReturnValue(session({ isLoading: true }));
    renderPage(address);

    expect(screen.getByTestId('address').textContent).toBe('/invites/accept');
    expect(keptInviteToken('invite')).toBe('tok-abc');
  });

  it('asks the browser to send no referrer', () => {
    useAuthMock.mockReturnValue(session({ isLoading: true }));
    renderPage('/invites/accept#token=tok-abc');

    expect(
      document.querySelector('meta[name="referrer"]')?.getAttribute('content')
    ).toBe('no-referrer');
  });

  it.each([
    { status: 400, code: 'INVALID_INVITE', kept: null },
    { status: 403, code: 'INVITE_EMAIL_MISMATCH', kept: null },
    { status: 422, code: 'VALIDATION_ERROR', kept: null },
    { status: 403, code: 'PLAN_LIMIT_REACHED', kept: 'tok-abc' },
    { status: 503, code: 'UNAVAILABLE', kept: 'tok-abc' },
  ])(
    'holds $kept after an accept refused with $code',
    async ({ status, code, kept }) => {
      useAuthMock.mockReturnValue(
        session({ isAuthenticated: true, user: VERIFIED })
      );
      listWorkspaces.mockResolvedValue([]);
      acceptInvite.mockRejectedValue(refusal(status, code));
      renderPage('/invites/accept#token=tok-abc');

      await screen.findByText('Refused.');
      expect(keptInviteToken('invite')).toBe(kept);
    }
  );
});

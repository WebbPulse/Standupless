/**
 * After a sign in, the login page returns to an MCP authorize URL on the API
 * origin with a full page load, and to anything else only as a local path.
 * Its second leg takes a TOTP code or a passkey, whichever the challenge lists.
 * "Continue with SSO" asks for an email, sends the browser to the identity
 * provider through the login page, and falls back to the password form when no
 * connection matches the domain.
 */

import { ApiError } from '@webbpulse/api-client';
import { createAuthClient } from '@webbpulse/auth';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { UserReadSchema } from '../../api/schemas.generated';
import { userAuth } from '../../contexts/userAuth';
import type { SsoStartRead } from '../../types/Api';
import Login from './Login';

const login = vi.fn();
const completeTotp = vi.fn();
const completeMfaWithPasskey = vi.fn();
const seedUser = vi.fn();
const checkAuthStatus = vi.fn(() => Promise.resolve());
const assign = vi.fn();
const startSsoSignIn = vi.fn<(body: unknown) => Promise<SsoStartRead>>();

vi.mock('../../api/sso', () => ({
  startSsoSignIn: (body: unknown) => startSsoSignIn(body),
}));

vi.mock('@webbpulse/auth/react', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  useOAuthCallback: () => undefined,
}));

vi.mock('../../hooks/useAuth', () => ({
  useAuth: () => ({
    login: seedUser,
    checkAuthStatus,
  }),
}));

vi.mock('../../api/identityClient', () => ({
  getIdentityClient: () => null,
  identityOrigin: () => 'https://api.standupless.dev',
}));

vi.mock('../../components/auth/PasskeySignInButton', () => ({
  default: () => null,
}));

vi.mock('../../components/auth/OAuthProviderButtons', () => ({
  default: ({ returnTo }: { returnTo?: string }) => (
    <p data-testid="oauth-return">{returnTo}</p>
  ),
}));

const AUTHORIZE =
  'https://api.standupless.dev/api/auth/authorize?response_type=code&client_id=abc';

/**
 * Mounts the login page at `path` with a workspaces page to land on, under a
 * real identity client whose sign-in calls answer from the mocks above.
 */
const renderLogin = (path: string) => {
  const client = createAuthClient({
    baseUrl: 'https://api.standupless.dev',
    parseUser: UserReadSchema,
  });
  vi.spyOn(client, 'login').mockImplementation(login);
  vi.spyOn(client, 'completeTotp').mockImplementation(completeTotp);
  vi.spyOn(client, 'completeMfaWithPasskey').mockImplementation(
    completeMfaWithPasskey
  );
  return render(
    <userAuth.AuthProvider client={client} initializeOnMount={false}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/login" element={<Login />} />
          <Route path="/workspaces" element={<p>workspaces page</p>} />
        </Routes>
      </MemoryRouter>
    </userAuth.AuthProvider>
  );
};

/**
 * A refusal as the identity service answers one.
 *
 * @param code - The identity error code it carries.
 * @returns The error.
 */
const refusal = (code: string): ApiError =>
  new ApiError({
    status: 401,
    statusText: 'Unauthorized',
    body: { success: false, message: 'refused', error_code: code },
    url: '/api/auth/login',
    method: 'POST',
  });

/** Fills and submits the password form. */
const signIn = () => {
  fireEvent.change(screen.getByTestId('login-email'), {
    target: { value: 'person@example.com' },
  });
  fireEvent.change(screen.getByTestId('login-password'), {
    target: { value: 'correct horse' },
  });
  fireEvent.submit(screen.getByTestId('login-email').closest('form')!);
};

beforeEach(() => {
  login.mockReset();
  login.mockResolvedValue({ mfaRequired: false, user: { id: 'u1' } });
  completeTotp.mockReset();
  completeMfaWithPasskey.mockReset();
  checkAuthStatus.mockClear();
  assign.mockReset();
  startSsoSignIn.mockReset();
  vi.stubGlobal('location', { assign });
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('Login', () => {
  it('returns to an MCP authorize URL after a password sign in', async () => {
    renderLogin(`/login?returnTo=${encodeURIComponent(AUTHORIZE)}`);
    signIn();

    await waitFor(() => expect(assign).toHaveBeenCalledWith(AUTHORIZE));
  });

  it('routes a provider sign in back through the login page', () => {
    renderLogin(`/login?returnTo=${encodeURIComponent(AUTHORIZE)}`);

    expect(screen.getByTestId('oauth-return')).toHaveTextContent(
      `/login?returnTo=${encodeURIComponent(AUTHORIZE)}`
    );
  });

  it('never leaves the site for an authorize URL on another origin', async () => {
    renderLogin(
      `/login?returnTo=${encodeURIComponent('https://evil.example.com/api/auth/authorize')}`
    );
    signIn();

    expect(await screen.findByText('workspaces page')).toBeInTheDocument();
    expect(assign).not.toHaveBeenCalled();
  });

  it.each(['//evil.example', '/\\evil.example'])(
    'refuses the off-site returnTo %s',
    async (returnTo) => {
      renderLogin(`/login?returnTo=${encodeURIComponent(returnTo)}`);

      expect(screen.getByTestId('oauth-return')).toHaveTextContent(
        '/workspaces'
      );
      signIn();

      expect(await screen.findByText('workspaces page')).toBeInTheDocument();
      expect(assign).not.toHaveBeenCalled();
    }
  );
});

describe('Login second leg', () => {
  /** Signs in with a password that the server answers with a challenge. */
  const challenge = (factors: string[]) => {
    login.mockResolvedValue({ mfaRequired: true, ticket: 't1', factors });
    renderLogin('/login');
    signIn();
  };

  it('offers a passkey next to the code when the challenge lists both', async () => {
    challenge(['totp', 'passkey']);

    expect(await screen.findByTestId('login-code')).toBeInTheDocument();
    expect(screen.getByTestId('login-mfa-passkey')).toHaveTextContent(
      'Use a passkey'
    );
  });

  it('asks only for a code when no passkey is registered', async () => {
    challenge(['totp']);

    expect(await screen.findByTestId('login-code')).toBeInTheDocument();
    expect(screen.queryByTestId('login-mfa-passkey')).not.toBeInTheDocument();
  });

  it('asks only for a passkey when the account has no authenticator app', async () => {
    challenge(['passkey']);

    expect(await screen.findByTestId('login-mfa-passkey')).toBeInTheDocument();
    expect(screen.queryByTestId('login-code')).not.toBeInTheDocument();
  });

  it('finishes the sign in when the passkey answers', async () => {
    completeMfaWithPasskey.mockResolvedValue({
      ok: true,
      kind: 'signed-in',
      user: { id: 'u1' },
      expiresIn: 900,
    });
    challenge(['totp', 'passkey']);

    fireEvent.click(await screen.findByTestId('login-mfa-passkey'));

    expect(await screen.findByText('workspaces page')).toBeInTheDocument();
    expect(completeMfaWithPasskey).toHaveBeenCalledWith({ ticket: 't1' });
    expect(checkAuthStatus).toHaveBeenCalled();
  });

  it('stays quiet when the passkey prompt is closed and keeps the code open', async () => {
    completeMfaWithPasskey.mockResolvedValue({
      ok: false,
      reason: 'cancelled',
      message: 'cancelled',
    });
    challenge(['totp', 'passkey']);

    fireEvent.click(await screen.findByTestId('login-mfa-passkey'));

    await waitFor(() => expect(completeMfaWithPasskey).toHaveBeenCalled());
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.getByTestId('login-code')).toBeInTheDocument();
  });

  it('asks for another code when the code is refused', async () => {
    completeTotp.mockRejectedValue(refusal('INVALID_MFA_CODE'));
    challenge(['totp']);

    fireEvent.change(await screen.findByTestId('login-code'), {
      target: { value: '123456' },
    });
    fireEvent.submit(screen.getByTestId('login-code').closest('form')!);

    expect(
      await screen.findByText('That code was not accepted. Try again.')
    ).toBeInTheDocument();
    expect(completeTotp).toHaveBeenCalledWith({ ticket: 't1', code: '123456' });
  });

  it('says the password did not match when the server refuses it', async () => {
    login.mockRejectedValue(refusal('INVALID_CREDENTIALS'));
    renderLogin('/login');
    signIn();

    expect(
      await screen.findByText(
        'That email address and password did not match an account.'
      )
    ).toBeInTheDocument();
  });

  it('returns to the password form when the attempt has expired', async () => {
    completeMfaWithPasskey.mockResolvedValue({
      ok: false,
      reason: 'ticket-invalid',
      message: 'expired',
    });
    challenge(['passkey']);

    fireEvent.click(await screen.findByTestId('login-mfa-passkey'));

    expect(
      await screen.findByText(
        'That sign-in attempt has expired. Sign in again.'
      )
    ).toBeInTheDocument();
    expect(screen.getByTestId('login-email')).toBeInTheDocument();
  });
});

describe('Login single sign-on', () => {
  /** Opens the single sign-on path and submits `address`. */
  const continueWithSso = (address: string) => {
    fireEvent.click(screen.getByTestId('login-sso'));
    expect(screen.queryByTestId('login-password')).not.toBeInTheDocument();
    fireEvent.change(screen.getByTestId('login-email'), {
      target: { value: address },
    });
    fireEvent.submit(screen.getByTestId('login-email').closest('form')!);
  };

  it('sends the browser to the identity provider for the email domain', async () => {
    startSsoSignIn.mockResolvedValue({
      authorization_url: 'https://login.example.com/authorize?state=s1',
      connection_id: 'ws-1',
    });
    renderLogin('/login');
    continueWithSso('person@example.com');

    await waitFor(() =>
      expect(assign).toHaveBeenCalledWith(
        'https://login.example.com/authorize?state=s1'
      )
    );
    expect(startSsoSignIn).toHaveBeenCalledWith({
      email: 'person@example.com',
      return_to: '/login?returnTo=%2Fworkspaces&sso_login=1',
    });
  });

  it('falls back to the password form when no connection matches', async () => {
    startSsoSignIn.mockRejectedValue(
      new ApiError({
        status: 404,
        statusText: 'Not Found',
        body: {
          success: false,
          message: 'No single sign-on connection matches.',
          error_code: 'SSO_CONNECTION_NOT_FOUND',
        },
        url: '/api/auth/sso/start',
        method: 'POST',
      })
    );
    renderLogin('/login');
    continueWithSso('person@gmail.com');

    expect(
      await screen.findByText(
        'No single sign-on is set up for that email domain. Use your password instead.'
      )
    ).toBeInTheDocument();
    expect(screen.getByTestId('login-password')).toBeInTheDocument();
    expect(assign).not.toHaveBeenCalled();
  });

  it('asks for an email before starting', async () => {
    renderLogin('/login');
    continueWithSso('');

    expect(
      await screen.findByText('Enter your work email address.')
    ).toBeInTheDocument();
    expect(startSsoSignIn).not.toHaveBeenCalled();
  });

  it('says a cancelled single sign-on was cancelled', () => {
    renderLogin('/login?sso_error=SSO_CANCELLED');

    expect(screen.getByText('Sign-in was cancelled.')).toBeInTheDocument();
  });

  it('says any other single sign-on failure did not complete', () => {
    renderLogin('/login?sso_error=SSO_STATE_INVALID');

    expect(
      screen.getByText(
        'Single sign-on did not complete. Try again or contact your workspace admin.'
      )
    ).toBeInTheDocument();
  });
});

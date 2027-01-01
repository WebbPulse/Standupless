/**
 * The sign up form says what an account is made under, linking the terms and
 * the privacy policy above the submit button, and offers the OAuth providers.
 * The register route refuses a session to every address until it is
 * confirmed, so its 403 `EMAIL_VERIFICATION_REQUIRED` and a sessionless answer
 * both land on the same neutral "check your email" page.
 */

import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { ApiError } from '@webbpulse/api-client';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import Register from './Register';

const identity = vi.hoisted(() => ({
  client: null as null | {
    signUp: (body: unknown) => Promise<unknown>;
  },
}));

vi.mock('../../hooks/useAuth', () => ({
  useAuth: () => ({
    isAuthenticated: false,
    isLoading: false,
    isBusy: false,
    user: null,
    login: vi.fn(),
    logout: vi.fn(() => Promise.resolve()),
    checkAuthStatus: vi.fn(() => Promise.resolve()),
  }),
}));

vi.mock('../../api/identityClient', () => ({
  getIdentityClient: () => identity.client,
  identityOrigin: () => 'https://api.standupless.dev',
}));

vi.mock('../../components/auth/OAuthProviderButtons', () => ({
  default: ({
    disabled,
    returnTo,
  }: {
    disabled?: boolean;
    returnTo?: string;
  }) => (
    <a
      data-testid="oauth-buttons"
      data-return={returnTo}
      aria-disabled={disabled ? 'true' : undefined}
    >
      Continue with GitHub
    </a>
  ),
}));

/** Fills the form with a valid new account and submits it. */
const submit = async (): Promise<void> => {
  fireEvent.change(screen.getByLabelText('Email address'), {
    target: { value: 'new@example.com' },
  });
  fireEvent.change(screen.getByLabelText('Display name'), {
    target: { value: 'New' },
  });
  fireEvent.change(screen.getByLabelText('Password'), {
    target: { value: 'a long password' },
  });
  fireEvent.change(screen.getByLabelText('Confirm password'), {
    target: { value: 'a long password' },
  });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Create account' }));
    await Promise.resolve();
  });
};

/** Mounts the page at `path`. */
const renderRegister = (path = '/register') =>
  render(
    <MemoryRouter initialEntries={[path]}>
      <Register />
    </MemoryRouter>
  );

beforeEach(() => {
  identity.client = null;
});

describe('Register', () => {
  it('signs up and stays out of the check email page when signed in', async () => {
    const signUp = vi.fn(() =>
      Promise.resolve({ signedIn: true, user: null, expiresIn: 900 })
    );
    identity.client = { signUp };
    renderRegister();

    await submit();

    expect(signUp).toHaveBeenCalledWith({
      email: 'new@example.com',
      password: 'a long password',
      attributes: { display_name: 'New' },
    });
    expect(
      screen.queryByTestId('register-check-email')
    ).not.toBeInTheDocument();
  });

  it('answers a taken address with a neutral check your email page', async () => {
    identity.client = {
      signUp: () => Promise.resolve({ signedIn: false }),
    };
    renderRegister();

    await submit();

    expect(screen.getByTestId('register-check-email')).toHaveTextContent(
      'If new@example.com can be used for a new account'
    );
  });

  it('answers the verification required refusal with the check your email page', async () => {
    identity.client = {
      signUp: () =>
        Promise.reject(
          new ApiError({
            status: 403,
            statusText: 'Forbidden',
            body: {
              success: false,
              status: 403,
              error_code: 'EMAIL_VERIFICATION_REQUIRED',
              message:
                'Check your email to confirm your address before signing in.',
            },
            url: '',
            method: 'POST',
          })
        ),
    };
    renderRegister();

    await submit();

    expect(screen.getByTestId('register-check-email')).toHaveTextContent(
      'If new@example.com can be used for a new account'
    );
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('shows another 403 as an error rather than the check email page', async () => {
    identity.client = {
      signUp: () =>
        Promise.reject(
          new ApiError({
            status: 403,
            statusText: 'Forbidden',
            body: {
              success: false,
              status: 403,
              error_code: 'REGISTRATION_DISABLED',
              message: 'Registration is not open.',
            },
            url: '',
            method: 'POST',
          })
        ),
    };
    renderRegister();

    await submit();

    expect(screen.getByText('Registration is not open.')).toBeInTheDocument();
    expect(
      screen.queryByTestId('register-check-email')
    ).not.toBeInTheDocument();
  });

  it('shows the reason the server refused the account', async () => {
    identity.client = {
      signUp: () =>
        Promise.reject(
          new ApiError({
            status: 400,
            statusText: 'Bad Request',
            body: {
              error_code: 'PASSWORD_BREACHED',
              message: 'That password has appeared in a data breach.',
            },
            url: '',
            method: 'POST',
          })
        ),
    };
    renderRegister();

    await submit();

    expect(
      screen.getByText('That password has appeared in a data breach.')
    ).toBeInTheDocument();
  });

  it('links the terms and the privacy policy the account is made under', () => {
    render(
      <MemoryRouter>
        <Register />
      </MemoryRouter>
    );

    const agreement = screen.getByTestId('register-agreement');
    expect(agreement).toHaveTextContent(
      'By signing up you agree to the Terms of Service and the Privacy Policy.'
    );
    expect(
      within(agreement).getByRole('link', { name: 'Terms of Service' })
    ).toHaveAttribute('href', '/terms');
    expect(
      within(agreement).getByRole('link', { name: 'Privacy Policy' })
    ).toHaveAttribute('href', '/privacy');
  });

  it('offers the OAuth providers below the form behind an or divider', () => {
    render(
      <MemoryRouter>
        <Register />
      </MemoryRouter>
    );

    const buttons = screen.getByTestId('oauth-buttons');
    expect(buttons).not.toHaveAttribute('aria-disabled');
    const section = buttons.parentElement;
    expect(section).toHaveClass('has-[a]:block');
    expect(section).toHaveTextContent('or');
  });

  it.each([
    'https://evil.example/join',
    '//evil.example',
    '/\\evil.example',
    'javascript:alert(1)',
  ])('refuses the off-site returnTo %s', (returnTo) => {
    renderRegister(`/register?returnTo=${encodeURIComponent(returnTo)}`);

    expect(screen.getByTestId('oauth-buttons')).toHaveAttribute(
      'data-return',
      '/workspaces'
    );
    expect(document.body.innerHTML).not.toContain('evil.example');
  });

  it('carries an on-site returnTo on to sign in and the providers', () => {
    renderRegister(`/register?returnTo=${encodeURIComponent('/join')}`);

    expect(screen.getByTestId('oauth-buttons')).toHaveAttribute(
      'data-return',
      '/join'
    );
  });
});

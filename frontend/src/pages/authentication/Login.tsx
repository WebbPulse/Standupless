/**
 * The sign in page: password, passkey and OAuth, with a second leg answered by
 * a TOTP code or a passkey. The apps show their browser sign-in screen in its
 * place, so this form only reaches an app with no handoff to use.
 *
 * "Continue with SSO" asks only for an email address and hands the browser to
 * the identity provider its domain uses, falling back to the password form
 * when no connection matches. Every single sign-on returns here, so its
 * second factor and its refusals are handled on this page.
 */

import type React from 'react';
import { useState } from 'react';
import {
  describeOAuthCallbackError,
  PASSKEY_FACTOR,
  safeReturnPath,
  TOTP_FACTOR,
  type PasskeySignInOutcome,
} from '@webbpulse/auth';
import { useOAuthCallback } from '@webbpulse/auth/react';
import { LuKeyRound, LuLock } from 'react-icons/lu';
import { useNavigate, useSearchParams } from 'react-router-dom';
import AuthLayout from './AuthLayout';
import AuthSubmitButton from './AuthSubmitButton';
import AuthForm from '../../components/auth/AuthForm';
import AuthRedirectLink from '../../components/auth/AuthRedirectLink';
import { identityOrigin } from '../../api/identityClient';
import OAuthProviderButtons from '../../components/auth/OAuthProviderButtons';
import PasskeySignInButton from '../../components/auth/PasskeySignInButton';
import { ErrorAlert } from '../../components/ui/alert';
import Button from '../../components/ui/button';
import Field from '../../components/ui/field';
import TextLink, { LINK_CLASS } from '../../components/ui/link';
import { userAuth } from '../../contexts/userAuth';
import { useAuth } from '../../hooks/useAuth';
import { useRestoreFailure } from '../../hooks/useRestoreFailure';
import { authorizeReturn, loginReturnFor } from '../../lib/authorizeReturn';
import { errorMessage } from '../../lib/errors';
import {
  describeSignInFailure,
  SESSION_NOT_RESTORED,
  type SignInAttempt,
} from '../../lib/passkeyMfa';
import {
  beginSso,
  describeSsoError,
  isSsoConnectionNotFound,
  landAfterSso,
  SSO_ERROR_PARAM,
  SSO_LOGIN_PARAM,
  SSO_NOT_FOUND_MESSAGE,
} from '../../lib/sso';
import type { UserRead } from '../../types/Api';

/** What the second leg asks for, given the answers it offers. */
const secondLegSubtitle = (code: boolean, passkey: boolean): string => {
  if (!code) return 'Confirm it is you with your passkey.';
  if (passkey) {
    return 'Enter the code from your authenticator app, or use a passkey.';
  }
  return 'Enter the code from your authenticator app.';
};

/** Signs a user in with a password, a passkey or a provider. */
const Login: React.FC = () => {
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [code, setCode] = useState('');
  const [attempt, setAttempt] = useState<SignInAttempt>('password');
  const [isStartingSso, setIsStartingSso] = useState(false);
  const [ssoMode, setSsoMode] = useState(false);

  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const [error, setError] = useState<string | null>(() =>
    describeSsoError(searchParams.get(SSO_ERROR_PARAM))
  );
  const [ssoReturn] = useState(() => searchParams.get(SSO_LOGIN_PARAM) === '1');
  const authorizeTarget = authorizeReturn(
    searchParams.get('returnTo'),
    identityOrigin()
  );
  const returnTo = safeReturnPath(searchParams.get('returnTo'), '/workspaces');
  const { login: seedUser, checkAuthStatus } = useAuth();
  const restore = useRestoreFailure();

  /**
   * Finishes a sign in that already succeeded on the server, fetching the user
   * the token does not carry when the outcome did not embed one, then returns
   * to an MCP authorize URL when the API sent the browser here for one.
   */
  const finishLogin = async (user: UserRead | null) => {
    if (user !== null) {
      seedUser(user);
    } else {
      await checkAuthStatus();
    }
    if (authorizeTarget !== null) {
      window.location.assign(authorizeTarget);
      return;
    }
    void navigate(returnTo);
    if (ssoReturn) {
      void landAfterSso(
        (to) => {
          void navigate(to, { replace: true });
        },
        () => returnTo
      );
    }
  };

  const flow = userAuth.useSignInFlow({ onDone: finishLogin });
  const secondLeg = flow.stage.kind === 'second-factor' ? flow.stage : null;
  const offersCode = secondLeg?.factors.includes(TOTP_FACTOR) ?? false;
  const offersPasskey = secondLeg?.factors.includes(PASSKEY_FACTOR) ?? false;
  const isSubmitting = isStartingSso || flow.busy;
  const shownError =
    error ??
    describeSignInFailure({
      attempt,
      error: flow.error,
      message: flow.message,
      canUseCode: offersCode,
    }) ??
    (restore.failed ? SESSION_NOT_RESTORED : null);

  /**
   * Moves to the second leg of a challenge issued outside the form. `null`
   * factors mean the challenge did not list them, as on a provider callback,
   * so every answer is offered.
   */
  const startSecondFactor = (
    ticket: string,
    factors: readonly string[] | null
  ) => {
    setCode('');
    setError(null);
    restore.dismiss();
    flow.beginSecondFactor({ ticket, factors });
  };

  /**
   * Starts a single sign-on for the email's domain, staying on the password
   * form with a note when no connection matches it.
   */
  const handleSsoSubmit = async () => {
    if (email.trim() === '') {
      setError('Enter your work email address.');
      return;
    }
    setIsStartingSso(true);
    try {
      await beginSso({
        email: email.trim(),
        returnTo: authorizeTarget ?? returnTo,
      });
    } catch (failure) {
      setIsStartingSso(false);
      if (isSsoConnectionNotFound(failure)) {
        setSsoMode(false);
        setError(SSO_NOT_FOUND_MESSAGE);
        return;
      }
      setError(
        errorMessage(failure, 'Could not start single sign-on. Try again.')
      );
    }
  };

  useOAuthCallback(async (result) => {
    if (result.kind === 'signed-in' || result.kind === 'linked') {
      await finishLogin(null);
      return;
    }
    if (result.kind === 'mfa-required') {
      startSecondFactor(result.ticket, null);
      return;
    }
    setError(
      describeOAuthCallbackError(result, 'That sign in could not be completed.')
    );
  });

  /** Finishes a passwordless sign in, or shows why it did not finish. */
  const handlePasskeyResult = async (result: PasskeySignInOutcome) => {
    if (!result.ok) {
      if (result.reason !== 'cancelled') setError(result.message);
      return;
    }
    if (result.kind === 'mfa-required') {
      startSecondFactor(result.ticket, result.factors);
      return;
    }
    await finishLogin(null);
  };

  /** Answers the second leg with a passkey. */
  const handlePasskeyFactor = () => {
    setError(null);
    setAttempt('passkey');
    void flow.submitPasskey();
  };

  const handleSubmit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setError(null);
    restore.dismiss();

    if (ssoMode && secondLeg === null) {
      await handleSsoSubmit();
      return;
    }

    if (secondLeg !== null) {
      if (code.trim() === '') {
        setError('Enter the code from your authenticator app.');
        return;
      }
      setAttempt('code');
      await flow.submitCode(code);
      return;
    }

    if (email.trim() === '' || password === '') {
      setError('Enter your email address and password.');
      return;
    }

    setAttempt('password');
    setCode('');
    await flow.submitPassword(email, password);
  };

  return (
    <AuthLayout
      title={secondLeg === null ? 'Sign in' : 'Two-factor authentication'}
      subtitle={
        secondLeg === null
          ? ssoMode
            ? 'Enter your work email to sign in with your identity provider.'
            : 'Sign in to reach your workspaces.'
          : secondLegSubtitle(offersCode, offersPasskey)
      }
    >
      {secondLeg !== null && !offersCode ? (
        <div className="space-y-4">
          <ErrorAlert message={shownError} />
          <AuthSubmitButton
            type="button"
            autoFocus
            onClick={handlePasskeyFactor}
            disabled={isSubmitting}
            data-testid="login-mfa-passkey"
          >
            {isSubmitting ? 'Waiting for your passkey' : 'Use a passkey'}
          </AuthSubmitButton>
        </div>
      ) : (
        <AuthForm onSubmit={(event) => void handleSubmit(event)}>
          {secondLeg === null ? (
            <>
              <Field
                id="email"
                label="Email address"
                name="email"
                type="email"
                autoComplete="username webauthn"
                data-testid="login-email"
                required
                value={email}
                onChange={(event) => setEmail(event.target.value)}
                disabled={isSubmitting}
              />
              {!ssoMode && (
                <Field
                  id="password"
                  label="Password"
                  name="password"
                  type="password"
                  autoComplete="current-password"
                  data-testid="login-password"
                  required
                  value={password}
                  onChange={(event) => setPassword(event.target.value)}
                  disabled={isSubmitting}
                />
              )}
            </>
          ) : (
            <Field
              id="code"
              label="Authentication code"
              name="code"
              type="text"
              inputMode="numeric"
              autoComplete="one-time-code"
              autoFocus
              data-testid="login-code"
              required
              value={code}
              onChange={(event) => setCode(event.target.value)}
              disabled={isSubmitting}
            />
          )}

          <ErrorAlert message={shownError} />

          <AuthSubmitButton
            type="submit"
            disabled={isSubmitting}
            data-testid="login-submit"
          >
            {ssoMode
              ? isSubmitting
                ? 'Opening single sign-on'
                : 'Continue with SSO'
              : isSubmitting
                ? 'Signing in'
                : 'Sign in'}
          </AuthSubmitButton>

          {secondLeg !== null && offersPasskey && (
            <>
              <div className="flex items-center gap-3 text-2xs text-text-faint">
                <span className="h-px flex-1 bg-line" />
                or
                <span className="h-px flex-1 bg-line" />
              </div>
              <Button
                variant="secondary"
                className="w-full"
                onClick={handlePasskeyFactor}
                disabled={isSubmitting}
                data-testid="login-mfa-passkey"
              >
                <LuKeyRound className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Use a passkey</span>
              </Button>
            </>
          )}
        </AuthForm>
      )}

      {secondLeg === null && ssoMode && (
        <p className="text-sm text-text-muted">
          <button
            type="button"
            className={LINK_CLASS}
            onClick={() => {
              setSsoMode(false);
              setError(null);
            }}
            data-testid="login-sso-cancel"
          >
            Use your password instead
          </button>
        </p>
      )}

      {secondLeg === null && !ssoMode && (
        <>
          <div className="hidden space-y-4 has-[a]:block has-[button]:block">
            <div className="flex items-center gap-3 text-2xs text-text-faint">
              <span className="h-px flex-1 bg-line" />
              or
              <span className="h-px flex-1 bg-line" />
            </div>
            <div className="space-y-2">
              <Button
                variant="secondary"
                className="w-full"
                onClick={() => {
                  setError(null);
                  setSsoMode(true);
                }}
                disabled={isSubmitting}
                data-testid="login-sso"
              >
                <LuLock className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Continue with SSO</span>
              </Button>
              <PasskeySignInButton
                email={email}
                onResult={(result) => void handlePasskeyResult(result)}
                onError={(failure) =>
                  setError(
                    errorMessage(
                      failure,
                      'Could not sign in with a passkey. Try again.'
                    )
                  )
                }
                disabled={isSubmitting}
              />
              <OAuthProviderButtons
                returnTo={
                  authorizeTarget === null
                    ? returnTo
                    : loginReturnFor(authorizeTarget)
                }
                disabled={isSubmitting}
              />
            </div>
          </div>
          <div className="space-y-1">
            <p className="text-sm text-text-muted">
              <TextLink to="/forgot-password">Forgot your password?</TextLink>
            </p>
            <AuthRedirectLink
              text="No account yet?"
              linkText="Create one"
              to={
                searchParams.get('returnTo') === null
                  ? '/register'
                  : `/register?returnTo=${encodeURIComponent(returnTo)}`
              }
            />
          </div>
        </>
      )}
    </AuthLayout>
  );
};

export default Login;

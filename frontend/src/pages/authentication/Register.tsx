/**
 * The account registration page.
 */

import type React from 'react';
import { useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { safeReturnPath } from '@webbpulse/auth';
import AuthLayout from './AuthLayout';
import AuthSubmitButton from './AuthSubmitButton';
import AuthForm from '../../components/auth/AuthForm';
import AuthRedirectLink from '../../components/auth/AuthRedirectLink';
import OAuthProviderButtons from '../../components/auth/OAuthProviderButtons';
import { ConfirmationAlert, ErrorAlert } from '../../components/ui/alert';
import Field from '../../components/ui/field';
import TextLink from '../../components/ui/link';
import { errorCode, errorMessage, hasStatus } from '../../lib/errors';
import { PRIVACY_PATH, TERMS_PATH } from '../../lib/paths';
import { getIdentityClient } from '../../api/identityClient';

/** The refusal the register route answers for every address until it is confirmed. */
const EMAIL_VERIFICATION_REQUIRED = 'EMAIL_VERIFICATION_REQUIRED';

/**
 * Whether a register failure is the route's uniform refusal to start a session
 * before the address is confirmed, which it answers alike for new and taken
 * addresses.
 *
 * @param failure - Anything the sign up call rejected with.
 * @returns True for the 403 `EMAIL_VERIFICATION_REQUIRED` refusal.
 */
const isVerificationRequired = (failure: unknown): boolean =>
  hasStatus(failure, 403) && errorCode(failure) === EMAIL_VERIFICATION_REQUIRED;

/**
 * Creates an account. The register route answers a new address and a taken
 * one with the same 403 `EMAIL_VERIFICATION_REQUIRED` and no session, so the
 * form shows one neutral "check your email" page for both and never says which
 * addresses are taken. Should a deployment still issue a session at sign up,
 * it is adopted from the answer and the guest guard carries the person on to
 * `returnTo` or their workspaces. The line above the button links the
 * terms and privacy policy the account is made under, and the provider buttons
 * below offer sign up through a provider instead. A `returnTo`, such as an
 * invite link's join page, is carried through so the new account lands back
 * where it started.
 */
const Register: React.FC = () => {
  const [email, setEmail] = useState('');
  const [displayName, setDisplayName] = useState('');
  const [password, setPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [checkEmail, setCheckEmail] = useState<string | null>(null);
  const [searchParams] = useSearchParams();
  const requested = searchParams.get('returnTo');
  const returnTo =
    requested === null ? undefined : safeReturnPath(requested, '/workspaces');
  const loginPath =
    returnTo === undefined
      ? '/login'
      : `/login?returnTo=${encodeURIComponent(returnTo)}`;
  const client = getIdentityClient();

  const handleSubmit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setError(null);

    if (email.trim() === '' || password === '') {
      setError('Enter an email address and a password.');
      return;
    }
    if (password !== confirmPassword) {
      setError('The two passwords do not match.');
      return;
    }
    if (password.length < 8) {
      setError('Use a password of at least 8 characters.');
      return;
    }
    if (client === null) {
      setError('Registration is not available in this deployment.');
      return;
    }

    setIsSubmitting(true);
    try {
      const name = displayName.trim();
      const outcome = await client.signUp({
        email: email.trim(),
        password,
        ...(name === '' ? {} : { attributes: { display_name: name } }),
      });
      if (outcome.signedIn) return;
      setCheckEmail(email.trim());
    } catch (failure) {
      if (isVerificationRequired(failure)) {
        setCheckEmail(email.trim());
        return;
      }
      setError(
        errorMessage(failure, 'That account could not be created. Try again.')
      );
    } finally {
      setIsSubmitting(false);
    }
  };

  if (checkEmail !== null) {
    return (
      <AuthLayout title="Check your email">
        <div data-testid="register-check-email" className="space-y-5">
          <ConfirmationAlert
            message={`If ${checkEmail} can be used for a new account, a verification link is on its way. If the address already has an account, sign in instead.`}
          />
          <AuthRedirectLink
            text="Already verified?"
            linkText="Sign in"
            to={loginPath}
          />
        </div>
      </AuthLayout>
    );
  }

  return (
    <AuthLayout
      title="Create an account"
      subtitle="Set up an account, then create or join a workspace."
    >
      <AuthForm onSubmit={(event) => void handleSubmit(event)}>
        <Field
          id="email"
          label="Email address"
          name="email"
          type="email"
          autoComplete="email"
          required
          value={email}
          onChange={(event) => setEmail(event.target.value)}
          disabled={isSubmitting}
        />
        <Field
          id="display-name"
          label="Display name"
          name="display-name"
          type="text"
          autoComplete="name"
          value={displayName}
          onChange={(event) => setDisplayName(event.target.value)}
          disabled={isSubmitting}
        />
        <Field
          id="password"
          label="Password"
          name="password"
          type="password"
          autoComplete="new-password"
          required
          value={password}
          onChange={(event) => setPassword(event.target.value)}
          disabled={isSubmitting}
        />
        <Field
          id="confirm-password"
          label="Confirm password"
          name="confirm-password"
          type="password"
          autoComplete="new-password"
          required
          value={confirmPassword}
          onChange={(event) => setConfirmPassword(event.target.value)}
          disabled={isSubmitting}
        />

        <ErrorAlert message={error} />

        <p className="text-xs text-text-muted" data-testid="register-agreement">
          By signing up you agree to the{' '}
          <TextLink to={TERMS_PATH}>Terms of Service</TextLink> and the{' '}
          <TextLink to={PRIVACY_PATH}>Privacy Policy</TextLink>.
        </p>

        <AuthSubmitButton type="submit" disabled={isSubmitting}>
          {isSubmitting ? 'Creating account' : 'Create account'}
        </AuthSubmitButton>
      </AuthForm>

      <div className="hidden space-y-4 has-[a]:block">
        <div className="flex items-center gap-3 text-2xs text-text-faint">
          <span className="h-px flex-1 bg-line" />
          or
          <span className="h-px flex-1 bg-line" />
        </div>
        <OAuthProviderButtons
          {...(returnTo === undefined ? {} : { returnTo })}
          disabled={isSubmitting}
        />
      </div>

      <AuthRedirectLink
        text="Already have an account?"
        linkText="Sign in"
        to={loginPath}
      />
    </AuthLayout>
  );
};

export default Register;

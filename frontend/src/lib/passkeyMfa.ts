/**
 * Copy for a failed step of the sign-in flow, keyed on the identity error code
 * `useSignInFlow` reports and on which answer the person gave.
 */

import type { AuthErrorCode } from '@webbpulse/auth';

/** The answer a sign-in submit carried. */
export type SignInAttempt = 'password' | 'code' | 'passkey';

/** A failed submit as the sign-in flow reports it. */
export interface SignInFailure {
  /** The answer that failed. */
  attempt: SignInAttempt;
  /** The identity error code, or null for a failure the contract does not model. */
  error: AuthErrorCode | null;
  /** The flow's own sentence for the failure, or null when nothing failed. */
  message: string | null;
  /** Whether the second leg offers a TOTP code beside the passkey. */
  canUseCode: boolean;
}

/**
 * Why a sign-in step did not go through, in a sentence that names the way
 * forward, or null when the last submit did not fail.
 *
 * @param failure - The failed submit and what the second leg offers.
 * @returns The copy to show, or null.
 */
export const describeSignInFailure = ({
  attempt,
  error,
  message,
  canUseCode,
}: SignInFailure): string | null => {
  if (message === null) return null;
  if (error === 'MFA_TICKET_INVALID') {
    return 'That sign-in attempt has expired. Sign in again.';
  }
  if (attempt === 'password') {
    return 'That email address and password did not match an account.';
  }
  if (attempt === 'code') return 'That code was not accepted. Try again.';
  if (error === 'PASSKEY_NONE_REGISTERED') {
    return canUseCode
      ? 'This account has no passkey. Enter the code from your authenticator app.'
      : 'This account has no passkey. Sign in again another way.';
  }
  return message;
};

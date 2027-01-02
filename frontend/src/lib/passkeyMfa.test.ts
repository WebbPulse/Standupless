/**
 * The copy shown when a step of the sign-in flow does not go through.
 */

import { describe, expect, it } from 'vitest';
import { describeSignInFailure } from './passkeyMfa';

describe('describeSignInFailure', () => {
  it('shows nothing when the last submit did not fail', () => {
    expect(
      describeSignInFailure({
        attempt: 'password',
        error: null,
        message: null,
        canUseCode: true,
      })
    ).toBeNull();
  });

  it('keeps the account lookup vague after a refused password', () => {
    expect(
      describeSignInFailure({
        attempt: 'password',
        error: 'INVALID_CREDENTIALS',
        message: 'Invalid credentials',
        canUseCode: false,
      })
    ).toBe('That email address and password did not match an account.');
  });

  it.each(['password', 'code'] as const)(
    'does not blame the %s when the sign in failed for another reason',
    (attempt) => {
      expect(
        describeSignInFailure({
          attempt,
          error: null,
          message: 'The account is unknown.',
          canUseCode: true,
        })
      ).toBe('Sign-in could not be completed. Try again.');
    }
  );

  it('asks for another code after a refused code', () => {
    expect(
      describeSignInFailure({
        attempt: 'code',
        error: 'INVALID_MFA_CODE',
        message: 'Invalid code',
        canUseCode: true,
      })
    ).toBe('That code was not accepted. Try again.');
  });

  it('sends an expired attempt back to sign in, whatever answered it', () => {
    for (const attempt of ['code', 'passkey'] as const) {
      expect(
        describeSignInFailure({
          attempt,
          error: 'MFA_TICKET_INVALID',
          message: 'expired',
          canUseCode: true,
        })
      ).toBe('That sign-in attempt has expired. Sign in again.');
    }
  });

  it('points at the code only when the account has one', () => {
    const failure = {
      attempt: 'passkey',
      error: 'PASSKEY_NONE_REGISTERED',
      message: 'none',
    } as const;

    expect(describeSignInFailure({ ...failure, canUseCode: true })).toBe(
      'This account has no passkey. Enter the code from your authenticator app.'
    );
    expect(describeSignInFailure({ ...failure, canUseCode: false })).toBe(
      'This account has no passkey. Sign in again another way.'
    );
  });

  it('falls back to the flow sentence for any other passkey failure', () => {
    expect(
      describeSignInFailure({
        attempt: 'passkey',
        error: null,
        message: 'This browser cannot use passkeys.',
        canUseCode: true,
      })
    ).toBe('This browser cannot use passkeys.');
  });
});

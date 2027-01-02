/**
 * Whether the page load failed to restore the session it was opened with.
 */

import { useCallback, useState } from 'react';
import { AuthSessionEndedError } from '@webbpulse/auth';
import { useAuthState } from '@webbpulse/auth/react';

/** What a sign-in screen needs to explain a failed page load. */
export interface RestoreFailure {
  /** True until dismissed when the page load could not restore the session. */
  failed: boolean;
  /** Stops reporting it, called when the person starts a sign-in. */
  dismiss: () => void;
}

/**
 * Whether an error is the one a page load records when its refresh fails. A
 * sign-in refused for naming no account has the same reason but no cause.
 *
 * @param error - The error the auth state holds.
 * @returns True when restoring the session failed.
 */
const isRestoreFailure = (error: Error | null): boolean =>
  error instanceof AuthSessionEndedError &&
  (error.reason === 'no-session' ||
    (error.reason === 'account-unknown' && error.cause !== undefined));

/**
 * Reads the page load's failure once, when the sign-in screen mounts. The auth
 * state holds only the latest error, which an automatic passkey request sets
 * and clears as well, so following it would show or lose the reason wrongly.
 *
 * @returns Whether the page load failed, and how to dismiss it.
 */
export const useRestoreFailure = (): RestoreFailure => {
  const { error } = useAuthState();
  const [failed, setFailed] = useState(() => isRestoreFailure(error));
  const dismiss = useCallback(() => {
    setFailed(false);
  }, []);
  return { failed, dismiss };
};

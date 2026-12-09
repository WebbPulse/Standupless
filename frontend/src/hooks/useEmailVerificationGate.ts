/**
 * Decides whether a signed in session may see workspace pages yet. A page that
 * makes workspace calls asks this first, so an account the API would refuse
 * sees the pending verification screen rather than a run of failed requests.
 */

import { useSyncExternalStore } from 'react';
import {
  emailNotVerifiedToken,
  subscribeToEmailNotVerified,
} from '../api/emailNotVerified';
import { getIdentityClient } from '../api/identityClient';
import { useAuth } from './useAuth';

/**
 * What a signed in page should render: the page itself, the pending
 * verification screen, or the screen for a profile that could not be read.
 */
export type EmailVerificationGate = 'clear' | 'pending' | 'unresolved';

/**
 * Reads the gate for the current session.
 *
 * A signed out or still settling session is `clear`, because the route guards
 * own those cases. A signed in session with no profile is `unresolved`, since
 * nothing says whether the API will accept it. An account whose profile says it
 * is unverified, or whose current token the API has already refused with
 * `EMAIL_NOT_VERIFIED`, is `pending`. A refreshed token or a sign out no longer
 * matches the refused one, so the gate lifts without being cleared.
 *
 * @returns The gate the current session sits behind.
 */
export const useEmailVerificationGate = (): EmailVerificationGate => {
  const { isAuthenticated, isLoading, user } = useAuth();
  const refused = useSyncExternalStore(
    subscribeToEmailNotVerified,
    emailNotVerifiedToken
  );

  if (isLoading || !isAuthenticated) return 'clear';
  if (user === null) return 'unresolved';
  if (user.email_verified === false) return 'pending';
  if (refused !== null && refused === getIdentityClient()?.getAccessToken()) {
    return 'pending';
  }
  return 'clear';
};

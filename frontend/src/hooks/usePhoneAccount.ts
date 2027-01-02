/**
 * Keeps a phone's screen free of notifications that belong to an account no
 * longer signed in on it, however that session ended.
 */

import { useEffect, useRef } from 'react';
import { isMobileShell } from '../lib/mobile';

/**
 * Settles whose notifications this phone may show, at each start and each
 * change of account. A start that could not reach the server settles nothing,
 * since it cannot tell who is signed in. Does nothing outside the mobile app.
 *
 * @param userId - The signed in account, or undefined while signed out.
 * @param isLoading - Whether the session is still unknown.
 * @param failed - Whether the session could not be checked.
 */
export const usePhoneAccount = (
  userId: string | undefined,
  isLoading: boolean,
  failed: boolean
): void => {
  const signedIn = useRef(false);

  useEffect(() => {
    if (!isMobileShell()) return;
    if (userId === undefined) {
      if (isLoading || (failed && !signedIn.current)) return;
    }
    signedIn.current = userId !== undefined;
    void import('../lib/mobilePush')
      .then(({ settlePhoneAccount }) => settlePhoneAccount(userId ?? null))
      .catch(() => undefined);
  }, [userId, isLoading, failed]);
};

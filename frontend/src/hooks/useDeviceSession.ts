/**
 * Keeps this tab in step with the browser's session, so a sign out in one tab
 * ends the others too.
 */

import { useLayoutEffect, useRef } from 'react';
import {
  DEVICE_SESSION_STORAGE_KEY,
  SESSION_OVER_EVENT,
  declareSessionOver,
  isDeviceSessionCurrent,
  joinDeviceSession,
  listenForSessions,
} from '../lib/deviceSession';
import { dropInviteTokens } from '../lib/inviteToken';
import { reloadPage } from '../lib/reloadPage';
import { stopQueryPersistence } from '../lib/queryPersistence';

/**
 * Joins the browser's session for the signed in account and, once another tab
 * has ended it, stops saving, hides the page and reloads it. The reload asks
 * the server who is signed in, so the page shows the sign in screen or the new
 * account and never the old account's records. A hidden tab hears of it at once, and a
 * frozen one checks when it is shown again. It joins in a layout effect, so
 * nothing below it reads or saves first. It listens while signed out too, for
 * a tab that finds another session before its own is known. It reloads at most
 * once, also when the account is dropped while the tab is leaving.
 *
 * @param userId - The signed in account, or undefined while signed out.
 */
export const useDeviceSession = (userId: string | undefined): void => {
  const leaving = useRef(false);
  useLayoutEffect(() => {
    if (userId !== undefined) joinDeviceSession(userId);
    const leave = (): void => {
      if (leaving.current) return;
      leaving.current = true;
      stopQueryPersistence();
      dropInviteTokens();
      reloadPage();
    };
    const check = (): void => {
      if (isDeviceSessionCurrent()) return;
      declareSessionOver();
      leave();
    };
    const hear = (event: StorageEvent): void => {
      if (event.key === null || event.key === DEVICE_SESSION_STORAGE_KEY) {
        check();
      }
    };
    globalThis.addEventListener(SESSION_OVER_EVENT, leave);
    globalThis.addEventListener('storage', hear);
    globalThis.addEventListener('pageshow', check);
    globalThis.addEventListener('focus', check);
    document.addEventListener('visibilitychange', check);
    const stopListening = listenForSessions();
    check();
    return () => {
      stopListening();
      globalThis.removeEventListener(SESSION_OVER_EVENT, leave);
      globalThis.removeEventListener('storage', hear);
      globalThis.removeEventListener('pageshow', check);
      globalThis.removeEventListener('focus', check);
      document.removeEventListener('visibilitychange', check);
    };
  }, [userId]);
};

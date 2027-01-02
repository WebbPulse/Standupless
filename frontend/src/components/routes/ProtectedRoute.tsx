/**
 * Guards routes that need a signed-in user.
 */

import type React from 'react';
import { useEffect } from 'react';
import {
  RequireAuth,
  type ReturnCarrier,
  type ReturnLocation,
} from '@webbpulse/auth/react-router';
import { Outlet, useLocation } from 'react-router-dom';
import { useEmailVerificationGate } from '../../hooks/useEmailVerificationGate';
import { usePinnedViewport } from '../../hooks/usePinnedViewport';
import { isNewIssuePath } from '../../lib/newIssueUrl';
import { isWorkspacePath } from '../../lib/paths';
import { hasSignedInHint } from '../../lib/signedInHint';
import { dismissAllToasts } from '../../lib/toast';
import BootSplash from '../layout/BootSplash';
import WorkspaceSkeleton from '../layout/WorkspaceSkeleton';
import PendingVerification from '../auth/PendingVerification';
import ProfileUnavailable from '../auth/ProfileUnavailable';

/**
 * How the return path travels to the sign-in page: a prefilled new issue link
 * goes in `returnTo`, so the visitor lands back on the dialog with its fields
 * set, and every other path rides in router state.
 *
 * @param location - The path the visitor was headed to.
 * @returns The carrier for it.
 */
const returnVia = (location: ReturnLocation): ReturnCarrier =>
  isNewIssuePath(location.pathname) ? 'query' : 'state';

/**
 * The signed in column the route renders in, once the session is known to
 * hold a user.
 *
 * It renders in a column the height of the viewport, so the workspace shell's
 * panes fill it. The column is the containing block for every absolutely
 * positioned element below it and clips them, so a visually hidden label or
 * input at the foot of a long page can never stretch the document past the
 * viewport. The document itself is locked while the column is mounted,
 * through the `data-app-shell` rule in the global stylesheet, so only the
 * panes inside the shell scroll. That rule also drops the body's minimum
 * height, so the document is exactly as tall as the shell and has no room to
 * scroll, and `usePinnedViewport` returns the document to its origin if script
 * or the on screen keyboard moves it anyway, so the top bar is never left
 * above the screen on a phone.
 *
 * An account whose email is not yet verified sees the pending verification
 * screen in place of the route, so none of the workspace calls the API would
 * refuse it are made. The same screen replaces the route the moment any call
 * comes back 403 `EMAIL_NOT_VERIFIED`, and the notices the failed calls raised
 * are dropped, so the person sees what to do rather than an error. A signed in
 * session whose profile failed to load sees a retry screen instead of the
 * route, because nothing yet says the API will accept it.
 */
const SignedInShell: React.FC = () => {
  const gate = useEmailVerificationGate();
  usePinnedViewport();

  useEffect(() => {
    if (gate === 'pending') dismissAllToasts();
  }, [gate]);

  if (gate === 'unresolved') {
    return <ProfileUnavailable />;
  }

  if (gate === 'pending') {
    return <PendingVerification />;
  }

  return (
    <div
      data-app-shell=""
      data-testid="app-shell"
      className="relative flex h-dvh flex-col overflow-clip"
    >
      <div
        data-testid="app-shell-body"
        className="relative flex min-h-0 flex-1 flex-col overflow-y-auto"
      >
        <Outlet />
      </div>
    </div>
  );
};

/**
 * What fills the screen while the session has never settled: the workspace's
 * empty chrome for a browser that last held a session and is opening a
 * workspace link, and the cold start screen for everyone else, so a signed out
 * visitor is never shown an app they are about to be turned away from. The
 * marker decides only which placeholder to draw. It grants nothing, and the
 * guard still waits for the session itself.
 */
const SessionFallback: React.FC = () => {
  const { pathname } = useLocation();
  return isWorkspacePath(pathname) && hasSignedInHint() ? (
    <WorkspaceSkeleton />
  ) : (
    <BootSplash />
  );
};

/**
 * Guards routes that need a signed-in user through the shared `RequireAuth`:
 * a placeholder while the session has never settled, a redirect to
 * login when no session is held, and the signed in shell otherwise. The guard
 * gates on `isLoading` and `isAuthenticated` only, so a token call made from
 * inside the route keeps the page mounted.
 */
const ProtectedRoute: React.FC = () => (
  <RequireAuth
    signInPath="/login"
    returnVia={returnVia}
    fallback={<SessionFallback />}
  >
    <SignedInShell />
  </RequireAuth>
);

export default ProtectedRoute;

/**
 * Guards routes that need a signed-in user.
 */

import type React from 'react';
import { useEffect } from 'react';
import { Navigate, Outlet, useLocation } from 'react-router-dom';
import { useAuth } from '../../hooks/useAuth';
import { useEmailVerificationGate } from '../../hooks/useEmailVerificationGate';
import { usePinnedViewport } from '../../hooks/usePinnedViewport';
import { isNewIssuePath } from '../../lib/newIssueUrl';
import { dismissAllToasts } from '../../lib/toast';
import BootSplash from '../layout/BootSplash';
import PendingVerification from '../auth/PendingVerification';
import ProfileUnavailable from '../auth/ProfileUnavailable';

/**
 * Shows the cold start screen while the session has never settled, redirects to login when
 * no session is held, and renders the route otherwise. `isLoading` is true only
 * until the session first settles, so a token call made from inside the route
 * keeps the page mounted, and `isAuthenticated` stays true for the duration of
 * such a call, so neither branch fires mid-request.
 *
 * A signed in page renders in a column the height of the viewport, so the
 * workspace shell's panes fill it.
 *
 * The column is the containing block for every absolutely positioned element
 * below it and clips them, so a visually hidden label or input at the foot of a
 * long page can never stretch the document past the viewport. The document
 * itself is locked while the column is mounted, through the `data-app-shell`
 * rule in the global stylesheet, so only the panes inside the shell scroll.
 * That rule also drops the body's minimum height, so the document is exactly
 * as tall as the shell and has no room to scroll, and `usePinnedViewport`
 * returns the document to its origin if script or the on screen keyboard
 * moves it anyway, so the top bar is never left above the screen on a phone.
 *
 * An account whose email is not yet verified sees the pending verification
 * screen in place of the route, so none of the workspace calls the API would
 * refuse it are made. The same screen replaces the route the moment any call
 * comes back 403 `EMAIL_NOT_VERIFIED`, and the notices the failed calls raised
 * are dropped, so the person sees what to do rather than an error. A signed in
 * session whose profile failed to load sees a retry screen instead of the
 * route, because nothing yet says the API will accept it.
 *
 * A prefilled new issue link sends the visitor to sign in with the link in
 * `returnTo`, so they land back on the dialog with its fields set.
 */
const ProtectedRoute: React.FC = () => {
  const { isAuthenticated, isLoading } = useAuth();
  const gate = useEmailVerificationGate();
  const location = useLocation();
  usePinnedViewport();

  useEffect(() => {
    if (gate === 'pending') dismissAllToasts();
  }, [gate]);

  if (isLoading) {
    return <BootSplash />;
  }

  if (!isAuthenticated) {
    if (isNewIssuePath(location.pathname)) {
      const back = `${location.pathname}${location.search}`;
      return (
        <Navigate
          to={`/login?returnTo=${encodeURIComponent(back)}`}
          state={{ from: location }}
          replace
        />
      );
    }
    return <Navigate to="/login" state={{ from: location }} replace />;
  }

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

export default ProtectedRoute;

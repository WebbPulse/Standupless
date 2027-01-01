/**
 * Redeems the token an invite link carries. The route is not behind
 * `ProtectedRoute`: a signed-out person following an invite link is sent to
 * login with a `returnTo` back to this page. The token waits in this tab's
 * session storage meanwhile, never in `returnTo`, and is redeemed once they
 * land back here signed in.
 */

import type React from 'react';
import { useEffect, useRef, useState } from 'react';
import { Navigate, useLocation } from 'react-router-dom';
import { usePolledQuery } from '@webbpulse/api-client/react';
import { useQueryAuth } from '@webbpulse/auth/react';
import { WorkspaceReadArraySchema } from '../../api/derivedSchemas';
import { acceptInvite, listWorkspaces } from '../../api/workspaces';
import AccountShell from '../../components/layout/AccountShell';
import { ErrorAlert } from '../../components/ui/alert';
import TextLink from '../../components/ui/link';
import Spinner from '../../components/ui/spinner';
import PendingVerification from '../../components/auth/PendingVerification';
import ProfileUnavailable from '../../components/auth/ProfileUnavailable';
import { useAuth } from '../../hooks/useAuth';
import { useEmailVerificationGate } from '../../hooks/useEmailVerificationGate';
import { useInviteToken } from '../../hooks/useInviteToken';
import { errorMessage, isEmailNotVerified } from '../../lib/errors';
import { dropInviteToken, isInviteTokenSpent } from '../../lib/inviteToken';
import { LOOKUP_POLL_MS } from '../../lib/polling';
import { WORKSPACES_KEY } from '../../lib/queryKeys';

/** What the redemption is doing right now. */
type AcceptState = 'accepting' | 'accepted' | 'failed';

/**
 * Accepts the invite once the session has settled, then points at the
 * workspace it joined.
 */
const AcceptPanel: React.FC<{ token: string }> = ({ token }) => {
  const location = useLocation();
  const { isAuthenticated, isLoading } = useAuth();
  const gate = useEmailVerificationGate();
  const attempted = useRef(false);
  const known = useRef<ReadonlySet<string>>(new Set());
  const [state, setState] = useState<AcceptState>('accepting');
  const [message, setMessage] = useState<string | null>(null);
  const auth = useQueryAuth();
  const {
    data: workspaces,
    error: workspacesError,
    refetch,
  } = usePolledQuery(({ signal }) => listWorkspaces(signal), {
    parse: WorkspaceReadArraySchema,
    intervalMs: LOOKUP_POLL_MS,
    enabled: !isLoading && isAuthenticated && gate === 'clear',
    queryKey: WORKSPACES_KEY,
    auth,
  });
  const listed = workspaces !== null || workspacesError !== null;
  const workspace =
    state === 'accepted'
      ? (workspaces?.find((item) => !known.current.has(item.id)) ?? null)
      : null;

  useEffect(() => {
    if (isLoading || !isAuthenticated) return;
    if (gate !== 'clear') {
      attempted.current = false;
      return;
    }
    if (attempted.current || !listed) return;
    attempted.current = true;
    known.current = new Set((workspaces ?? []).map((item) => item.id));

    acceptInvite(token)
      .then(async () => {
        dropInviteToken('invite');
        await refetch();
        setState('accepted');
      })
      .catch((error: unknown) => {
        if (isEmailNotVerified(error)) return;
        if (isInviteTokenSpent(error)) dropInviteToken('invite');
        setMessage(
          errorMessage(
            error,
            'That invite could not be accepted. It may have expired or been revoked.'
          )
        );
        setState('failed');
      });
  }, [isLoading, isAuthenticated, gate, token, listed, workspaces, refetch]);

  if (isLoading) {
    return <Spinner label="Checking your session" />;
  }

  if (!isAuthenticated) {
    const returnTo = `${location.pathname}${location.search}`;
    return (
      <Navigate
        to={`/login?returnTo=${encodeURIComponent(returnTo)}`}
        replace
      />
    );
  }

  if (gate === 'unresolved') {
    return <ProfileUnavailable />;
  }

  if (gate === 'pending') {
    return <PendingVerification />;
  }

  return (
    <AccountShell width="narrow">
      <div className="space-y-5 rounded-lg border border-line bg-bg p-6">
        <h1 className="text-lg font-semibold">Accept invite</h1>

        {state === 'accepting' && <Spinner label="Accepting your invite" />}

        {state === 'failed' && (
          <>
            <ErrorAlert message={message} />
            <p className="text-sm text-text-muted">
              <TextLink to="/workspaces">Go to your workspaces</TextLink>
            </p>
          </>
        )}

        {state === 'accepted' && (
          <>
            <p role="status" className="text-sm text-text">
              You have joined
              {workspace === null ? ' the workspace' : ` ${workspace.name}`}.
            </p>
            <p className="text-sm text-text-muted">
              <TextLink
                to={workspace === null ? '/workspaces' : `/w/${workspace.slug}`}
              >
                {workspace === null
                  ? 'Go to your workspaces'
                  : 'Open the workspace'}
              </TextLink>
            </p>
          </>
        )}
      </div>
    </AccountShell>
  );
};

/** Finds the link's token, then redeems it. */
const InviteLink: React.FC = () => {
  const { token, moving } = useInviteToken('invite');

  if (moving) return <Spinner label="Opening your invite" />;
  if (token === null) {
    return (
      <main className="flex min-h-screen flex-col items-center px-4 pt-[20vh] pb-12 text-center">
        <div className="max-w-sm space-y-2">
          <h1 className="text-xl font-semibold">Invite link</h1>
          <p className="text-sm text-text-muted">
            This page is missing its invite token. Open the invite link again,
            or ask whoever invited you to send you a new one.
          </p>
        </div>
      </main>
    );
  }
  return <AcceptPanel key={token} token={token} />;
};

/** The page, which asks the browser to send its address to no other site. */
const AcceptInvite: React.FC = () => (
  <>
    <meta name="referrer" content="no-referrer" />
    <InviteLink />
  </>
);

export default AcceptInvite;

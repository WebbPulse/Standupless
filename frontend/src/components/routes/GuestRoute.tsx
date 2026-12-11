/**
 * Guards routes meant for signed-out users.
 */

import type React from 'react';
import { RequireGuest } from '@webbpulse/auth/react-router';
import { identityOrigin } from '../../api/identityClient';
import { AUTHORIZE_PATH } from '../../lib/authorizeReturn';
import BootSplash from '../layout/BootSplash';

/** The identity paths a signed in visitor may be handed straight back to. */
const HAND_OFF_PATHS = [AUTHORIZE_PATH] as const;

/**
 * Guards signed-out routes through the shared `RequireGuest`: the cold start
 * screen while the session has never settled, then a signed in user is sent
 * on, honouring a same-origin `returnTo`, or handed back to an MCP authorize
 * URL on the API origin unless the API asked for a fresh sign in with
 * `prompt=login`. The redirect waits on `!isBusy`, so a sign in already in
 * flight keeps the page mounted and holds its state, which is what carries an
 * MFA challenge from the first leg to the second.
 */
const GuestRoute: React.FC = () => (
  <RequireGuest
    home="/workspaces"
    signInPath="/login"
    handOffPaths={HAND_OFF_PATHS}
    identityOrigin={identityOrigin()}
    fallback={<BootSplash />}
  />
);

export default GuestRoute;

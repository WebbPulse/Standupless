/**
 * The passkey sign-in button, hidden unless the browser supports WebAuthn and
 * the deployment enables passwordless sign in. The shared
 * `usePasskeySignInButton` hook answers both questions, arms the email
 * autofill ceremony and runs the click ceremony. It also stays hidden in the
 * desktop app, whose window has no dependable platform authenticator, so a
 * ceremony could hang.
 */

import type React from 'react';
import { useCallback } from 'react';
import type { PasskeySignInOutcome } from '@webbpulse/auth';
import { usePasskeySignInButton } from '@webbpulse/auth/react';
import { LuKeyRound } from 'react-icons/lu';
import {
  PASSKEY_AVAILABILITY_PATH,
  getIdentityClient,
  identityUrl,
  passkeyLoginAvailability,
} from '../../api/identityClient';
import { isDesktopShell } from '../../lib/desktop';
import Button from '../ui/button';

/** Props for PasskeySignInButton: the email hint and the outcome callbacks. */
export interface PasskeySignInButtonProps {
  /** Whatever is in the email field, so a known user skips the chooser. */
  email?: string;
  /** Called for every outcome except a cancellation, which is silent. */
  onResult: (result: PasskeySignInOutcome) => void | Promise<void>;
  /**
   * Called when the ceremony throws, which the client reserves for a network
   * failure or a server error it could not turn into an outcome.
   */
  onError?: (error: unknown) => void;
  disabled?: boolean;
  /** Whether to arm conditional mediation on mount. Off in tests by default. */
  conditional?: boolean;
}

/**
 * A button that runs a passkey ceremony, or nothing when it is not offered.
 * The conditional request armed on mount can be refused by a browser that
 * passed the support probe but holds no discoverable credentials; that settles
 * as an `unsupported` outcome rather than a throw, so the plain button stays.
 *
 * @param props - The email hint, outcome callbacks and disabled state.
 * @returns The button, or null when passkey sign-in is not offered here.
 */
const PasskeySignInButton: React.FC<PasskeySignInButtonProps> = ({
  email,
  onResult,
  onError,
  disabled = false,
  conditional = true,
}) => {
  const probe = useCallback(
    () => passkeyLoginAvailability(identityUrl(PASSKEY_AVAILABILITY_PATH)),
    []
  );
  const button = usePasskeySignInButton({
    client: getIdentityClient(),
    probe,
    ...(email === undefined ? {} : { email }),
    onResult,
    ...(onError === undefined ? {} : { onError }),
    conditional,
    enabled: !isDesktopShell(),
  });

  if (!button.offered) return null;

  return (
    <Button
      variant="secondary"
      className="w-full"
      onClick={() => void button.signIn()}
      disabled={disabled || button.busy}
    >
      <LuKeyRound className="h-3.5 w-3.5" aria-hidden="true" />
      <span>
        {button.busy ? 'Waiting for your passkey' : 'Sign in with a passkey'}
      </span>
    </Button>
  );
};

export default PasskeySignInButton;

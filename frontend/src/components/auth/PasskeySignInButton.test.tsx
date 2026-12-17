/**
 * The passkey sign-in button: never offered inside the desktop app, and in a
 * browser a click runs the ceremony with the typed email and hands back every
 * outcome but a cancellation, or the failure when the ceremony throws.
 */

import type { AuthClient, PasskeySignInOutcome } from '@webbpulse/auth';
import { stubAuthClient } from '@webbpulse/auth/testing';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import PasskeySignInButton from './PasskeySignInButton';

let client: AuthClient<unknown> = stubAuthClient();
let desktopShell = false;
const probe = vi.fn<() => Promise<'available' | 'unavailable' | 'unknown'>>();

vi.mock('../../api/identityClient', () => ({
  PASSKEY_AVAILABILITY_PATH: '/api/auth/passkeys/availability',
  getIdentityClient: () => client,
  identityUrl: (path: string) => `https://api.example.com${path}`,
  passkeyLoginAvailability: () => probe(),
}));

vi.mock('../../lib/desktop', () => ({
  isDesktopShell: () => desktopShell,
}));

const SIGNED_IN: PasskeySignInOutcome = {
  ok: true,
  kind: 'signed-in',
  user: null,
  expiresIn: undefined,
};

beforeEach(() => {
  client = stubAuthClient();
  desktopShell = false;
  probe.mockReset();
  probe.mockResolvedValue('available');
  vi.stubGlobal('PublicKeyCredential', class {});
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('PasskeySignInButton', () => {
  it('is not offered inside the desktop shell and never starts a ceremony', async () => {
    desktopShell = true;
    const ceremony = vi.spyOn(client, 'signInWithPasskey');
    const { container } = render(
      <PasskeySignInButton onResult={vi.fn()} conditional={false} />
    );
    await waitFor(() => expect(container).toBeEmptyDOMElement());
    expect(probe).not.toHaveBeenCalled();
    expect(ceremony).not.toHaveBeenCalled();
  });

  it('runs the ceremony with the typed email and reports the outcome', async () => {
    const ceremony = vi
      .spyOn(client, 'signInWithPasskey')
      .mockResolvedValue(SIGNED_IN);
    const onResult = vi.fn();
    render(
      <PasskeySignInButton
        email="  ada@example.com "
        onResult={onResult}
        conditional={false}
      />
    );
    fireEvent.click(
      await screen.findByRole('button', { name: 'Sign in with a passkey' })
    );
    await waitFor(() => expect(onResult).toHaveBeenCalledWith(SIGNED_IN));
    expect(ceremony).toHaveBeenCalledWith({
      email: 'ada@example.com',
      mediation: 'optional',
    });
  });

  it('runs the discoverable flow when the email field is blank', async () => {
    const ceremony = vi
      .spyOn(client, 'signInWithPasskey')
      .mockResolvedValue(SIGNED_IN);
    render(
      <PasskeySignInButton email="  " onResult={vi.fn()} conditional={false} />
    );
    fireEvent.click(
      await screen.findByRole('button', { name: 'Sign in with a passkey' })
    );
    await waitFor(() =>
      expect(ceremony).toHaveBeenCalledWith({ mediation: 'optional' })
    );
  });

  it('stays silent when the passkey prompt is closed', async () => {
    const ceremony = vi.spyOn(client, 'signInWithPasskey').mockResolvedValue({
      ok: false,
      reason: 'cancelled',
      code: undefined,
      message: 'The passkey prompt was closed.',
    });
    const onResult = vi.fn();
    render(<PasskeySignInButton onResult={onResult} conditional={false} />);
    fireEvent.click(
      await screen.findByRole('button', { name: 'Sign in with a passkey' })
    );
    await waitFor(() => expect(ceremony).toHaveBeenCalled());
    await screen.findByRole('button', { name: 'Sign in with a passkey' });
    expect(onResult).not.toHaveBeenCalled();
  });

  it('hands a thrown ceremony to onError', async () => {
    const failure = new Error('network down');
    vi.spyOn(client, 'signInWithPasskey').mockRejectedValue(failure);
    const onResult = vi.fn();
    const onError = vi.fn();
    render(
      <PasskeySignInButton
        onResult={onResult}
        onError={onError}
        conditional={false}
      />
    );
    fireEvent.click(
      await screen.findByRole('button', { name: 'Sign in with a passkey' })
    );
    await waitFor(() => expect(onError).toHaveBeenCalledWith(failure));
    expect(onResult).not.toHaveBeenCalled();
  });

  it('is not offered when the deployment has passwordless sign in off', async () => {
    probe.mockResolvedValue('unavailable');
    const { container } = render(
      <PasskeySignInButton onResult={vi.fn()} conditional={false} />
    );
    await waitFor(() => expect(probe).toHaveBeenCalled());
    expect(container).toBeEmptyDOMElement();
  });
});

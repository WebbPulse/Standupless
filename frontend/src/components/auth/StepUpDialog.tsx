/**
 * The prompt the `@webbpulse/auth` step-up gate asks for when the server
 * refuses a call with `STEP_UP_REQUIRED`. It offers every way the account can
 * prove a recent sign-in: a passkey, the password, or an authenticator or
 * recovery code, plus signing in again through a connected provider for an
 * account that has none of those. Inside the desktop and mobile apps, which
 * cannot finish a provider sign-in, that last option sends the person to the
 * system browser instead. A successful proof replays the parked call.
 * Too many wrong codes or passwords lock the form for as long as the server
 * asks, and the dialog says how long and holds Verify until then.
 */

import type React from 'react';
import { useEffect, useState } from 'react';
import { useStepUpDialog, type StepUpGate } from '@webbpulse/auth/react';
import { lockoutMessage } from '../../lib/lockout';
import { ErrorAlert } from '../ui/alert';
import Button from '../ui/button';
import Dialog from '../ui/dialog';
import Field from '../ui/field';

/** A way to sign in again through a provider, as a full page navigation. */
export interface ReauthLink {
  label: string;
  href: string;
}

/** Props for StepUpDialog. */
export interface StepUpDialogProps {
  gate: StepUpGate;
  /** What is being confirmed, finishing "Confirm it is you to ...". */
  action: string;
  reauth: ReauthLink[];
  /**
   * Opens the system browser in place of the provider links, for the apps.
   * When given, the links are not shown.
   */
  onContinueInBrowser?: (() => void) | undefined;
}

/**
 * The milliseconds left until `until`, in whole seconds, kept current once a
 * second while it is in the future.
 *
 * @param until - When the wait ends, or null when nothing is waited on.
 * @returns The time left, or 0 when nothing is waited on.
 */
const useRemainingMs = (until: Date | null): number => {
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    if (until === null) return undefined;
    const tick = (): void => setNow(Date.now());
    const first = setTimeout(tick, 0);
    const timer = setInterval(tick, 1000);
    return () => {
      clearTimeout(first);
      clearInterval(timer);
    };
  }, [until]);

  if (until === null) return 0;
  return Math.max(0, Math.floor((until.getTime() - now) / 1000) * 1000);
};

/** The verify prompt, open while the gate holds a parked call. */
export const StepUpDialog: React.FC<StepUpDialogProps> = ({
  gate,
  action,
  reauth,
  onContinueInBrowser,
}) => {
  const dialog = useStepUpDialog(gate);
  const [value, setValue] = useState('');
  const remainingMs = useRemainingMs(dialog.lockedUntil);
  const locked = dialog.lockedUntil !== null;
  const secret = dialog.factor;

  const onSubmit = (event: React.FormEvent): void => {
    event.preventDefault();
    if (dialog.busy) return;
    void dialog.submit(value).then((ok) => {
      if (ok) setValue('');
    });
  };

  const confirmWithPasskey = (): void => {
    if (dialog.busy) return;
    void dialog.submitPasskey().then((ok) => {
      if (ok) setValue('');
    });
  };

  const cancel = (): void => {
    if (dialog.busy) return;
    setValue('');
    dialog.cancel();
  };

  return (
    <Dialog
      open={gate.open}
      onClose={cancel}
      title="Confirm it is you"
      size="sm"
    >
      <form className="space-y-4" onSubmit={onSubmit}>
        <p className="text-sm text-text-muted">
          Sign in again to {action}. This keeps someone with your open session
          from changing how you sign in.
        </p>
        <Button
          type="button"
          variant="secondary"
          className="w-full"
          onClick={confirmWithPasskey}
          disabled={dialog.busy}
        >
          Use a passkey
        </Button>
        <div className="space-y-2">
          <Field
            id="step-up-secret"
            label={
              secret === 'password'
                ? 'Password'
                : 'Authenticator or recovery code'
            }
            type={secret === 'password' ? 'password' : 'text'}
            value={value}
            autoComplete={
              secret === 'password' ? 'current-password' : 'one-time-code'
            }
            onChange={(event) => setValue(event.target.value)}
            disabled={dialog.busy}
          />
          <button
            type="button"
            className="text-xs text-text-muted underline underline-offset-2 hover:text-text disabled:opacity-50"
            onClick={() => {
              setValue('');
              dialog.setFactor(secret === 'password' ? 'code' : 'password');
            }}
            disabled={dialog.busy}
          >
            {secret === 'password'
              ? 'Use an authenticator or recovery code instead'
              : 'Use your password instead'}
          </button>
        </div>
        {onContinueInBrowser !== undefined && (
          <div className="space-y-2 border-t border-line pt-3">
            <p className="text-xs text-text-muted">
              No password or code? Signing in again with a connected account
              happens in your browser.
            </p>
            <Button
              type="button"
              variant="secondary"
              className="w-full"
              onClick={onContinueInBrowser}
              disabled={dialog.busy}
            >
              Continue in browser
            </Button>
          </div>
        )}
        {onContinueInBrowser === undefined && reauth.length > 0 && (
          <div className="space-y-1 border-t border-line pt-3">
            <p className="text-xs text-text-muted">
              No password or code? Sign in again, then come back here.
            </p>
            <ul className="space-y-1">
              {reauth.map((link) => (
                <li key={link.href}>
                  <a
                    href={link.href}
                    className="text-sm font-medium text-text underline underline-offset-2 hover:text-text-muted"
                  >
                    {link.label}
                  </a>
                </li>
              ))}
            </ul>
          </div>
        )}
        <ErrorAlert
          message={locked ? lockoutMessage(remainingMs) : dialog.message}
        />
        <div className="flex justify-end gap-2">
          <Button
            type="button"
            variant="ghost"
            onClick={cancel}
            disabled={dialog.busy}
          >
            Cancel
          </Button>
          <Button
            type="submit"
            variant="primary"
            disabled={dialog.busy || locked || value.trim() === ''}
          >
            Verify
          </Button>
        </div>
      </form>
    </Dialog>
  );
};

export default StepUpDialog;

/**
 * The notice that shows a one-time secret, such as a freshly minted API key, a
 * signing secret or an invite link, until it is dismissed.
 *
 * Only the message and the copy confirmation sit in the live region. The
 * secret itself is rendered beside it, never inside it, so a screen reader
 * announcing the region, or an agent reading status regions to confirm the
 * mint worked, gets the message and not the secret. The secret stays in a
 * plain, selectable code block for anyone copying it by hand.
 */

import type React from 'react';
import { useState } from 'react';
import { copyToClipboard } from '../../hooks/useCopy';
import Button, { type ButtonVariant } from './button';

/** One value the notice shows, with the button that copies it. */
export interface OneTimeSecretValue {
  /** The value itself, shown in a code block outside the live region. */
  value: string;
  /** The copy button's text, such as "Copy key", until the value is copied. */
  copyLabel: string;
  /** A caption shown above the value, when the notice shows more than one. */
  caption?: string;
  /** The copy button's look; primary unless given. */
  variant?: ButtonVariant;
}

/** Props for OneTimeSecretNotice. */
export interface OneTimeSecretNoticeProps {
  /** What was created and that it is shown once. It must not hold a secret. */
  message: React.ReactNode;
  /** The values to show and copy, in order. */
  values: readonly OneTimeSecretValue[];
  /** Hides the notice, after which the secret cannot be shown again. */
  onDismiss: () => void;
}

/**
 * Shows a one-time secret with copy and dismiss buttons, announcing the
 * message and each copy through a live region that never holds the secret.
 *
 * @param props - The message, the values to show and the dismiss handler.
 * @returns The notice.
 */
export const OneTimeSecretNotice: React.FC<OneTimeSecretNoticeProps> = ({
  message,
  values,
  onDismiss,
}) => {
  const [copiedValue, setCopiedValue] = useState<string | null>(null);
  const copied =
    copiedValue !== null && values.some((item) => item.value === copiedValue);

  const copy = (value: string): void => {
    void copyToClipboard(value).then((took) => {
      if (took) setCopiedValue(value);
    });
  };

  return (
    <div className="space-y-3 rounded-md border border-success/30 bg-success-soft p-3">
      <div role="status" className="space-y-1">
        <p className="text-sm text-text">{message}</p>
        {copied && <p className="sr-only">Copied</p>}
      </div>
      {values.map((item) => (
        <div key={item.copyLabel} className="space-y-1">
          {item.caption !== undefined && (
            <p className="text-xs font-medium text-text-muted">
              {item.caption}
            </p>
          )}
          <code className="block overflow-x-auto rounded-sm border border-line bg-bg px-2 py-1 font-mono text-xs text-text select-all">
            {item.value}
          </code>
        </div>
      ))}
      <div className="flex flex-wrap gap-1.5">
        {values.map((item) => (
          <Button
            key={item.copyLabel}
            variant={item.variant ?? 'primary'}
            size="sm"
            onClick={() => {
              copy(item.value);
            }}
          >
            {copiedValue === item.value ? 'Copied' : item.copyLabel}
          </Button>
        ))}
        <Button variant="ghost" size="sm" onClick={onDismiss}>
          Dismiss
        </Button>
      </div>
    </div>
  );
};

export default OneTimeSecretNotice;

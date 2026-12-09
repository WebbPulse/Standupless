/**
 * The one-time secret notice. The behaviour worth pinning is that the live
 * region announces the message and the copy, and never the secret.
 */

import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { liveRegionContent } from '../../test/liveRegions';
import OneTimeSecretNotice from './one-time-secret';

const writeText = vi.fn((_text: string) => Promise.resolve());

/** A user session whose clipboard is the spy, installed after userEvent's own. */
const setup = () => {
  const user = userEvent.setup();
  Object.defineProperty(globalThis.navigator, 'clipboard', {
    value: { writeText },
    configurable: true,
  });
  return user;
};

beforeEach(() => {
  writeText.mockClear();
});

describe('OneTimeSecretNotice', () => {
  it('announces the message without the secret and shows the secret beside it', () => {
    render(
      <OneTimeSecretNotice
        message="Key minted. Copy it now."
        values={[{ value: 'wpk_plaintext', copyLabel: 'Copy key' }]}
        onDismiss={() => undefined}
      />
    );

    expect(screen.getByRole('status')).toHaveTextContent(
      'Key minted. Copy it now.'
    );
    expect(liveRegionContent()).not.toContain('wpk_plaintext');
    expect(screen.getByText('wpk_plaintext')).toBeInTheDocument();
  });

  it('copies the secret and announces Copied without it', async () => {
    const user = setup();
    render(
      <OneTimeSecretNotice
        message="Key minted."
        values={[{ value: 'wpk_plaintext', copyLabel: 'Copy key' }]}
        onDismiss={() => undefined}
      />
    );

    await user.click(screen.getByRole('button', { name: 'Copy key' }));

    expect(writeText).toHaveBeenCalledWith('wpk_plaintext');
    await waitFor(() => {
      expect(screen.getByRole('status')).toHaveTextContent('Copied');
    });
    expect(screen.getByRole('button', { name: 'Copied' })).toBeInTheDocument();
    expect(liveRegionContent()).not.toContain('wpk_plaintext');
  });

  it('copies each value with its own button and dismisses', async () => {
    const user = setup();
    const onDismiss = vi.fn();
    render(
      <OneTimeSecretNotice
        message="Add the webhook."
        values={[
          { caption: 'URL', value: 'https://hook.test', copyLabel: 'Copy URL' },
          { caption: 'Secret', value: 'sec_1', copyLabel: 'Copy secret' },
        ]}
        onDismiss={onDismiss}
      />
    );

    await user.click(screen.getByRole('button', { name: 'Copy secret' }));
    expect(writeText).toHaveBeenCalledWith('sec_1');
    await waitFor(() => {
      expect(
        screen.getByRole('button', { name: 'Copied' })
      ).toBeInTheDocument();
    });
    expect(
      screen.getByRole('button', { name: 'Copy URL' })
    ).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Dismiss' }));
    expect(onDismiss).toHaveBeenCalledTimes(1);
  });
});

/**
 * The media tokens of an issue across window focus. Tokens read moments ago
 * are not read again when the window regains focus, so returning to the tab
 * sends no request, while tokens older than their refresh interval are read
 * again at once, before they can lapse.
 */

import type React from 'react';
import { act, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useMedia } from '../../lib/mediaContext';
import { IssueMediaProvider } from './IssueMediaProvider';

const getMediaTokens = vi.fn();

vi.mock('@webbpulse/auth/react', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  useQueryAuth: () => ({}),
}));

vi.mock('../../api/discussion', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  getMediaTokens: (...args: unknown[]): unknown => getMediaTokens(...args),
}));

/** Thirty minutes and a second, past the provider's refresh interval. */
const PAST_REFRESH_MS = 30 * 60 * 1000 + 1000;

/** Shows the token the provider holds for one attachment. */
const TokenProbe: React.FC = () => {
  const { tokens } = useMedia();
  return <span data-testid="token">{tokens['att-1'] ?? 'none'}</span>;
};

/** Renders the provider for one issue around the probe. */
const renderProvider = () =>
  render(
    <IssueMediaProvider workspaceId="ws-1" issueId="issue-1">
      <TokenProbe />
    </IssueMediaProvider>
  );

/** Fires the window focus event a returning reader causes. */
const focusWindow = (): void => {
  act(() => {
    globalThis.dispatchEvent(new Event('focus'));
  });
};

beforeEach(() => {
  getMediaTokens.mockReset();
  getMediaTokens.mockResolvedValue({
    expires_at: '2026-12-16T01:00:00Z',
    tokens: { 'att-1': 'token-1' },
  });
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe('media tokens on window focus', () => {
  it('are not read again while fresh', async () => {
    renderProvider();
    await waitFor(() => {
      expect(screen.getByTestId('token')).toHaveTextContent('token-1');
    });
    expect(getMediaTokens).toHaveBeenCalledTimes(1);

    focusWindow();
    focusWindow();

    await act(async () => {
      await Promise.resolve();
    });
    expect(getMediaTokens).toHaveBeenCalledTimes(1);
  });

  it('are read again once stale', async () => {
    renderProvider();
    await waitFor(() => {
      expect(screen.getByTestId('token')).toHaveTextContent('token-1');
    });
    expect(getMediaTokens).toHaveBeenCalledTimes(1);

    const later = Date.now() + PAST_REFRESH_MS;
    vi.spyOn(Date, 'now').mockReturnValue(later);
    getMediaTokens.mockResolvedValue({
      expires_at: '2026-12-16T02:00:00Z',
      tokens: { 'att-1': 'token-2' },
    });

    focusWindow();

    await waitFor(() => {
      expect(screen.getByTestId('token')).toHaveTextContent('token-2');
    });
    expect(getMediaTokens).toHaveBeenCalledTimes(2);
  });
});

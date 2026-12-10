/**
 * The screen for a signed in session whose profile failed to load reads the
 * profile again on request and offers sign out.
 */

import type { ReactNode } from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import ProfileUnavailable from './ProfileUnavailable';

const checkAuthStatus = vi.fn<() => Promise<void>>();
const logout = vi.fn<(to?: string) => Promise<void>>(() => Promise.resolve());

vi.mock('../../api/identityClient', () => ({
  identityOrigin: () => 'https://api.standupless.dev',
}));

vi.mock('../../hooks/useAuth', () => ({
  useAuth: () => ({
    isAuthenticated: true,
    isLoading: false,
    isBusy: false,
    user: null,
    login: vi.fn(),
    logout,
    checkAuthStatus,
  }),
}));

vi.mock('../layout/PublicShell', () => ({
  default: ({ children }: { children: ReactNode }) => <div>{children}</div>,
}));

/**
 * Mounts the screen inside a router.
 *
 * @returns The render result.
 */
const renderScreen = () =>
  render(
    <MemoryRouter>
      <ProfileUnavailable />
    </MemoryRouter>
  );

beforeEach(() => {
  checkAuthStatus.mockReset();
  logout.mockClear();
});

describe('ProfileUnavailable', () => {
  it('reads the profile again and holds the button while it loads', async () => {
    let settle: () => void = () => undefined;
    checkAuthStatus.mockReturnValue(
      new Promise<void>((resolve) => {
        settle = resolve;
      })
    );
    const user = userEvent.setup();
    renderScreen();

    expect(
      screen.getByRole('heading', { name: 'We could not load your account' })
    ).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Try again' }));

    expect(checkAuthStatus).toHaveBeenCalledTimes(1);
    expect(screen.getByRole('button', { name: 'Loading' })).toBeDisabled();
    settle();
    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Try again' })).toBeEnabled();
    });
  });

  it('signs out on request', async () => {
    const user = userEvent.setup();
    renderScreen();

    await user.click(screen.getByRole('button', { name: 'Sign out' }));

    expect(logout).toHaveBeenCalledTimes(1);
  });
});

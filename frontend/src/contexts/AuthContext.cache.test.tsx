/**
 * The cached reads end with the session. Several cached keys, such as a team's
 * statuses or the current user, carry no user, so a sign out here and a
 * session that ends some other way both empty the in-memory polled query cache
 * and delete the device copy before the next person can paint from them. The
 * provider runs against a real `@webbpulse/auth` client held in memory, so the
 * package's own identity-change clear is what empties the cache.
 */

import type React from 'react';
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import {
  getPolledQueryData,
  setPolledQueryData,
} from '@webbpulse/api-client/react';
import {
  createStubAuthClient,
  type StubAuthClient,
} from '@webbpulse/auth/testing';
import { useAuth } from '../hooks/useAuth';
import {
  DEVICE_SESSION_STORAGE_KEY,
  endDeviceSession,
  mayStoreFor,
  resetDeviceSession,
} from '../lib/deviceSession';
import { keepInviteToken, keptInviteToken } from '../lib/inviteToken';
import type { UserRead } from '../types/Api';
import { AuthProvider } from './AuthContext';

const clearQueryPersistence = vi.fn(() => Promise.resolve());
const stopQueryPersistence = vi.fn();

vi.mock('../lib/queryPersistence', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  clearQueryPersistence: () => clearQueryPersistence(),
  stopQueryPersistence: () => {
    stopQueryPersistence();
  },
}));

const reloadPage = vi.hoisted(() => vi.fn());
vi.mock('../lib/reloadPage', () => ({ reloadPage }));

/** The client the provider is handed, replaced per test. */
let client: StubAuthClient<UserRead>;

vi.mock('../api/identityClient', () => ({
  getIdentityClient: () => client,
}));

/** A cached key that names no user, as a team's statuses do. */
const STATUSES_KEY = ['statuses', 'team-1'];

/** The signed in user the stub session holds. */
const USER: UserRead = {
  id: 'u-1',
  email: 'me@example.com',
  display_name: 'Me',
  email_verified: true,
  timezone: 'UTC',
};

/** A sign out button, as the sidebar menu renders one. */
const SignOut: React.FC = () => {
  const { logout } = useAuth();
  return (
    <button type="button" onClick={() => void logout()}>
      Sign out
    </button>
  );
};

/** Renders the provider around a sign out button. */
const renderProvider = () =>
  render(
    <MemoryRouter>
      <AuthProvider>
        <SignOut />
      </AuthProvider>
    </MemoryRouter>
  );

beforeEach(() => {
  resetDeviceSession();
  clearQueryPersistence.mockClear();
  stopQueryPersistence.mockClear();
  client = createStubAuthClient<UserRead>({ user: USER });
  setPolledQueryData(STATUSES_KEY, [{ id: 'st-1' }]);
});

describe('the cached reads across sign out', () => {
  it('are emptied by a sign out', async () => {
    renderProvider();
    expect(getPolledQueryData(STATUSES_KEY)).toEqual([{ id: 'st-1' }]);

    fireEvent.click(screen.getByRole('button', { name: 'Sign out' }));

    await waitFor(() => {
      expect(getPolledQueryData(STATUSES_KEY)).toBeUndefined();
    });
    expect(clearQueryPersistence).toHaveBeenCalled();
  });

  it('are emptied when the session ends some other way', async () => {
    renderProvider();
    expect(getPolledQueryData(STATUSES_KEY)).toEqual([{ id: 'st-1' }]);

    act(() => {
      client.moveTo('signed-out');
    });

    expect(getPolledQueryData(STATUSES_KEY)).toBeUndefined();
    await waitFor(() => {
      expect(clearQueryPersistence).toHaveBeenCalledTimes(1);
    });
  });

  it('are deleted again on a browser whose session had ended', async () => {
    endDeviceSession();
    client = createStubAuthClient<UserRead>('signed-out');

    renderProvider();

    await waitFor(() => {
      expect(clearQueryPersistence).toHaveBeenCalledTimes(1);
    });
  });
});

describe('what an earlier session left behind', () => {
  it('is deleted when the server answers that nobody is signed in', async () => {
    client = createStubAuthClient<UserRead>('signed-out');

    renderProvider();

    await waitFor(() => {
      expect(clearQueryPersistence).toHaveBeenCalledTimes(1);
    });
    expect(mayStoreFor('u-1')).toBe(false);
  });

  it('is left to the new session when this tab finds out late', async () => {
    renderProvider();
    globalThis.localStorage.setItem(
      DEVICE_SESSION_STORAGE_KEY,
      JSON.stringify({ owner: 'u-2', id: 'later' })
    );

    act(() => {
      client.moveTo('signed-out');
    });

    await waitFor(() => {
      expect(stopQueryPersistence).toHaveBeenCalled();
    });
    expect(clearQueryPersistence).not.toHaveBeenCalled();
    expect(reloadPage).toHaveBeenCalled();
  });
});

describe('the kept join and invite tokens across sign out', () => {
  beforeEach(() => {
    keepInviteToken('join', 'tok-join');
    keepInviteToken('invite', 'tok-invite');
  });

  it('are dropped by a sign out', async () => {
    renderProvider();
    expect(keptInviteToken('join')).toBe('tok-join');

    fireEvent.click(screen.getByRole('button', { name: 'Sign out' }));

    await waitFor(() => {
      expect(keptInviteToken('join')).toBeNull();
    });
    expect(keptInviteToken('invite')).toBeNull();
  });

  it('are dropped when the session ends some other way', async () => {
    renderProvider();

    act(() => {
      client.moveTo('signed-out');
    });

    await waitFor(() => {
      expect(keptInviteToken('join')).toBeNull();
    });
    expect(keptInviteToken('invite')).toBeNull();
  });

  it('wait for a visitor who has yet to sign in', () => {
    client = createStubAuthClient<UserRead>('signed-out');

    renderProvider();

    expect(keptInviteToken('join')).toBe('tok-join');
    expect(keptInviteToken('invite')).toBe('tok-invite');
  });
});

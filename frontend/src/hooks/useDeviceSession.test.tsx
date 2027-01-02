/**
 * A tab reloads once another tab ends the browser's session, at once when it
 * hears of it and otherwise when it is shown again, and stays put while the
 * session is still its own.
 */

import { renderHook } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import {
  DEVICE_SESSION_STORAGE_KEY,
  endDeviceSession,
  resetDeviceSession,
} from '../lib/deviceSession';
import { useDeviceSession } from './useDeviceSession';

const reloadPage = vi.hoisted(() => vi.fn());
vi.mock('../lib/reloadPage', () => ({ reloadPage }));

/** Records a session another tab started, or ended when it names nobody. */
const fromAnotherTab = (owner: string | null): void => {
  globalThis.localStorage.setItem(
    DEVICE_SESSION_STORAGE_KEY,
    JSON.stringify({ owner, id: 'another' })
  );
};

beforeEach(() => {
  resetDeviceSession();
  globalThis.localStorage.clear();
  reloadPage.mockClear();
});

it('reloads once when it hears of a sign out', () => {
  renderHook(() => {
    useDeviceSession('u-1');
  });
  fromAnotherTab(null);

  globalThis.dispatchEvent(
    new StorageEvent('storage', { key: DEVICE_SESSION_STORAGE_KEY })
  );
  globalThis.dispatchEvent(new Event('focus'));

  expect(reloadPage).toHaveBeenCalledTimes(1);
});

it('reloads when shown again after missing another account signing in', () => {
  renderHook(() => {
    useDeviceSession('u-1');
  });
  fromAnotherTab('u-2');
  expect(reloadPage).not.toHaveBeenCalled();

  document.dispatchEvent(new Event('visibilitychange'));

  expect(reloadPage).toHaveBeenCalledTimes(1);
});

it('stays put while the session is its own or nobody is signed in', () => {
  const signedIn: { userId: string | undefined } = { userId: 'u-1' };
  const { rerender } = renderHook(
    ({ userId }: { userId: string | undefined }) => {
      useDeviceSession(userId);
    },
    { initialProps: signedIn }
  );
  globalThis.dispatchEvent(new Event('focus'));
  endDeviceSession();
  rerender({ userId: undefined });
  fromAnotherTab('u-2');
  globalThis.dispatchEvent(new Event('focus'));

  expect(reloadPage).not.toHaveBeenCalled();
});

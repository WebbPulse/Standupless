/**
 * The store hook: with the flag off it loads nothing and creates no database;
 * with it on it opens the store for the person and workspace and closes it on
 * unmount.
 */

import { renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { LOCAL_STORE_FLAG_KEY, isLocalStoreEnabled } from './flag';
import { useLocalStore } from './useLocalStore';

const close = vi.fn();
const startBrowserLocalStore =
  vi.fn<(userId: string, workspaceId: string) => Promise<unknown>>();

vi.mock('./browser', () => ({
  startBrowserLocalStore: (userId: string, workspaceId: string) =>
    startBrowserLocalStore(userId, workspaceId),
}));

beforeEach(() => {
  close.mockReset();
  startBrowserLocalStore.mockReset();
  startBrowserLocalStore.mockResolvedValue({ close });
});

afterEach(() => {
  localStorage.removeItem(LOCAL_STORE_FLAG_KEY);
});

describe('isLocalStoreEnabled', () => {
  it('is off unless the flag key reads on', () => {
    expect(isLocalStoreEnabled()).toBe(false);
    localStorage.setItem(LOCAL_STORE_FLAG_KEY, 'true');
    expect(isLocalStoreEnabled()).toBe(false);
    localStorage.setItem(LOCAL_STORE_FLAG_KEY, 'on');
    expect(isLocalStoreEnabled()).toBe(true);
  });
});

describe('useLocalStore', () => {
  it('opens nothing while the flag is off', async () => {
    const { result } = renderHook(() => useLocalStore('u1', 'w1'));
    await Promise.resolve();

    expect(startBrowserLocalStore).not.toHaveBeenCalled();
    expect(result.current).toBeNull();
  });

  it('waits for a person and a workspace', async () => {
    renderHook(() => useLocalStore(undefined, 'w1', true));
    renderHook(() => useLocalStore('u1', '', true));
    await Promise.resolve();

    expect(startBrowserLocalStore).not.toHaveBeenCalled();
  });

  it('opens the store with the flag on and closes it on unmount', async () => {
    localStorage.setItem(LOCAL_STORE_FLAG_KEY, 'on');
    const { result, unmount } = renderHook(() => useLocalStore('u1', 'w1'));

    await waitFor(() => {
      expect(result.current).not.toBeNull();
    });
    expect(startBrowserLocalStore).toHaveBeenCalledWith('u1', 'w1');

    unmount();
    expect(close).toHaveBeenCalledTimes(1);
  });
});

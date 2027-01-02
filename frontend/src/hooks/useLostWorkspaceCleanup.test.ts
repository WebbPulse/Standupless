/**
 * A live workspace list deletes what this browser saved for workspaces not on
 * it, and a list painted from the device or never read deletes nothing.
 */

import { IDBFactory } from 'fake-indexeddb';
import { renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { LOCAL_STORE_FLAG_KEY } from '../lib/localStore/flag';
import type { WorkspaceRead } from '../types/Api';
import { useLostWorkspaceCleanup } from './useLostWorkspaceCleanup';

const { discardLostNamespaces, discardLostWorkspaces, discardOtherUsers } =
  vi.hoisted(() => ({
    discardLostNamespaces: vi.fn(() => Promise.resolve()),
    discardOtherUsers: vi.fn(() => Promise.resolve([])),
    discardLostWorkspaces: vi.fn(() => Promise.resolve([])),
  }));

vi.mock('../lib/queryPersistence', () => ({ discardLostNamespaces }));
vi.mock('../lib/localStore/wipe', () => ({
  browserIndexedDb: () => globalThis.indexedDB,
  discardLostWorkspaces,
  discardOtherUsers,
}));

/** A workspace list naming the given ids. */
const listed = (...ids: string[]): WorkspaceRead[] =>
  ids.map((id) => ({
    id,
    name: id,
    slug: id,
    plan: 'free',
    created_at: '2026-10-01T00:00:00Z',
    role: 'member',
    retired_slugs: [],
  }));

/** Renders the hook with a list and the time it was read. */
const renderCleanup = (
  workspaces: WorkspaceRead[] | null,
  readAt: number | null,
  userId: string | undefined = 'u-1'
) =>
  renderHook(
    (props: { workspaces: WorkspaceRead[] | null; readAt: number | null }) => {
      useLostWorkspaceCleanup(userId, props.workspaces, props.readAt);
    },
    { initialProps: { workspaces, readAt } }
  );

describe('useLostWorkspaceCleanup', () => {
  beforeEach(() => {
    vi.stubGlobal('indexedDB', new IDBFactory());
    globalThis.localStorage.setItem(LOCAL_STORE_FLAG_KEY, 'on');
  });

  afterEach(() => {
    globalThis.localStorage.clear();
    vi.unstubAllGlobals();
    vi.clearAllMocks();
  });

  it('cleans both stores after a live list', async () => {
    renderCleanup(listed('ws-1'), Date.now() + 1);
    await waitFor(() => {
      expect(discardLostWorkspaces).toHaveBeenCalledWith('u-1', ['ws-1']);
    });
    expect(discardLostNamespaces).toHaveBeenCalledWith('u-1', ['ws-1']);
  });

  it('deletes nothing for a list painted from the device, then cleans when the same list is read live', () => {
    const workspaces = listed('ws-1');
    const { rerender } = renderCleanup(workspaces, 1);
    expect(discardLostNamespaces).not.toHaveBeenCalled();
    rerender({ workspaces, readAt: Date.now() + 1 });
    expect(discardLostNamespaces).toHaveBeenCalledOnce();
  });

  it('deletes nothing before a list is read', () => {
    renderCleanup(null, null);
    expect(discardLostNamespaces).not.toHaveBeenCalled();
  });

  it('runs again only when the set of workspaces changes', () => {
    const now = Date.now() + 1;
    const { rerender } = renderCleanup(listed('ws-1', 'ws-2'), now);
    rerender({ workspaces: listed('ws-2', 'ws-1'), readAt: now + 1 });
    expect(discardLostNamespaces).toHaveBeenCalledOnce();
    rerender({ workspaces: listed('ws-2'), readAt: now + 2 });
    expect(discardLostNamespaces).toHaveBeenLastCalledWith('u-1', ['ws-2']);
  });

  it('deletes every local store database while the flag is off', async () => {
    globalThis.localStorage.clear();
    renderCleanup(listed('ws-1'), Date.now() + 1);
    await waitFor(() => {
      expect(discardLostWorkspaces).toHaveBeenCalledWith('u-1', []);
    });
  });

  it('deletes the databases when the flag goes off with the same workspaces', async () => {
    const workspaces = listed('ws-1');
    const now = Date.now() + 1;
    const { rerender } = renderCleanup(workspaces, now);
    globalThis.localStorage.removeItem(LOCAL_STORE_FLAG_KEY);
    rerender({ workspaces, readAt: now + 1 });
    await waitFor(() => {
      expect(discardLostWorkspaces).toHaveBeenLastCalledWith('u-1', []);
    });
  });

  it('deletes an earlier person’s databases even while the flag is off', async () => {
    globalThis.localStorage.clear();
    renderCleanup(listed('ws-1'), Date.now() + 1);
    await waitFor(() => {
      expect(discardOtherUsers).toHaveBeenCalledWith(
        globalThis.indexedDB,
        'u-1'
      );
    });
  });

  it('deletes an earlier person’s databases while a frozen tab holds up this person’s', async () => {
    discardLostWorkspaces.mockReturnValueOnce(new Promise(() => undefined));
    renderCleanup(listed('ws-1'), Date.now() + 1);
    await waitFor(() => {
      expect(discardOtherUsers).toHaveBeenCalledWith(
        globalThis.indexedDB,
        'u-1'
      );
    });
  });
});

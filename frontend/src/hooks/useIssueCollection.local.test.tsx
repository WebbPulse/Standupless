/**
 * A list over teams the local store holds is answered from the store with no
 * network read, regroups as the store changes, and marks closed groups the
 * store has not read yet as incomplete until they load.
 */

import { act, renderHook, waitFor } from '@testing-library/react';
import { IDBFactory } from 'fake-indexeddb';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { IssueListFilters } from '../api/issues';
import { StatusReadSchema } from '../api/schemas.generated';
import type { SyncReference } from '../api/sync';
import {
  ChannelHub,
  FakeLocks,
  FakeSource,
  syncIssue,
  syncReference,
} from '../test/localStore';
import {
  clearCurrentLocalStore,
  setCurrentLocalStore,
} from '../lib/localStore/current';
import { LocalStore } from '../lib/localStore/store';
import { useIssueCollection } from './useIssueCollection';

const listIssues = vi.fn<() => Promise<never>>();

vi.mock('../api/issues', async () => {
  const actual =
    await vi.importActual<typeof import('../api/issues')>('../api/issues');
  return { ...actual, listIssues: () => listIssues() };
});

vi.mock('@webbpulse/auth/react', async () => {
  const actual = await vi.importActual<typeof import('@webbpulse/auth/react')>(
    '@webbpulse/auth/react'
  );
  return {
    ...actual,
    useQueryAuth: () => ({ waitForToken: () => Promise.resolve(null) }),
  };
});

/** A source whose reference carries each team's workflow statuses. */
class StatusSource extends FakeSource {
  /**
   * Serves the reference body with an open and a closed status per team.
   *
   * @returns The body.
   */
  override reference(): Promise<SyncReference> {
    this.referenceCalls += 1;
    const reference = syncReference(Object.keys(this.teams));
    for (const teamId of Object.keys(this.teams)) {
      reference.team_statuses[teamId] = [
        StatusReadSchema.parse({
          id: `${teamId}-todo`,
          name: 'Todo',
          category: 'unstarted',
          position: 0,
        }),
        StatusReadSchema.parse({
          id: `${teamId}-done`,
          name: 'Done',
          category: 'completed',
          position: 1,
        }),
      ];
    }
    return Promise.resolve(reference);
  }
}

const PLAN = { active: ['eng-todo'], deferred: ['eng-done'] };
const QUERY: IssueListFilters = { team_id: 'eng', sort: 'updated_desc' };

let store: LocalStore;
let source: StatusSource;

beforeEach(async () => {
  listIssues.mockReset();
  listIssues.mockReturnValue(new Promise<never>(() => undefined));
  source = new StatusSource({
    eng: {
      active: [syncIssue('e1', 'eng'), syncIssue('e2', 'eng')],
      closed: [
        syncIssue('e9', 'eng', {
          status_id: 'eng-done',
          completed_at: '2026-12-01T00:00:00Z',
        }),
      ],
    },
  });
  store = new LocalStore({
    userId: 'user-1',
    workspaceId: 'ws-1',
    factory: new IDBFactory(),
    locks: new FakeLocks(),
    openChannel: new ChannelHub().open,
    source,
    now: () => 1000,
  });
  await store.start();
  await store.whenIdle();
  setCurrentLocalStore(store, 'ws-1');
});

afterEach(() => {
  clearCurrentLocalStore(store);
  store.close();
});

describe('useIssueCollection over the local store', () => {
  it('answers an ungrouped list from the store once its closed work lands', async () => {
    const hook = renderHook(() =>
      useIssueCollection('ws-1', 'eng', { ...QUERY, include_triage: true })
    );

    await waitFor(() => {
      expect(
        hook.result.current.issues.map((issue) => issue.id).sort()
      ).toEqual(['e1', 'e2', 'e9']);
    });
    expect(hook.result.current.isLoading).toBe(false);
  });

  it('answers open work alone from the store without a network read', () => {
    const hook = renderHook(() =>
      useIssueCollection('ws-1', 'eng', {
        ...QUERY,
        status_category: 'unstarted',
      })
    );

    expect(hook.result.current.isLoading).toBe(false);
    expect(hook.result.current.issues.map((issue) => issue.id).sort()).toEqual([
      'e1',
      'e2',
    ]);
    expect(listIssues).not.toHaveBeenCalled();
  });

  it('marks a closed group incomplete until the store reads it', async () => {
    const hook = renderHook(() =>
      useIssueCollection('ws-1', 'eng', QUERY, true, { statusGroups: PLAN })
    );

    const done = hook.result.current.groups?.get('eng-done');
    expect(done?.hasMore).toBe(true);
    expect(done?.total).toBeNull();
    expect(hook.result.current.groups?.get('eng-todo')).toMatchObject({
      hasMore: false,
      total: 2,
    });

    act(() => {
      done?.fetchNext();
    });

    await waitFor(() => {
      expect(hook.result.current.groups?.get('eng-done')).toMatchObject({
        hasMore: false,
        total: 1,
      });
    });
    expect(hook.result.current.issues.map((issue) => issue.id)).toContain('e9');
    expect(listIssues).not.toHaveBeenCalled();
  });

  it('reads from the server for a query the store cannot decide', async () => {
    renderHook(() =>
      useIssueCollection('ws-1', 'eng', { team_id: 'eng', content: 'x' })
    );

    await waitFor(() => {
      expect(listIssues).toHaveBeenCalled();
    });
  });

  it('reads from the server when no store is open', async () => {
    clearCurrentLocalStore(store);

    renderHook(() => useIssueCollection('ws-1', 'eng', QUERY));

    await waitFor(() => {
      expect(listIssues).toHaveBeenCalled();
    });
  });
});

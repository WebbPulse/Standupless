/**
 * A group the store has only part of is never shown as complete: while a
 * team's open work or its closed work is part read, the hook leaves the list
 * to the server or names the closed statuses as pending, page after page,
 * until the last page lands.
 */

import { act, renderHook, waitFor } from '@testing-library/react';
import { IDBFactory } from 'fake-indexeddb';
import { afterEach, describe, expect, it } from 'vitest';
import type { IssueListFilters } from '../../api/issues';
import { StatusReadSchema } from '../../api/schemas.generated';
import type { SyncIssuePage, SyncPhase, SyncReference } from '../../api/sync';
import {
  ChannelHub,
  FakeLocks,
  FakeSource,
  syncIssue,
  syncReference,
} from '../../test/localStore';
import { clearCurrentLocalStore, setCurrentLocalStore } from './current';
import { LocalStore } from './store';
import { useLocalIssues } from './useLocalIssues';

const QUERY: IssueListFilters = { team_id: 'eng', sort: 'updated_desc' };

/** A source that holds every page of one phase until the test lets it through. */
class GatedSource extends FakeSource {
  private readonly held: (() => void)[] = [];

  /**
   * Builds the source with three open and three closed issues, two to a page.
   *
   * @param gated - The phase whose pages wait.
   */
  constructor(private readonly gated: SyncPhase) {
    super({
      eng: {
        active: ['e1', 'e2', 'e3'].map((id) => syncIssue(id, 'eng')),
        closed: ['e7', 'e8', 'e9'].map((id) =>
          syncIssue(id, 'eng', {
            status_id: 'eng-done',
            completed_at: '2026-12-01T00:00:00Z',
          })
        ),
      },
    });
  }

  /** How many pages wait. */
  get waiting(): number {
    return this.held.length;
  }

  /** Lets the oldest waiting page through. */
  release(): void {
    this.held.shift()?.();
  }

  /**
   * Serves the reference body with one open and one closed status.
   *
   * @returns The body.
   */
  override async reference(): Promise<SyncReference> {
    await super.reference();
    const reference = syncReference(['eng']);
    reference.team_statuses['eng'] = [
      StatusReadSchema.parse({
        id: 'eng-todo',
        name: 'Todo',
        category: 'unstarted',
        position: 0,
      }),
      StatusReadSchema.parse({
        id: 'eng-done',
        name: 'Done',
        category: 'completed',
        position: 1,
      }),
    ];
    return reference;
  }

  /**
   * Serves one page, once released when its phase is gated.
   *
   * @param teamId - The team.
   * @param phase - Open or closed work.
   * @param cursor - The page's cursor.
   * @returns The page.
   */
  override async issuePage(
    teamId: string,
    phase: SyncPhase,
    cursor: string | null
  ): Promise<SyncIssuePage> {
    if (phase === this.gated) {
      await new Promise<void>((resolve) => {
        this.held.push(resolve);
      });
    }
    return super.issuePage(teamId, phase, cursor);
  }
}

let store: LocalStore;

/**
 * Starts a store over a source and makes it the current one.
 *
 * @param source - The source.
 * @returns Settles once the store has started.
 */
const open = (source: GatedSource): Promise<void> => {
  store = new LocalStore({
    userId: 'user-1',
    workspaceId: 'ws-1',
    factory: new IDBFactory(),
    locks: new FakeLocks(),
    openChannel: new ChannelHub().open,
    source,
    now: () => 1000,
  });
  const started = store.start();
  setCurrentLocalStore(store, 'ws-1');
  return started;
};

/**
 * Waits until the source holds a page.
 *
 * @param source - The source.
 */
const pageWaits = (source: GatedSource): Promise<void> =>
  waitFor(() => {
    expect(source.waiting).toBe(1);
  });

afterEach(() => {
  clearCurrentLocalStore(store);
  store.close();
});

describe('useLocalIssues over a part-read store', () => {
  it('answers nothing while a team still bootstraps', async () => {
    const source = new GatedSource('active');
    void open(source);
    const grouped = renderHook(() => useLocalIssues('ws-1', QUERY, true, true));
    const flat = renderHook(() => useLocalIssues('ws-1', QUERY, true, false));

    await pageWaits(source);
    expect(grouped.result.current).toBeNull();
    expect(flat.result.current).toBeNull();

    act(() => {
      source.release();
    });
    await pageWaits(source);
    expect(source.pageCalls).toEqual(['eng:active:']);
    expect(grouped.result.current).toBeNull();
    expect(flat.result.current).toBeNull();

    flat.unmount();
    act(() => {
      source.release();
    });
    await waitFor(() => {
      expect(
        grouped.result.current?.issues.map((issue) => issue.id).sort()
      ).toEqual(['e1', 'e2', 'e3']);
    });
  });

  it('keeps a closed status pending until the last closed page lands', async () => {
    const source = new GatedSource('closed');
    await open(source);
    await store.whenIdle();
    const hook = renderHook(() => useLocalIssues('ws-1', QUERY, true, true));
    const pending = (): string[] => [
      ...(hook.result.current?.closedPendingStatuses ?? []),
    ];
    expect(pending()).toEqual(['eng-done']);

    act(() => {
      hook.result.current?.loadClosed('eng-done');
    });
    await pageWaits(source);
    act(() => {
      source.release();
    });
    await pageWaits(source);
    expect(source.pageCalls).toContain('eng:closed:');
    expect(pending()).toEqual(['eng-done']);
    expect(hook.result.current?.loadingStatuses.has('eng-done')).toBe(true);

    act(() => {
      source.release();
    });
    await waitFor(() => {
      expect(pending()).toEqual([]);
    });
    expect(hook.result.current?.issues).toHaveLength(6);
  });

  it('leaves a list not read by status to the server until the last closed page lands', async () => {
    const source = new GatedSource('closed');
    await open(source);
    await store.whenIdle();
    const hook = renderHook(() => useLocalIssues('ws-1', QUERY, true, false));

    await pageWaits(source);
    expect(hook.result.current).toBeNull();
    act(() => {
      source.release();
    });
    await pageWaits(source);
    expect(hook.result.current).toBeNull();

    act(() => {
      source.release();
    });
    await waitFor(() => {
      expect(hook.result.current?.issues).toHaveLength(6);
    });
  });
});

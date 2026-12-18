/**
 * A status group's foot asks for the group's next page once it nears the
 * viewport, holds a placeholder while the page is read, offers a retry when
 * the read fails, and draws nothing once the group has ended.
 */

import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { StatusGroupLoad } from '../../../lib/statusGroupLoading';
import GroupLoadFoot from './GroupLoadFoot';

/** What the foot's observer callback reads of each entry. */
type Watcher = (
  entries: readonly Pick<IntersectionObserverEntry, 'isIntersecting'>[]
) => void;

/** The observer callbacks the foot registered, so a test can scroll it in. */
const watchers: Watcher[] = [];

/** Stands in for the browser's observer, recording each callback. */
class FakeObserver {
  /**
   * Records the callback.
   *
   * @param callback - Told when the foot crosses the reach.
   */
  constructor(callback: Watcher) {
    watchers.push(callback);
  }

  /** Starts watching; a no-op here. */
  observe(): void {}

  /** Stops watching; a no-op here. */
  disconnect(): void {}
}

/** Scrolls every watched foot into reach. */
const scrollIn = (): void => {
  for (const watch of watchers) {
    watch([{ isIntersecting: true }]);
  }
};

/**
 * A group's paging over an unread default.
 *
 * @param overrides - The fields to set.
 * @returns The group's paging.
 */
const load = (overrides: Partial<StatusGroupLoad>): StatusGroupLoad => ({
  requested: false,
  total: null,
  totalIsLowerBound: false,
  loadedCount: 0,
  hasMore: true,
  isFetching: false,
  error: null,
  fetchNext: () => undefined,
  ...overrides,
});

beforeEach(() => {
  watchers.length = 0;
  vi.stubGlobal('IntersectionObserver', FakeObserver);
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('GroupLoadFoot', () => {
  it('asks for the next page only once the foot is in reach', () => {
    const fetchNext = vi.fn();
    render(<GroupLoadFoot load={load({ fetchNext })} label="Done" />);

    expect(fetchNext).not.toHaveBeenCalled();
    scrollIn();
    expect(fetchNext).toHaveBeenCalledTimes(1);
  });

  it('holds a placeholder and asks for nothing while a page is read', () => {
    const fetchNext = vi.fn();
    const { container } = render(
      <GroupLoadFoot
        load={load({ fetchNext, isFetching: true })}
        label="Done"
      />
    );

    expect(container.querySelector('[aria-busy="true"]')).not.toBeNull();
    expect(watchers).toHaveLength(0);
  });

  it('offers a retry when the read fails', () => {
    const fetchNext = vi.fn();
    render(
      <GroupLoadFoot
        load={load({ fetchNext, error: new Error('boom') })}
        label="Done"
      />
    );

    expect(screen.getByRole('alert')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(fetchNext).toHaveBeenCalledTimes(1);
  });

  it('reads at once where the browser has no observer', () => {
    vi.stubGlobal('IntersectionObserver', undefined);
    const fetchNext = vi.fn();
    render(<GroupLoadFoot load={load({ fetchNext })} label="Done" />);

    expect(fetchNext).toHaveBeenCalledTimes(1);
  });

  it('draws nothing once the group has ended', () => {
    const { container } = render(
      <GroupLoadFoot load={load({ hasMore: false })} label="Done" />
    );

    expect(container.firstChild).toBeNull();
  });
});

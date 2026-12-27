/**
 * A status group's foot asks for the group's next page once it nears the
 * viewport, holds a placeholder while the page is read, offers a retry when
 * the read fails, and draws nothing once the group has ended.
 */

import { act, fireEvent, render, screen } from '@testing-library/react';
import { waitForListEndTrigger } from '@webbpulse/api-client/testing';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { StatusGroupLoad } from '../../../lib/statusGroupLoading';
import {
  installFakeIntersectionObserver,
  reachListEnd,
  scrollListEndIntoReach,
} from '../../../test/intersection';
import GroupLoadFoot from './GroupLoadFoot';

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
  installFakeIntersectionObserver();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('GroupLoadFoot', () => {
  it('asks for the next page only once the foot is in reach', async () => {
    const fetchNext = vi.fn();
    render(<GroupLoadFoot load={load({ fetchNext })} label="Done" />);

    await waitForListEndTrigger();
    expect(fetchNext).not.toHaveBeenCalled();
    await reachListEnd();
    expect(fetchNext).toHaveBeenCalledTimes(1);
  });

  it('holds a placeholder and asks for nothing while a page is read', async () => {
    const fetchNext = vi.fn();
    const { container } = render(
      <GroupLoadFoot
        load={load({ fetchNext, isFetching: true })}
        label="Done"
      />
    );

    expect(container.querySelector('[aria-busy="true"]')).not.toBeNull();
    await waitForListEndTrigger();
    act(() => {
      scrollListEndIntoReach();
    });
    expect(fetchNext).not.toHaveBeenCalled();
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

  it('reads at once where the browser has no observer', async () => {
    vi.stubGlobal('IntersectionObserver', undefined);
    const fetchNext = vi.fn();
    render(<GroupLoadFoot load={load({ fetchNext })} label="Done" />);

    await waitForListEndTrigger();
    expect(fetchNext).toHaveBeenCalledTimes(1);
  });

  it('draws nothing once the group has ended', () => {
    const { container } = render(
      <GroupLoadFoot load={load({ hasMore: false })} label="Done" />
    );

    expect(container.firstChild).toBeNull();
  });
});

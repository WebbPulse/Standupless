/**
 * A status group's foot asks for the group's next page once it nears the
 * viewport, holds a placeholder while the page is read, offers a retry when
 * the read fails, and draws nothing once the group has ended.
 */

import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from '@testing-library/react';
import { waitForListEndTrigger } from '@webbpulse/api-client/testing';
import type React from 'react';
import { useState } from 'react';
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

/** How many issues {@link QuickGroup} holds, and how many a page brings. */
const QUICK_ISSUES = 200;
const QUICK_PAGE = 50;

/** How a {@link QuickGroup} read ends. */
type QuickOutcome = 'rows' | 'empty' | 'error';

/** Props for {@link QuickGroup}. */
interface QuickGroupProps {
  /** Called once for each read. */
  onRead?: () => void;
  /** How every read ends. */
  outcome?: QuickOutcome;
}

/**
 * A group whose reads end before the wait for them is ever drawn: the start
 * and the end of each read reach the screen together.
 */
const QuickGroup: React.FC<QuickGroupProps> = ({
  onRead,
  outcome = 'rows',
}) => {
  const [loadedCount, setLoadedCount] = useState(QUICK_PAGE);
  const [isFetching, setIsFetching] = useState(false);
  const [error, setError] = useState<Error | null>(null);
  return (
    <>
      <output>{loadedCount}</output>
      <GroupLoadFoot
        label="Done"
        load={load({
          requested: true,
          loadedCount,
          hasMore: loadedCount < QUICK_ISSUES,
          isFetching,
          error,
          fetchNext: () => {
            onRead?.();
            setIsFetching(true);
            if (outcome === 'rows')
              setLoadedCount((count) => count + QUICK_PAGE);
            if (outcome === 'error') setError(new Error('Offline'));
            setIsFetching(false);
          },
        })}
      />
    </>
  );
};

/** Lets every read and redraw that is still to come happen. */
const settle = async (): Promise<void> => {
  await act(async () => {
    await new Promise((done) => setTimeout(done, 50));
  });
};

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

  it('reads on to the last page when each page lands before its wait is drawn', async () => {
    render(<QuickGroup />);

    await reachListEnd();
    await waitFor(() => {
      expect(screen.getByRole('status')).toHaveTextContent('200');
    });
  });

  it('asks for each page once and stops at the last one', async () => {
    const onRead = vi.fn();
    render(<QuickGroup onRead={onRead} />);

    await reachListEnd();
    await settle();
    expect(screen.getByRole('status')).toHaveTextContent('200');
    expect(onRead).toHaveBeenCalledTimes(QUICK_ISSUES / QUICK_PAGE - 1);
  });

  it.each<QuickOutcome>(['empty', 'error'])(
    'does not ask again by itself after a quick read ends with: %s',
    async (outcome) => {
      const onRead = vi.fn();
      render(<QuickGroup onRead={onRead} outcome={outcome} />);

      await reachListEnd();
      await settle();
      expect(onRead).toHaveBeenCalledTimes(1);
    }
  );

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

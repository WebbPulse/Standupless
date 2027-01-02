/**
 * The list end reads the next page only once it nears the viewport, holds a
 * placeholder while a page is read, offers a retry instead of reading again
 * after a failure, and counts the loaded rows as "N+" while more remain.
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
import {
  installFakeIntersectionObserver,
  reachListEnd,
  scrollListEndIntoReach,
} from '../../test/intersection';
import ListEndFoot, { type ListEndFootProps } from './list-end-foot';

/**
 * Props over a default with more to read.
 *
 * @param overrides - The props to set.
 * @returns The foot's props.
 */
const props = (overrides: Partial<ListEndFootProps>): ListEndFootProps => ({
  hasMore: true,
  isFetching: false,
  error: null,
  onLoadMore: () => undefined,
  loadedCount: 50,
  noun: 'notifications',
  ...overrides,
});

/** How many pages {@link QuickList} holds. */
const QUICK_PAGES = 4;

/** How a {@link QuickList} read ends. */
type QuickOutcome = 'rows' | 'empty' | 'error';

/** Props for {@link QuickList}. */
interface QuickListProps {
  /** Called once for each read. */
  onRead?: () => void;
  /** How every read ends. */
  outcome?: QuickOutcome;
}

/**
 * A list whose reads end before the wait for them is ever drawn, which is what
 * a busy browser can do to a fast read: the start and the end of the read
 * reach the screen together.
 */
const QuickList: React.FC<QuickListProps> = ({ onRead, outcome = 'rows' }) => {
  const [pages, setPages] = useState(1);
  const [isFetching, setIsFetching] = useState(false);
  const [error, setError] = useState<Error | null>(null);
  return (
    <ListEndFoot
      {...props({
        hasMore: pages < QUICK_PAGES,
        isFetching,
        error,
        loadedCount: pages * 50,
        onLoadMore: () => {
          onRead?.();
          setIsFetching(true);
          if (outcome === 'rows') setPages((loaded) => loaded + 1);
          if (outcome === 'error') setError(new Error('Offline'));
          setIsFetching(false);
        },
      })}
    />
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

describe('ListEndFoot', () => {
  it('reads the next page only once the end is in reach', async () => {
    const onLoadMore = vi.fn();
    render(<ListEndFoot {...props({ onLoadMore })} />);

    await waitForListEndTrigger();
    expect(onLoadMore).not.toHaveBeenCalled();
    await reachListEnd();
    expect(onLoadMore).toHaveBeenCalledTimes(1);
  });

  it('reads on to the last page when each page lands before its wait is drawn', async () => {
    render(<QuickList />);

    await reachListEnd();
    await waitFor(() => {
      expect(screen.getByText('200 notifications')).toBeInTheDocument();
    });
  });

  it('asks for each page once and stops at the last one', async () => {
    const onRead = vi.fn();
    render(<QuickList onRead={onRead} />);

    await reachListEnd();
    await screen.findByText('200 notifications');
    await settle();
    expect(onRead).toHaveBeenCalledTimes(QUICK_PAGES - 1);
  });

  it.each<QuickOutcome>(['empty', 'error'])(
    'does not ask again by itself after a quick read ends with: %s',
    async (outcome) => {
      const onRead = vi.fn();
      render(<QuickList onRead={onRead} outcome={outcome} />);

      await reachListEnd();
      await settle();
      expect(onRead).toHaveBeenCalledTimes(1);
    }
  );

  it('asks once when the rows are drawn before the wait ends', async () => {
    const onLoadMore = vi.fn();
    const { rerender } = render(<ListEndFoot {...props({ onLoadMore })} />);
    await reachListEnd();

    rerender(<ListEndFoot {...props({ onLoadMore, isFetching: true })} />);
    rerender(
      <ListEndFoot
        {...props({ onLoadMore, isFetching: true, loadedCount: 100 })}
      />
    );
    expect(onLoadMore).toHaveBeenCalledTimes(1);
    rerender(<ListEndFoot {...props({ onLoadMore, loadedCount: 100 })} />);
    expect(onLoadMore).toHaveBeenCalledTimes(2);
  });

  it('reads at once where the browser has no observer', async () => {
    vi.stubGlobal('IntersectionObserver', undefined);
    const onLoadMore = vi.fn();
    render(<ListEndFoot {...props({ onLoadMore })} />);

    await waitForListEndTrigger();
    expect(onLoadMore).toHaveBeenCalledTimes(1);
  });

  it('holds a placeholder and reads nothing while a page is in flight', async () => {
    const onLoadMore = vi.fn();
    const { container } = render(
      <ListEndFoot {...props({ onLoadMore, isFetching: true })} />
    );

    await waitForListEndTrigger();
    act(() => {
      scrollListEndIntoReach();
    });
    expect(onLoadMore).not.toHaveBeenCalled();
    expect(container.querySelector('[aria-busy="true"]')).not.toBeNull();
  });

  it('offers a retry after a failure instead of reading again', async () => {
    const onLoadMore = vi.fn();
    render(
      <ListEndFoot {...props({ onLoadMore, error: new Error('Offline') })} />
    );

    await waitForListEndTrigger();
    act(() => {
      scrollListEndIntoReach();
    });
    expect(onLoadMore).not.toHaveBeenCalled();
    expect(screen.getByRole('alert')).toHaveTextContent(
      'Could not load more notifications.'
    );
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(onLoadMore).toHaveBeenCalledTimes(1);
  });

  it('counts the loaded rows as a floor while more remain', () => {
    render(<ListEndFoot {...props({})} />);

    expect(screen.getByText('50+ notifications')).toBeInTheDocument();
  });

  it('counts exactly and reads nothing once the list has ended', async () => {
    const onLoadMore = vi.fn();
    render(
      <ListEndFoot {...props({ onLoadMore, hasMore: false, loadedCount: 7 })} />
    );

    await waitForListEndTrigger();
    act(() => {
      scrollListEndIntoReach();
    });
    expect(onLoadMore).not.toHaveBeenCalled();
    expect(screen.getByText('7 notifications')).toBeInTheDocument();
  });

  it('names a single row in the singular', () => {
    render(<ListEndFoot {...props({ hasMore: false, loadedCount: 1 })} />);

    expect(screen.getByText('1 notification')).toBeInTheDocument();
  });

  it('shows the server total when it counts the list', () => {
    render(
      <ListEndFoot
        {...props({ total: 1200, totalIsLowerBound: true, noun: 'projects' })}
      />
    );

    expect(screen.getByText(/1,200\+ projects/)).toBeInTheDocument();
  });
});

/**
 * The list end reads the next page only once it nears the viewport, holds a
 * placeholder while a page is read, offers a retry instead of reading again
 * after a failure, and counts the loaded rows as "N+" while more remain.
 */

import { act, fireEvent, render, screen } from '@testing-library/react';
import { waitForListEndTrigger } from '@webbpulse/api-client/testing';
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

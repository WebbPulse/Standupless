/**
 * The delayed pending flag: a placeholder shows only once a read has been
 * pending for the delay, so a fast read never flashes one.
 */

import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { PENDING_DELAY_MS, useDelayedPending } from './useDelayedPending';

describe('useDelayedPending', () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('stays false until the read has been pending for the delay', () => {
    const { result } = renderHook(() => useDelayedPending(true));
    expect(result.current).toBe(false);

    act(() => {
      vi.advanceTimersByTime(PENDING_DELAY_MS - 1);
    });
    expect(result.current).toBe(false);

    act(() => {
      vi.advanceTimersByTime(1);
    });
    expect(result.current).toBe(true);
  });

  it('never turns true when the read settles inside the delay', () => {
    const { result, rerender } = renderHook(
      ({ pending }: { pending: boolean }) => useDelayedPending(pending),
      { initialProps: { pending: true } }
    );
    act(() => {
      vi.advanceTimersByTime(PENDING_DELAY_MS / 2);
    });
    rerender({ pending: false });
    act(() => {
      vi.advanceTimersByTime(PENDING_DELAY_MS * 2);
    });
    expect(result.current).toBe(false);
  });

  it('turns false the moment the read settles', () => {
    const { result, rerender } = renderHook(
      ({ pending }: { pending: boolean }) => useDelayedPending(pending),
      { initialProps: { pending: true } }
    );
    act(() => {
      vi.advanceTimersByTime(PENDING_DELAY_MS);
    });
    expect(result.current).toBe(true);
    rerender({ pending: false });
    expect(result.current).toBe(false);
  });
});

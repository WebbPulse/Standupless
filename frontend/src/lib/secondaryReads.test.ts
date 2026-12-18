/**
 * The secondary-reads gate: an unclaimed gate opens shortly after the shell
 * knows its workspace, a claimed one waits for the first page to settle or
 * for the cap, and once open it stays open.
 */

import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  SECONDARY_READS_CAP_MS,
  SECONDARY_READS_UNCLAIMED_MS,
  claimSecondaryReads,
  resetSecondaryReads,
  useFirstPageGate,
  useSecondaryReadsFallback,
  useSecondaryReadsOpen,
} from './secondaryReads';

beforeEach(() => {
  vi.useFakeTimers();
  resetSecondaryReads();
});

afterEach(() => {
  vi.useRealTimers();
  resetSecondaryReads();
});

describe('the secondary-reads gate', () => {
  it('starts closed', () => {
    const { result } = renderHook(() => useSecondaryReadsOpen());
    expect(result.current).toBe(false);
  });

  it('opens an unclaimed gate shortly after the workspace is known', () => {
    const { result, rerender } = renderHook(
      ({ ready }: { ready: boolean }) => useSecondaryReadsFallback(ready),
      { initialProps: { ready: false } }
    );
    act(() => {
      vi.advanceTimersByTime(SECONDARY_READS_CAP_MS);
    });
    expect(result.current).toBe(false);

    rerender({ ready: true });
    act(() => {
      vi.advanceTimersByTime(SECONDARY_READS_UNCLAIMED_MS - 1);
    });
    expect(result.current).toBe(false);
    act(() => {
      vi.advanceTimersByTime(1);
    });
    expect(result.current).toBe(true);
  });

  it('holds a claimed gate until the first page settles', () => {
    const shell = renderHook(() => useSecondaryReadsFallback(true));
    const page = renderHook(
      ({ settled }: { settled: boolean }) => useFirstPageGate(settled),
      { initialProps: { settled: false } }
    );
    act(() => {
      vi.advanceTimersByTime(SECONDARY_READS_UNCLAIMED_MS * 2);
    });
    expect(shell.result.current).toBe(false);
    expect(page.result.current).toBe(false);

    page.rerender({ settled: true });
    expect(shell.result.current).toBe(true);
    expect(page.result.current).toBe(true);
  });

  it('opens a claimed gate at the cap when the first page never settles', () => {
    claimSecondaryReads();
    const { result } = renderHook(() => useSecondaryReadsFallback(true));
    act(() => {
      vi.advanceTimersByTime(SECONDARY_READS_CAP_MS - 1);
    });
    expect(result.current).toBe(false);
    act(() => {
      vi.advanceTimersByTime(1);
    });
    expect(result.current).toBe(true);
  });

  it('stays open for a later issue view', () => {
    const first = renderHook(() => useFirstPageGate(true));
    expect(first.result.current).toBe(true);
    first.unmount();

    const second = renderHook(() => useFirstPageGate(false));
    expect(second.result.current).toBe(true);
  });
});

/**
 * A required read's state: pending, error and ready kept apart, and each
 * failure reported once rather than once a render or a retry.
 */

import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { subscribeToReadFailures, type ReadFailure } from '../lib/readState';
import { useReadState, type ReadSource } from './useReadState';

/** The failure reports announced while a test runs. */
let reports: ReadFailure[] = [];

/** Stops collecting reports. */
let stop: () => void = () => undefined;

describe('useReadState', () => {
  beforeEach(() => {
    reports = [];
    stop = subscribeToReadFailures((failure) => {
      reports.push(failure);
    });
    vi.spyOn(console, 'error').mockImplementation(() => undefined);
  });

  afterEach(() => {
    stop();
    vi.restoreAllMocks();
  });

  it('is pending with no data and no failure', () => {
    const { result } = renderHook(() =>
      useReadState('statuses', {
        hasData: false,
        error: null,
        refetch: () => undefined,
      })
    );
    expect(result.current.status).toBe('pending');
    expect(reports).toEqual([]);
  });

  it('is ready once data is held, even when a later poll failed', () => {
    const { result } = renderHook(() =>
      useReadState('statuses', {
        hasData: true,
        error: new Error('poll failed'),
        refetch: () => undefined,
      })
    );
    expect(result.current.status).toBe('ready');
  });

  it('is an error and reports the failure once across renders and retries with the same cause', () => {
    const refetch = vi.fn();
    const first = new Error('Not Found');
    const { result, rerender } = renderHook(
      (source: ReadSource) => useReadState('teams-config', source),
      { initialProps: { hasData: false, error: first, refetch } }
    );
    expect(result.current.status).toBe('error');
    rerender({ hasData: false, error: new Error('Not Found'), refetch });
    expect(reports).toHaveLength(1);
    expect(reports[0]).toEqual({
      read: 'teams-config',
      message: 'Not Found',
      status: null,
    });

    act(() => {
      result.current.retry();
    });
    expect(refetch).toHaveBeenCalledTimes(1);
  });

  it('reports again after a success clears the failure', () => {
    const refetch = vi.fn();
    const failing: ReadSource = {
      hasData: false,
      error: new Error('down'),
      refetch,
    };
    const { rerender } = renderHook(
      (source: ReadSource) => useReadState('labels', source),
      { initialProps: failing }
    );
    rerender({ hasData: true, error: null, refetch });
    rerender({ hasData: false, error: new Error('down'), refetch });
    expect(reports).toHaveLength(2);
  });
});

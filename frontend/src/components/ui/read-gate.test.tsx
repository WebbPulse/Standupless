/**
 * ReadGate keeps a read's states apart: the placeholder, held invisible for
 * 150 ms; the error with a retry; and the content only once it has loaded.
 */

import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ReadStatus } from '../../lib/readState';
import ReadGate from './read-gate';

/** Mounts the gate over a read in `status` with the retry given. */
const renderGate = (status: ReadStatus, retry: () => void = vi.fn()) =>
  render(
    <ReadGate
      read={{ status, retry }}
      placeholder={<span role="status" aria-label="Loading rows" />}
      errorMessage="Couldn't load the rows."
    >
      <p>No rows yet.</p>
    </ReadGate>
  );

afterEach(() => {
  vi.useRealTimers();
});

describe('ReadGate', () => {
  it('holds the placeholder invisible for 150 ms, then shows it, and never the content', () => {
    vi.useFakeTimers();
    renderGate('pending');
    const held = screen
      .getByRole('status', { name: 'Loading rows' })
      .closest('[data-pending]');
    expect(held).toHaveAttribute('data-pending', 'held');
    expect(held).toHaveClass('invisible');
    act(() => {
      vi.advanceTimersByTime(150);
    });
    expect(held).toHaveAttribute('data-pending', 'shown');
    expect(held).not.toHaveClass('invisible');
    expect(screen.queryByText('No rows yet.')).not.toBeInTheDocument();
  });

  it('shows a loud error with a retry when the read failed', () => {
    const retry = vi.fn();
    renderGate('error', retry);
    expect(screen.getByRole('alert')).toHaveTextContent(
      "Couldn't load the rows."
    );
    expect(screen.queryByText('No rows yet.')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(retry).toHaveBeenCalledTimes(1);
  });

  it('shows the content once the read has loaded', () => {
    renderGate('ready');
    expect(screen.getByText('No rows yet.')).toBeInTheDocument();
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });
});

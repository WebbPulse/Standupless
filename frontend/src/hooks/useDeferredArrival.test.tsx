/**
 * A value's first arrival reaches the slow surface only after the effects of
 * the render that brought it have run, while a value present on mount and a
 * later change are drawn at once.
 */

import { act, render, screen } from '@testing-library/react';
import { useEffect } from 'react';
import type React from 'react';
import { expect, it } from 'vitest';
import { useDeferredArrival } from './useDeferredArrival';

/** Draws the value as the slow surface does, noting each render. */
const Surface: React.FC<{ value: string | null; log: string[] }> = ({
  value,
  log,
}) => {
  const shown = useDeferredArrival(value);
  log.push(`draw ${shown ?? 'nothing'}`);
  return <p>{shown ?? 'nothing'}</p>;
};

/** Reads for the value in an effect, as the page does. */
const Page: React.FC<{ value: string | null; log: string[] }> = ({
  value,
  log,
}) => {
  useEffect(() => {
    if (value !== null) log.push(`read ${value}`);
  }, [value, log]);
  return null;
};

/** The surface and the page side by side over one value. */
const Both: React.FC<{ value: string | null; log: string[] }> = (props) => (
  <>
    <Surface {...props} />
    <Page {...props} />
  </>
);

it('lets the page read before the first arrival is drawn', () => {
  const log: string[] = [];
  const { rerender } = render(<Both value={null} log={log} />);
  log.length = 0;

  act(() => rerender(<Both value="teams" log={log} />));

  expect(log.indexOf('read teams')).toBeGreaterThan(-1);
  expect(log.indexOf('read teams')).toBeLessThan(log.indexOf('draw teams'));
  expect(screen.getByText('teams')).toBeInTheDocument();
});

it('draws a value that is already there on mount at once', () => {
  const log: string[] = [];
  render(<Both value="teams" log={log} />);
  expect(log[0]).toBe('draw teams');
});

it('draws a later change at once', () => {
  const log: string[] = [];
  const { rerender } = render(<Both value="teams" log={log} />);
  log.length = 0;

  act(() => rerender(<Both value="reordered" log={log} />));

  expect(log[0]).toBe('draw reordered');
});

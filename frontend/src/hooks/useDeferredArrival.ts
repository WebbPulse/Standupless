/**
 * Lets the page go first when a slow surface and the page both wait on the
 * same read. Drawing a long list, such as the sidebar's teams, in the render
 * that first brings the data keeps the main thread busy before any effect of
 * the page can run, so the page's own reads leave late.
 */

import { useDeferredValue } from 'react';

/**
 * Holds a value's first arrival back by one render: the render that brings it
 * still answers null, and a second, interruptible render follows with the
 * value once the effects of the first have run. A value that is already there
 * on mount, and every later change, is answered at once.
 *
 * @param value - The value, null until it has been read.
 * @returns The value, or null for the one render in which it arrives.
 */
export const useDeferredArrival = <T>(value: T | null): T | null => {
  const settled = useDeferredValue(value);
  return settled === null ? null : value;
};

export default useDeferredArrival;

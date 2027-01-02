/**
 * Pro goes on the pricing page only when the build is told so in full.
 */

import { describe, expect, it } from 'vitest';
import { parseBillingProEnabled } from './app';

describe('parseBillingProEnabled', () => {
  it('is on for the word true', () => {
    expect(parseBillingProEnabled('true')).toBe(true);
  });

  it.each([undefined, '', 'false', '1', 'TRUE'])('is off for %s', (value) => {
    expect(parseBillingProEnabled(value)).toBe(false);
  });
});

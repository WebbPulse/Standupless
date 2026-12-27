/** Reading a share token off an address and off a history entry. */

import { describe, expect, it } from 'vitest';
import { addressShareToken, heldShareToken } from './shareToken';

describe('addressShareToken', () => {
  it('reads the fragment a new link carries', () => {
    expect(addressShareToken('#shr_abc', undefined)).toBe('shr_abc');
  });

  it('reads the path an older link carries', () => {
    expect(addressShareToken('', 'shr_abc')).toBe('shr_abc');
  });

  it('prefers the fragment when both are there', () => {
    expect(addressShareToken('#shr_new', 'shr_old')).toBe('shr_new');
  });

  it('finds nothing in an address without a token', () => {
    expect(addressShareToken('', undefined)).toBeNull();
    expect(addressShareToken('#', '')).toBeNull();
  });
});

describe('heldShareToken', () => {
  it('reads the token the page kept', () => {
    expect(heldShareToken({ shareToken: 'shr_abc' })).toBe('shr_abc');
  });

  it.each([
    null,
    undefined,
    'shr_abc',
    {},
    { shareToken: '' },
    { shareToken: 1 },
  ])('ignores state it did not write: %j', (state) => {
    expect(heldShareToken(state)).toBeNull();
  });
});

/** Reading an invite token off an address and keeping it across a sign in. */

import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  addressInviteToken,
  dropInviteToken,
  keepInviteToken,
  keptInviteToken,
  withoutInviteToken,
} from './inviteToken';

afterEach(() => {
  vi.unstubAllGlobals();
  globalThis.sessionStorage.clear();
});

describe('addressInviteToken', () => {
  it('reads the fragment a new link carries', () => {
    expect(addressInviteToken('#token=tok%2Fabc', '')).toBe('tok/abc');
  });

  it('reads the query an older link carries', () => {
    expect(addressInviteToken('', '?token=tok-abc')).toBe('tok-abc');
  });

  it('prefers the fragment when both are there', () => {
    expect(addressInviteToken('#token=new', '?token=old')).toBe('new');
  });

  it.each([
    { label: 'an address with no parameters', hash: '', search: '' },
    {
      label: 'an address with other parameters',
      hash: '#mfa_ticket=abc',
      search: '?sso=1',
    },
    {
      label: 'an address where the token is empty',
      hash: '#token=',
      search: '?token=',
    },
  ])('finds nothing in $label', ({ hash, search }) => {
    expect(addressInviteToken(hash, search)).toBeNull();
  });
});

describe('withoutInviteToken', () => {
  it('keeps the other parameters', () => {
    expect(withoutInviteToken('?token=abc&sso=1')).toBe('?sso=1');
    expect(withoutInviteToken('?token=abc')).toBe('');
  });
});

describe('the kept token', () => {
  it('is held for its own page until it is dropped', () => {
    keepInviteToken('join', 'tok-abc');

    expect(keptInviteToken('join')).toBe('tok-abc');
    expect(keptInviteToken('invite')).toBeNull();

    dropInviteToken('join');
    expect(keptInviteToken('join')).toBeNull();
  });

  it('is skipped where the browser blocks storage', () => {
    const blocked = (): never => {
      throw new Error('blocked');
    };
    vi.stubGlobal('sessionStorage', {
      getItem: blocked,
      setItem: blocked,
      removeItem: blocked,
      clear: () => undefined,
    });

    expect(() => {
      keepInviteToken('join', 'tok-abc');
      dropInviteToken('join');
    }).not.toThrow();
    expect(keptInviteToken('join')).toBeNull();
  });
});

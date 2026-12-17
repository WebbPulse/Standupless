/**
 * The wording of a second-factor lockout.
 */

import { describe, expect, it } from 'vitest';
import { lockoutMessage } from './lockout';

describe('lockoutMessage', () => {
  it('rounds the wait up to whole minutes', () => {
    expect(lockoutMessage(300000)).toBe(
      'Too many attempts, try again in 5 minutes.'
    );
    expect(lockoutMessage(61000)).toBe(
      'Too many attempts, try again in 2 minutes.'
    );
  });

  it('never says less than a minute', () => {
    expect(lockoutMessage(5000)).toBe(
      'Too many attempts, try again in 1 minute.'
    );
  });
});

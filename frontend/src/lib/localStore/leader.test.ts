/**
 * The leader election: one holder per lock, the next waiting tab takes over
 * when the leader stops, a tab that stops while waiting never leads, and a
 * browser without Web Locks leads at once.
 */

import { describe, expect, it, vi } from 'vitest';
import { FakeLocks } from '../../test/localStore';
import { electLeader } from './leader';

describe('electLeader', () => {
  it('lets one tab lead and hands the lock to the next on stop', async () => {
    const locks = new FakeLocks();
    const onFirst = vi.fn();
    const onSecond = vi.fn();

    const first = electLeader(locks, 'lock', onFirst);
    const second = electLeader(locks, 'lock', onSecond);
    await vi.waitFor(() => {
      expect(onFirst).toHaveBeenCalledTimes(1);
    });

    expect(first.leading).toBe(true);
    expect(second.leading).toBe(false);
    expect(onSecond).not.toHaveBeenCalled();

    first.stop();
    await vi.waitFor(() => {
      expect(second.leading).toBe(true);
    });
    expect(first.leading).toBe(false);
    expect(onSecond).toHaveBeenCalledTimes(1);
    second.stop();
  });

  it('aborts the leader’s signal when it stops', async () => {
    const locks = new FakeLocks();
    let signal: AbortSignal | null = null;
    const leadership = electLeader(locks, 'lock', (given) => {
      signal = given;
    });
    await vi.waitFor(() => {
      expect(signal).not.toBeNull();
    });

    leadership.stop();

    expect(signal).toHaveProperty('aborted', true);
  });

  it('never leads once it stopped waiting', async () => {
    const locks = new FakeLocks();
    const first = electLeader(locks, 'lock', () => undefined);
    const onSecond = vi.fn();
    const second = electLeader(locks, 'lock', onSecond);
    await vi.waitFor(() => {
      expect(first.leading).toBe(true);
    });

    second.stop();
    first.stop();
    await Promise.resolve();
    await Promise.resolve();

    expect(onSecond).not.toHaveBeenCalled();
    expect(locks.waitingFor('lock')).toBe(0);
  });

  it('leads at once without a lock manager', () => {
    const onLead = vi.fn();
    const leadership = electLeader(null, 'lock', onLead);

    expect(leadership.leading).toBe(true);
    expect(onLead).toHaveBeenCalledTimes(1);
  });
});

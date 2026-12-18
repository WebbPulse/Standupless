/**
 * Tests for the updater state machine: quiet background checks, the ready
 * pill, retries with backoff, manual checks and installing an earlier
 * download before the window opens.
 */

import assert from 'node:assert/strict';
import { describe, it } from 'node:test';
import { parseUpdateCommand } from '../src/ipc';
import {
  CHECK_INTERVAL_MS,
  compareVersions,
  createUpdateController,
  LAUNCH_HOLD_MS,
  NOTICE_MS,
  RETRY_BASE_MS,
  type LaunchOutcome,
  type UpdateController,
  type UpdatePill,
} from '../src/updateController';

/** A manual clock whose timers fire only when advanced. */
class FakeTimers {
  now = 0;
  private next = 1;
  private readonly pending = new Map<number, { at: number; run: () => void }>();

  /**
   * Registers a timer.
   *
   * @param run - The callback.
   * @param ms - The delay.
   * @returns The timer handle.
   */
  setTimeout = (run: () => void, ms: number): unknown => {
    const id = this.next;
    this.next += 1;
    this.pending.set(id, { at: this.now + ms, run });
    return id;
  };

  /**
   * Cancels a timer.
   *
   * @param handle - The handle setTimeout returned.
   */
  clearTimeout = (handle: unknown): void => {
    if (typeof handle === 'number') this.pending.delete(handle);
  };

  /**
   * Moves the clock forward, firing every timer that falls due.
   *
   * @param ms - How far to move.
   */
  advance(ms: number): void {
    const target = this.now + ms;
    for (;;) {
      let due: [number, { at: number; run: () => void }] | null = null;
      for (const entry of this.pending) {
        if (
          entry[1].at <= target &&
          (due === null || entry[1].at < due[1].at)
        ) {
          due = entry;
        }
      }
      if (due === null) break;
      this.pending.delete(due[0]);
      this.now = due[1].at;
      due[1].run();
    }
    this.now = target;
  }

  /** The delays of the timers still waiting, relative to now. */
  delays(): number[] {
    return [...this.pending.values()].map((timer) => timer.at - this.now);
  }
}

/** One pending check the test settles by hand. */
interface Check {
  resolve(): void;
  reject(error: Error): void;
}

/** The controller under test and everything it reports to. */
interface Harness {
  controller: UpdateController;
  timers: FakeTimers;
  checks: Check[];
  installs: number;
  downloads: number;
  pills: (UpdatePill | null)[];
  logs: string[];
  stored: { version: string | null };
}

/**
 * Builds a controller over fakes.
 *
 * @param options - The running version, whether announce-only, and an
 *   earlier download.
 * @returns The harness.
 */
const harness = (
  options: {
    currentVersion?: string;
    announceOnly?: boolean;
    stored?: string | null;
  } = {}
): Harness => {
  const timers = new FakeTimers();
  const stored = { version: options.stored ?? null };
  const result: Omit<Harness, 'controller'> = {
    timers,
    checks: [],
    installs: 0,
    downloads: 0,
    pills: [],
    logs: [],
    stored,
  };
  const controller = createUpdateController({
    currentVersion: options.currentVersion ?? '0.1.5',
    announceOnly: options.announceOnly ?? false,
    check: () =>
      new Promise<void>((resolve, reject) => {
        result.checks.push({ resolve, reject });
      }),
    install: () => {
      result.installs += 1;
    },
    openDownload: () => {
      result.downloads += 1;
    },
    log: (message) => {
      result.logs.push(message);
    },
    timers,
    pending: {
      read: () => stored.version,
      write: (version) => {
        stored.version = version;
      },
      clear: () => {
        stored.version = null;
      },
    },
    onPill: (pill) => {
      result.pills.push(pill);
    },
  });
  return Object.assign(result, { controller });
};

/** Lets promise callbacks run. */
const settle = (): Promise<void> =>
  new Promise((resolve) => {
    setImmediate(resolve);
  });

void describe('compareVersions', () => {
  void it('orders versions numerically', () => {
    assert.ok(compareVersions('0.1.10', '0.1.9') > 0);
    assert.ok(compareVersions('0.1.5', '0.2.0') < 0);
    assert.equal(compareVersions('1.0.0', '1.0'), 0);
    assert.equal(compareVersions('1.2.3-beta.1', '1.2.3'), 0);
  });
});

void describe('parseUpdateCommand', () => {
  void it('accepts only the pill actions', () => {
    assert.equal(parseUpdateCommand('restart'), 'restart');
    assert.equal(parseUpdateCommand('download'), 'download');
    assert.equal(parseUpdateCommand('install'), null);
    assert.equal(parseUpdateCommand({ type: 'restart' }), null);
  });
});

void describe('background updates', () => {
  void it('checks on launch without holding the window', async () => {
    const h = harness();
    const outcome = await h.controller.start();
    assert.equal(outcome, 'show');
    assert.equal(h.checks.length, 1);
    assert.equal(h.controller.pill(), null);
  });

  void it('downloads quietly and shows the ready pill only when done', async () => {
    const h = harness();
    void h.controller.start();
    h.controller.handle({ type: 'available', version: '0.1.6' });
    h.checks[0]?.resolve();
    await settle();
    assert.equal(h.controller.pill(), null);
    assert.ok(h.pills.every((pill) => pill === null));

    h.controller.handle({ type: 'downloaded', version: '0.1.6' });
    assert.deepEqual(h.controller.pill(), {
      label: 'Update ready, restart',
      action: 'restart',
      tone: 'ready',
    });
    assert.equal(h.stored.version, '0.1.6');
    assert.equal(h.installs, 0);

    h.controller.act('restart');
    assert.equal(h.installs, 1);
  });

  void it('checks again every half hour', async () => {
    const h = harness();
    void h.controller.start();
    h.controller.handle({ type: 'not-available' });
    h.checks[0]?.resolve();
    await settle();
    assert.deepEqual(h.timers.delays(), [CHECK_INTERVAL_MS]);
    h.timers.advance(CHECK_INTERVAL_MS);
    assert.equal(h.checks.length, 2);
  });

  void it('stops checking once an update is ready', async () => {
    const h = harness();
    void h.controller.start();
    h.controller.handle({ type: 'available', version: '0.1.6' });
    h.checks[0]?.resolve();
    h.controller.handle({ type: 'downloaded', version: '0.1.6' });
    await settle();
    h.timers.advance(CHECK_INTERVAL_MS * 3);
    assert.equal(h.checks.length, 1);
  });

  void it('logs failures and retries with a growing delay, without a pill', async () => {
    const h = harness();
    void h.controller.start();
    h.checks[0]?.reject(new Error('offline'));
    await settle();
    assert.deepEqual(h.timers.delays(), [RETRY_BASE_MS]);
    assert.ok(h.logs.some((line) => line.includes('offline')));

    h.timers.advance(RETRY_BASE_MS);
    h.checks[1]?.reject(new Error('offline'));
    await settle();
    assert.deepEqual(h.timers.delays(), [RETRY_BASE_MS * 2]);
    assert.ok(h.pills.every((pill) => pill === null));

    h.timers.advance(RETRY_BASE_MS * 2);
    h.controller.handle({ type: 'not-available' });
    h.checks[2]?.resolve();
    await settle();
    assert.deepEqual(h.timers.delays(), [CHECK_INTERVAL_MS]);
  });

  void it('caps the retry delay at the check interval', async () => {
    const h = harness();
    void h.controller.start();
    for (let attempt = 0; attempt < 12; attempt += 1) {
      h.checks[attempt]?.reject(new Error('offline'));
      await settle();
      const [delay] = h.timers.delays();
      assert.ok(delay !== undefined && delay <= CHECK_INTERVAL_MS);
      h.timers.advance(delay ?? 0);
    }
    assert.deepEqual(h.timers.delays().length, 0);
    h.checks[12]?.reject(new Error('offline'));
    await settle();
    assert.deepEqual(h.timers.delays(), [CHECK_INTERVAL_MS]);
  });

  void it('treats a failed download as a quiet retry', async () => {
    const h = harness();
    void h.controller.start();
    h.controller.handle({ type: 'available', version: '0.1.6' });
    h.checks[0]?.resolve();
    await settle();
    h.controller.handle({ type: 'error', message: 'sha512 mismatch' });
    assert.equal(h.controller.pill(), null);
    assert.deepEqual(h.timers.delays(), [RETRY_BASE_MS]);
    assert.ok(h.logs.some((line) => line.includes('sha512 mismatch')));
  });
});

void describe('manual checks', () => {
  void it('shows progress and then that the app is up to date', async () => {
    const h = harness();
    void h.controller.start();
    h.controller.handle({ type: 'not-available' });
    h.checks[0]?.resolve();
    await settle();

    h.controller.checkNow();
    assert.equal(h.controller.pill()?.label, 'Checking for updates');
    h.controller.handle({ type: 'not-available' });
    h.checks[1]?.resolve();
    await settle();
    assert.equal(h.controller.pill()?.label, 'Standupless is up to date');
    h.timers.advance(NOTICE_MS);
    assert.equal(h.controller.pill(), null);
  });

  void it('says a failed check failed, without a dialog', async () => {
    const h = harness();
    void h.controller.start();
    h.controller.checkNow();
    h.checks[0]?.reject(new Error('offline'));
    await settle();
    assert.equal(h.controller.pill()?.label, 'Could not check for updates');
    assert.equal(h.controller.pill()?.action, null);
  });

  void it('shows the download while it runs', async () => {
    const h = harness();
    void h.controller.start();
    h.controller.checkNow();
    h.controller.handle({ type: 'available', version: '0.1.6' });
    h.checks[0]?.resolve();
    await settle();
    assert.equal(h.controller.pill()?.label, 'Downloading update');
    h.controller.handle({ type: 'downloaded', version: '0.1.6' });
    assert.equal(h.controller.pill()?.action, 'restart');
  });
});

void describe('announce-only builds', () => {
  void it('offers the download page instead of installing', async () => {
    const h = harness({ announceOnly: true });
    void h.controller.start();
    h.controller.handle({ type: 'available', version: '0.1.6' });
    h.checks[0]?.resolve();
    await settle();
    assert.deepEqual(h.controller.pill(), {
      label: 'Standupless 0.1.6 available',
      action: 'download',
      tone: 'ready',
    });
    h.controller.act('restart');
    assert.equal(h.installs, 0);
    h.controller.act('download');
    assert.equal(h.downloads, 1);
  });
});

void describe('an update downloaded by an earlier run', () => {
  void it('installs before the window opens', async () => {
    const h = harness({ stored: '0.1.6' });
    let outcome: LaunchOutcome | null = null;
    void h.controller.start().then((value) => {
      outcome = value;
    });
    await settle();
    assert.equal(outcome, null);
    h.controller.handle({ type: 'available', version: '0.1.6' });
    h.controller.handle({ type: 'downloaded', version: '0.1.6' });
    await settle();
    assert.equal(outcome, 'installing');
    assert.equal(h.installs, 1);
  });

  void it('opens the window anyway when the updater is slow', async () => {
    const h = harness({ stored: '0.1.6' });
    let outcome: LaunchOutcome | null = null;
    void h.controller.start().then((value) => {
      outcome = value;
    });
    h.timers.advance(LAUNCH_HOLD_MS);
    await settle();
    assert.equal(outcome, 'show');
    h.controller.handle({ type: 'available', version: '0.1.6' });
    h.controller.handle({ type: 'downloaded', version: '0.1.6' });
    assert.equal(h.installs, 0);
    assert.equal(h.controller.pill()?.action, 'restart');
  });

  void it('opens the window at once when the check fails', async () => {
    const h = harness({ stored: '0.1.6' });
    const outcome = h.controller.start();
    h.checks[0]?.reject(new Error('offline'));
    assert.equal(await outcome, 'show');
  });

  void it('forgets a download that is already installed', async () => {
    const h = harness({ stored: '0.1.6', currentVersion: '0.1.6' });
    assert.equal(await h.controller.start(), 'show');
    assert.equal(h.stored.version, null);
  });

  void it('forgets a download the channel no longer offers', async () => {
    const h = harness({ stored: '0.1.6' });
    const outcome = h.controller.start();
    h.controller.handle({ type: 'not-available' });
    assert.equal(await outcome, 'show');
    assert.equal(h.stored.version, null);
  });
});

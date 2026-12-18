/**
 * The updater's state machine, kept free of Electron so it can be tested on
 * its own. It checks on launch and every half hour, downloads quietly, retries
 * failures with a growing delay, and tells the window chrome what to show: no
 * dialogs, only a small pill once an update is ready to install. A launch that
 * finds an update downloaded by an earlier run installs it before the window
 * appears, waiting a bounded time for the updater to confirm it.
 */

/** How often a running app checks again after a successful check. */
export const CHECK_INTERVAL_MS = 30 * 60 * 1000;

/** The first retry delay after a failure; each further failure doubles it. */
export const RETRY_BASE_MS = 60 * 1000;

/** How long a launch waits on an earlier download before showing the window. */
export const LAUNCH_HOLD_MS = 8 * 1000;

/** How long a manual check's result stays in the pill. */
export const NOTICE_MS = 5 * 1000;

/** What the updater reports back to the controller. */
export type UpdaterEvent =
  | { type: 'available'; version: string }
  | { type: 'not-available' }
  | { type: 'downloaded'; version: string }
  | { type: 'error'; message: string };

/** What the pill does when clicked. */
export type PillAction = 'restart' | 'download';

/** The pill the window chrome draws, or nothing. */
export interface UpdatePill {
  label: string;
  action: PillAction | null;
  tone: 'ready' | 'info';
}

/** What a launch should do once the updater has looked at earlier downloads. */
export type LaunchOutcome = 'installing' | 'show';

/** Timer functions, injected so tests control time. */
export interface Timers {
  setTimeout(callback: () => void, ms: number): unknown;
  clearTimeout(handle: unknown): void;
}

/** Remembers the version of a finished download across runs. */
export interface PendingStore {
  read(): string | null;
  write(version: string): void;
  clear(): void;
}

/** Everything the controller drives or reports to. */
export interface ControllerDeps {
  currentVersion: string;
  /** Whether this build can only point at a download, not install. */
  announceOnly: boolean;
  /** Starts a check, downloading too unless announce-only. Rejects on failure. */
  check(): Promise<void>;
  /** Quits and installs the downloaded update, then relaunches. */
  install(): void;
  /** Opens the page to download the new version by hand. */
  openDownload(): void;
  log(message: string): void;
  timers: Timers;
  pending: PendingStore;
  onPill(pill: UpdatePill | null): void;
}

/** The controller the Electron glue drives. */
export interface UpdateController {
  /** Starts checking; resolves with what the launch should do. */
  start: () => Promise<LaunchOutcome>;
  /** Feeds in an event from the updater. */
  handle: (event: UpdaterEvent) => void;
  /** Runs a check the person asked for; its result shows in the pill. */
  checkNow: () => void;
  /** Runs the pill's action. */
  act: (action: PillAction) => void;
  /** The pill to draw now. */
  pill: () => UpdatePill | null;
}

/**
 * Compares two dotted versions numerically, ignoring any prerelease suffix.
 *
 * @param a - The first version.
 * @param b - The second version.
 * @returns A negative number, zero or a positive number as `a` is older than,
 *   equal to or newer than `b`.
 */
export const compareVersions = (a: string, b: string): number => {
  const parts = (value: string): number[] =>
    (value.split('-')[0] ?? '')
      .split('.')
      .map((part) => Number.parseInt(part, 10) || 0);
  const left = parts(a);
  const right = parts(b);
  for (let index = 0; index < Math.max(left.length, right.length); index += 1) {
    const diff = (left[index] ?? 0) - (right[index] ?? 0);
    if (diff !== 0) return diff;
  }
  return 0;
};

/**
 * Builds the update controller.
 *
 * @param deps - The updater, timers, store and sinks it works through.
 * @returns The controller.
 */
export const createUpdateController = (
  deps: ControllerDeps
): UpdateController => {
  type Phase = 'idle' | 'checking' | 'downloading';
  let phase: Phase = 'idle';
  let ready: string | null = null;
  let available: string | null = null;
  let manual = false;
  let notice: 'current' | 'failed' | null = null;
  let failures = 0;
  let nextCheck: unknown = null;
  let noticeTimer: unknown = null;
  let holding: ((outcome: LaunchOutcome) => void) | null = null;
  let holdTimer: unknown = null;
  let lastPill = '';

  const pill = (): UpdatePill | null => {
    if (ready !== null) {
      return {
        label: 'Update ready, restart',
        action: 'restart',
        tone: 'ready',
      };
    }
    if (available !== null) {
      return {
        label: `Standupless ${available} available`,
        action: 'download',
        tone: 'ready',
      };
    }
    if (manual && phase === 'checking') {
      return { label: 'Checking for updates', action: null, tone: 'info' };
    }
    if (manual && phase === 'downloading') {
      return { label: 'Downloading update', action: null, tone: 'info' };
    }
    if (notice === 'current') {
      return { label: 'Standupless is up to date', action: null, tone: 'info' };
    }
    if (notice === 'failed') {
      return {
        label: 'Could not check for updates',
        action: null,
        tone: 'info',
      };
    }
    return null;
  };

  const publish = (): void => {
    const current = pill();
    const key = JSON.stringify(current);
    if (key === lastPill) return;
    lastPill = key;
    deps.onPill(current);
  };

  const showNotice = (kind: 'current' | 'failed'): void => {
    manual = false;
    notice = kind;
    if (noticeTimer !== null) deps.timers.clearTimeout(noticeTimer);
    noticeTimer = deps.timers.setTimeout(() => {
      noticeTimer = null;
      notice = null;
      publish();
    }, NOTICE_MS);
  };

  const schedule = (ms: number): void => {
    if (nextCheck !== null) deps.timers.clearTimeout(nextCheck);
    nextCheck = deps.timers.setTimeout(() => {
      nextCheck = null;
      run();
    }, ms);
  };

  const releaseHold = (outcome: LaunchOutcome): void => {
    if (holding === null) return;
    const resolve = holding;
    holding = null;
    if (holdTimer !== null) deps.timers.clearTimeout(holdTimer);
    holdTimer = null;
    resolve(outcome);
  };

  const fail = (message: string): void => {
    failures += 1;
    const delay = Math.min(
      RETRY_BASE_MS * 2 ** (failures - 1),
      CHECK_INTERVAL_MS
    );
    deps.log(`update failed (${message}); retrying in ${delay / 1000}s`);
    const wasManual = manual;
    phase = 'idle';
    manual = false;
    if (wasManual) showNotice('failed');
    releaseHold('show');
    schedule(delay);
    publish();
  };

  const succeed = (): void => {
    failures = 0;
    schedule(CHECK_INTERVAL_MS);
  };

  const run = (): void => {
    if (phase !== 'idle' || ready !== null) {
      schedule(CHECK_INTERVAL_MS);
      publish();
      return;
    }
    phase = 'checking';
    notice = null;
    publish();
    deps.log('checking for updates');
    deps.check().then(
      () => {
        if (phase === 'checking') {
          phase = 'idle';
          succeed();
          if (manual) showNotice('current');
          releaseHold('show');
          publish();
        }
      },
      (error: unknown) => {
        if (phase !== 'checking') return;
        fail(error instanceof Error ? error.message : String(error));
      }
    );
  };

  const handle = (event: UpdaterEvent): void => {
    switch (event.type) {
      case 'available':
        deps.log(`update ${event.version} available`);
        succeed();
        if (deps.announceOnly) {
          phase = 'idle';
          available = event.version;
          manual = false;
          releaseHold('show');
        } else {
          phase = 'downloading';
        }
        break;
      case 'not-available':
        succeed();
        deps.pending.clear();
        if (phase === 'checking') {
          phase = 'idle';
          if (manual) showNotice('current');
        }
        releaseHold('show');
        break;
      case 'downloaded':
        deps.log(`update ${event.version} downloaded`);
        phase = 'idle';
        manual = false;
        ready = event.version;
        deps.pending.write(event.version);
        if (holding !== null) {
          deps.log(`installing ${event.version} before the window opens`);
          releaseHold('installing');
          deps.install();
        }
        break;
      case 'error':
        if (phase === 'downloading') {
          fail(event.message);
          return;
        }
        deps.log(`updater error: ${event.message}`);
        break;
    }
    publish();
  };

  const start = (): Promise<LaunchOutcome> => {
    const earlier = deps.pending.read();
    let outcome: Promise<LaunchOutcome> = Promise.resolve('show');
    if (earlier !== null) {
      if (
        compareVersions(earlier, deps.currentVersion) > 0 &&
        !deps.announceOnly
      ) {
        deps.log(`found ${earlier} downloaded by an earlier run`);
        outcome = new Promise<LaunchOutcome>((resolve) => {
          holding = resolve;
          holdTimer = deps.timers.setTimeout(() => {
            holdTimer = null;
            deps.log('the earlier download was not confirmed in time');
            releaseHold('show');
          }, LAUNCH_HOLD_MS);
        });
      } else {
        deps.pending.clear();
      }
    }
    run();
    return outcome;
  };

  const checkNow = (): void => {
    if (ready !== null || available !== null) {
      publish();
      return;
    }
    manual = true;
    notice = null;
    if (phase === 'idle') {
      run();
    } else {
      publish();
    }
  };

  const act = (action: PillAction): void => {
    if (action === 'restart' && ready !== null) {
      deps.log(`restarting to install ${ready}`);
      deps.install();
    } else if (action === 'download' && available !== null) {
      deps.openDownload();
    }
  };

  return { start, handle, checkNow, act, pill };
};

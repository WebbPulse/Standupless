/**
 * Auto-update through electron-updater against the fixed `desktop-latest`
 * release the desktop workflow keeps current, read through the generic
 * provider in app-update.yml. Only packaged production builds check; a
 * staging or development run never replaces itself.
 *
 * Updates arrive quietly: the state machine in updateController.ts checks and
 * downloads in the background, logs failures to `updater.log` in the app's
 * logs folder and retries them, and the tab strip shows a pill once an update
 * is ready. It installs on quit, on the pill, or before the window opens on a
 * launch that finds an earlier download. electron-updater still checks each
 * download's sha512, and Squirrel.Mac its code signature.
 *
 * macOS refuses to install an update into an app without a Developer ID, so an
 * ad-hoc signed Mac build only offers a pill that opens the download page.
 */

import {
  appendFileSync,
  mkdirSync,
  readFileSync,
  rmSync,
  writeFileSync,
} from 'node:fs';
import { join } from 'node:path';
import { app, dialog, shell } from 'electron';
import { autoUpdater } from 'electron-updater';
import {
  downloadsUrl,
  isDeveloperIdSigned,
  type Environment,
} from './environment';
import {
  createUpdateController,
  type LaunchOutcome,
  type PendingStore,
  type PillAction,
  type UpdatePill,
} from './updateController';

/** What the rest of the shell uses from the updater. */
export interface Updates {
  /** Resolves with what the launch should do about an earlier download. */
  launch: Promise<LaunchOutcome>;
  /** Runs a check the person asked for. */
  checkNow: () => void;
  /** Runs a pill action. */
  act: (action: PillAction) => void;
  /** The pill to draw now. */
  pill: () => UpdatePill | null;
}

/** Whether this run may update itself. */
const canUpdate = (env: Environment): boolean =>
  env.autoUpdate && app.isPackaged;

/**
 * Appends one line to the updater log, never throwing.
 *
 * @param level - The severity.
 * @param message - The line to write.
 */
const writeLog = (level: string, message: string): void => {
  try {
    const dir = app.getPath('logs');
    mkdirSync(dir, { recursive: true });
    appendFileSync(
      join(dir, 'updater.log'),
      `${new Date().toISOString()} ${level} ${message}\n`
    );
  } catch {
    return;
  }
};

/**
 * Keeps the version of a finished download in the user data folder.
 *
 * @returns The store.
 */
const pendingStore = (): PendingStore => {
  const file = join(app.getPath('userData'), 'pending-update.json');
  return {
    read: () => {
      try {
        const parsed = JSON.parse(readFileSync(file, 'utf8')) as {
          version?: unknown;
        };
        return typeof parsed.version === 'string' ? parsed.version : null;
      } catch {
        return null;
      }
    },
    write: (version) => {
      try {
        writeFileSync(file, JSON.stringify({ version }));
      } catch (error) {
        writeLog('warn', `could not record the download: ${String(error)}`);
      }
    },
    clear: () => {
      rmSync(file, { force: true });
    },
  };
};

/**
 * Starts the background updater.
 *
 * @param env - The environment this build loads.
 * @param onPill - Called whenever the pill to draw changes.
 * @returns The updater's controls.
 */
export const startUpdater = (
  env: Environment,
  onPill: (pill: UpdatePill | null) => void
): Updates => {
  if (!canUpdate(env)) {
    return {
      launch: Promise.resolve('show'),
      checkNow: () => {
        void dialog.showMessageBox({
          type: 'info',
          message: 'Updates are off in this build.',
          detail: 'Development and staging builds do not update themselves.',
        });
      },
      act: () => undefined,
      pill: () => null,
    };
  }

  const announceOnly =
    process.platform === 'darwin' && !isDeveloperIdSigned(app.getAppPath());

  autoUpdater.logger = {
    info: (message?: unknown) => writeLog('info', String(message)),
    warn: (message?: unknown) => writeLog('warn', String(message)),
    error: (message?: unknown) => writeLog('error', String(message)),
    debug: () => undefined,
  };
  autoUpdater.autoDownload = !announceOnly;
  autoUpdater.autoInstallOnAppQuit = !announceOnly;
  autoUpdater.allowPrerelease = false;

  const controller = createUpdateController({
    currentVersion: app.getVersion(),
    announceOnly,
    check: async () => {
      const result = await autoUpdater.checkForUpdates();
      void result?.downloadPromise?.catch(() => undefined);
    },
    install: () => {
      setImmediate(() => {
        autoUpdater.quitAndInstall(true, true);
      });
    },
    openDownload: () => {
      void shell.openExternal(downloadsUrl(env));
    },
    log: (message) => {
      writeLog('info', message);
    },
    timers: {
      setTimeout: (callback, ms) => setTimeout(callback, ms).unref(),
      clearTimeout: (handle) => {
        clearTimeout(handle as NodeJS.Timeout);
      },
    },
    pending: pendingStore(),
    onPill,
  });

  autoUpdater.on('update-available', (info) => {
    controller.handle({ type: 'available', version: info.version });
  });
  autoUpdater.on('update-not-available', () => {
    controller.handle({ type: 'not-available' });
  });
  autoUpdater.on('update-downloaded', (info) => {
    controller.handle({ type: 'downloaded', version: info.version });
  });
  autoUpdater.on('error', (error) => {
    controller.handle({ type: 'error', message: error.message });
  });

  return {
    launch: controller.start(),
    checkNow: controller.checkNow,
    act: controller.act,
    pill: controller.pill,
  };
};

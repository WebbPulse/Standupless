/**
 * The `local_store` flag. It is off by default, so the store ships dark: no
 * database is created and the store's code is never loaded. A browser opts in
 * by setting the local storage key to `on`, which the e2e prod-scale fixture
 * and the WebbPulse workspace's own browsers do first.
 */

/** The local storage key that turns the local store on in this browser. */
export const LOCAL_STORE_FLAG_KEY = 'standupless.flags.local_store';

/**
 * Whether the local store is on in this browser.
 *
 * @returns True only when the flag key reads `on`.
 */
export const isLocalStoreEnabled = (): boolean => {
  try {
    return globalThis.localStorage.getItem(LOCAL_STORE_FLAG_KEY) === 'on';
  } catch {
    return false;
  }
};

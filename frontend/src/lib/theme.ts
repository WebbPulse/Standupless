/**
 * The colour theme the person picked, saved on the account and cached in this
 * browser.
 *
 * Dark is the default, because an issue tracker is a tool people keep open all
 * day and the product is designed dark first. A person can still pick light,
 * or "system" to follow the operating system. Storage, painting and following
 * the system and other tabs belong to the shared theme store from
 * `@webbpulse/app-shell`, which always writes the resolved light or dark to the
 * document's data-theme attribute.
 *
 * The pre-paint script in index.html is that store's boot script for the same
 * options, so the first frame is already in the right theme. Once signed in,
 * the account's theme wins and is written back to the cache, and a choice made
 * here is handed to the registered saver so it reaches the account.
 */

import {
  createThemeStore,
  type ThemePreference,
  type ThemeStoreOptions,
} from '@webbpulse/app-shell/theme';

/** The three settings a person can choose between. */
export type Theme = ThemePreference;

/** The theme a fresh browser gets. */
export const DEFAULT_THEME: Theme = 'dark';

/** The storage key the pre-paint script in index.html reads too. */
export const THEME_STORAGE_KEY = 'standupless-theme';

/** The settings in the order the toggle cycles through them. */
export const THEME_MODES: readonly Theme[] = ['dark', 'light', 'system'];

/**
 * How the theme is stored and painted, shared by the store and the pre-paint
 * script so the two cannot disagree. The chrome colours match `--bg`.
 */
export const THEME_OPTIONS = {
  storageKey: THEME_STORAGE_KEY,
  defaultPreference: DEFAULT_THEME,
  themeColor: { dark: '#141518', light: '#ffffff' },
  modes: THEME_MODES,
} satisfies ThemeStoreOptions;

/** The one theme store every control reads and writes through. */
export const themeStore = createThemeStore(THEME_OPTIONS);

/**
 * Narrows a stored value to a theme.
 *
 * @param held - The raw stored value.
 * @returns The theme, or null for anything that is not one.
 */
const asTheme = (held: string | null): Theme | null =>
  held === 'light' || held === 'dark' || held === 'system' ? held : null;

/**
 * Reads the theme this browser holds explicitly, which the store cannot tell
 * apart from the default.
 *
 * @returns The stored theme, or null when none is stored or storage fails.
 */
export const readStoredTheme = (): Theme | null => {
  try {
    return asTheme(globalThis.localStorage.getItem(THEME_STORAGE_KEY));
  } catch {
    return null;
  }
};

/**
 * Reads the current setting.
 *
 * @returns The stored setting, or the default when none is stored.
 */
export const readTheme = (): Theme => themeStore.getSnapshot().preference;

/**
 * Whether the page is painted dark right now, with "system" resolved against
 * the operating system.
 *
 * @returns True when the resolved theme is dark.
 */
export const isDarkNow = (): boolean =>
  themeStore.getSnapshot().resolved === 'dark';

/**
 * Subscribes to theme changes made here, in another tab, or by the operating
 * system while the setting is "system".
 *
 * @param listener - Called after each change.
 * @returns The unsubscribe function.
 */
export const subscribeTheme = (listener: () => void): (() => void) =>
  themeStore.subscribe(listener);

/**
 * Paints the stored theme and keeps the store listening for the operating
 * system and other tabs for the life of the page, so a "system" setting
 * follows the system even where no control showing the theme is mounted.
 *
 * @returns A function that stops listening.
 */
export const installTheme = (): (() => void) => {
  themeStore.apply();
  return themeStore.subscribe(() => undefined);
};

/** Saves a chosen theme to the account, set while someone is signed in. */
let saver: ((theme: Theme) => void) | null = null;

/**
 * Registers the account saver.
 *
 * @param next - The saver, or null on sign out.
 */
export const setThemeSaver = (next: ((theme: Theme) => void) | null): void => {
  saver = next;
};

/**
 * Paints and caches a theme without saving it to the account, for the
 * account's own value arriving. Unchanged values are a no-op.
 *
 * @param theme - The account's theme.
 */
export const adoptTheme = (theme: Theme): void => {
  if (readStoredTheme() === theme) return;
  themeStore.setPreference(theme);
};

/**
 * Applies a theme the person chose: paints it, caches it, tells the
 * subscribers and saves it to the account when someone is signed in.
 *
 * @param theme - The chosen theme.
 */
export const applyTheme = (theme: Theme): void => {
  themeStore.setPreference(theme);
  saver?.(theme);
};

/**
 * The setting after this one, in the order the toggle cycles.
 *
 * @param theme - The current setting.
 * @returns The next setting in {@link THEME_MODES}.
 */
export const nextTheme = (theme: Theme): Theme =>
  THEME_MODES[(THEME_MODES.indexOf(theme) + 1) % THEME_MODES.length] ??
  DEFAULT_THEME;

/**
 * How a setting reads on the toggle.
 *
 * @param theme - The setting.
 * @returns The toggle's label.
 */
export const themeLabel = (theme: Theme): string =>
  theme === 'system'
    ? 'Theme: system'
    : theme === 'light'
      ? 'Theme: light'
      : 'Theme: dark';

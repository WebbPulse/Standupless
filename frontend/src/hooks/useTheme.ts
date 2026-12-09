/**
 * The current colour theme as React state, shared by every control that shows
 * or changes it. It reads the shared theme store, so the sidebar toggle and
 * the command palette stay in step when either one changes the theme.
 */

import { useTheme as useThemeStore } from '@webbpulse/app-shell/theme';
import { applyTheme, themeStore, type Theme } from '../lib/theme';

/** What {@link useTheme} hands back. */
export interface ThemeState {
  /** The stored setting: dark, light or system. */
  theme: Theme;
  /** What the page is painted in, with system resolved. */
  resolved: 'light' | 'dark';
  /** Applies and remembers a setting, saving it to the account. */
  setTheme: (theme: Theme) => void;
}

/**
 * Reads the theme setting and re-renders whenever it changes.
 *
 * @returns The setting, what it resolves to, and its setter.
 */
export const useTheme = (): ThemeState => {
  const { preference, resolved } = useThemeStore(themeStore);
  return { theme: preference, resolved, setTheme: applyTheme };
};

export default useTheme;

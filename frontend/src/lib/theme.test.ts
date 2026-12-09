/**
 * The theme: a fresh browser gets dark, both from the store the app reads and
 * from the pre-paint script in index.html, which runs before any bundle loads
 * and must be the shared boot script for the same options or the first frame
 * flashes. The data-theme attribute always holds the resolved light or dark,
 * with "system" resolved from prefers-color-scheme.
 */

import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { runInNewContext } from 'node:vm';
import { themeBootScript } from '@webbpulse/app-shell/theme';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  adoptTheme,
  applyTheme,
  DEFAULT_THEME,
  installTheme,
  isDarkNow,
  nextTheme,
  readStoredTheme,
  readTheme,
  setThemeSaver,
  subscribeTheme,
  THEME_OPTIONS,
  THEME_STORAGE_KEY,
} from './theme';

const html = readFileSync(join(process.cwd(), 'index.html'), 'utf8');

/** Whether the operating system reports a dark preference in this test. */
let systemDark = false;

/** The listeners registered on the dark-scheme media query. */
const mediaListeners = new Set<() => void>();

/**
 * A `matchMedia` stand-in whose dark-scheme answer follows `systemDark`.
 *
 * @param query - The media query.
 * @returns A media query list for it.
 */
const fakeMatchMedia = (query: string): MediaQueryList => {
  const list = new EventTarget();
  return Object.assign(list, {
    media: query,
    get matches(): boolean {
      return query === '(prefers-color-scheme: dark)' && systemDark;
    },
    onchange: null,
    addListener: () => undefined,
    removeListener: () => undefined,
    addEventListener: (_type: string, listener: () => void) => {
      mediaListeners.add(listener);
    },
    removeEventListener: (_type: string, listener: () => void) => {
      mediaListeners.delete(listener);
    },
  });
};

/**
 * Flips the operating system's colour scheme and tells its listeners.
 *
 * @param dark - Whether the system now prefers dark.
 */
const setSystemDark = (dark: boolean): void => {
  systemDark = dark;
  for (const listener of [...mediaListeners]) listener();
};

/**
 * The theme statement that opens the inline pre-paint script.
 *
 * @returns The statement, as themeBootScript emits it.
 */
const prePaint = (): string => {
  const match = /<script>(\(function\(\)[^\n]*)\n/.exec(html);
  if (match?.[1] === undefined) throw new Error('no pre-paint script');
  return match[1];
};

/**
 * Resets the document to what index.html ships, then runs the script.
 *
 * @param stored - The stored theme, or null for a fresh browser.
 */
const runPrePaint = (stored: string | null): void => {
  const root = document.documentElement;
  root.setAttribute('data-theme', 'dark');
  document.head.innerHTML = '<meta name="theme-color" content="#141518" />';
  if (stored === null) {
    localStorage.removeItem(THEME_STORAGE_KEY);
  } else {
    localStorage.setItem(THEME_STORAGE_KEY, stored);
  }
  runInNewContext(prePaint(), {
    localStorage: globalThis.localStorage,
    document: globalThis.document,
    window: globalThis,
  });
};

/**
 * The browser chrome colour the theme-color meta holds.
 *
 * @returns Its content attribute.
 */
const chromeColour = (): string | null | undefined =>
  document.querySelector('meta[name="theme-color"]')?.getAttribute('content');

beforeEach(() => {
  systemDark = false;
  vi.stubGlobal('matchMedia', fakeMatchMedia);
});

afterEach(() => {
  setThemeSaver(null);
  localStorage.clear();
  mediaListeners.clear();
  vi.unstubAllGlobals();
  document.head.innerHTML = '';
  document.documentElement.removeAttribute('data-theme');
});

describe('the default', () => {
  it('is dark', () => {
    expect(DEFAULT_THEME).toBe('dark');
    expect(readTheme()).toBe('dark');
  });

  it('treats a stored value it does not know as the default', () => {
    localStorage.setItem(THEME_STORAGE_KEY, 'sepia');

    expect(readStoredTheme()).toBeNull();
    expect(readTheme()).toBe('dark');
  });

  it('ships the page painted dark before any script runs', () => {
    expect(html).toMatch(/<html lang="en" data-theme="dark">/);
    expect(html).toContain('<meta name="theme-color" content="#141518" />');
  });

  it('ships the shared boot script for the same options as the store', () => {
    expect(prePaint()).toBe(themeBootScript(THEME_OPTIONS));
  });

  it('leaves a fresh browser dark in the pre-paint script', () => {
    runPrePaint(null);

    expect(document.documentElement.getAttribute('data-theme')).toBe('dark');
  });
});

describe('choosing another theme', () => {
  it('paints light in the pre-paint script when light is stored', () => {
    runPrePaint('light');

    expect(document.documentElement.getAttribute('data-theme')).toBe('light');
    expect(chromeColour()).toBe('#ffffff');
  });

  it('resolves system from prefers-color-scheme in the pre-paint script', () => {
    systemDark = false;
    runPrePaint('system');
    expect(document.documentElement.getAttribute('data-theme')).toBe('light');
    expect(chromeColour()).toBe('#ffffff');

    systemDark = true;
    runPrePaint('system');
    expect(document.documentElement.getAttribute('data-theme')).toBe('dark');
    expect(chromeColour()).toBe('#141518');
  });

  it('remembers and paints the choice', () => {
    document.head.innerHTML = '<meta name="theme-color" content="#141518" />';
    applyTheme('light');

    expect(readTheme()).toBe('light');
    expect(document.documentElement.getAttribute('data-theme')).toBe('light');
    expect(chromeColour()).toBe('#ffffff');
  });

  it('paints system as the resolved scheme the system prefers', () => {
    systemDark = true;
    applyTheme('system');

    expect(readTheme()).toBe('system');
    expect(isDarkNow()).toBe(true);
    expect(document.documentElement.getAttribute('data-theme')).toBe('dark');

    systemDark = false;
    applyTheme('system');
    expect(isDarkNow()).toBe(false);
    expect(document.documentElement.getAttribute('data-theme')).toBe('light');
  });

  it('follows the system flipping while system is chosen', () => {
    const stop = installTheme();
    applyTheme('system');
    expect(document.documentElement.getAttribute('data-theme')).toBe('light');

    setSystemDark(true);

    expect(document.documentElement.getAttribute('data-theme')).toBe('dark');
    stop();
  });

  it('cycles dark, light, system', () => {
    expect(nextTheme('dark')).toBe('light');
    expect(nextTheme('light')).toBe('system');
    expect(nextTheme('system')).toBe('dark');
  });
});

describe('the account theme', () => {
  it('saves a chosen theme through the registered saver', () => {
    const saver = vi.fn<(theme: string) => void>();
    setThemeSaver(saver);

    applyTheme('light');

    expect(saver).toHaveBeenCalledWith('light');
  });

  it('adopts the account theme without saving it back', () => {
    const saver = vi.fn<(theme: string) => void>();
    const listener = vi.fn();
    setThemeSaver(saver);
    const unsubscribe = subscribeTheme(listener);

    adoptTheme('light');

    expect(readStoredTheme()).toBe('light');
    expect(document.documentElement.getAttribute('data-theme')).toBe('light');
    expect(listener).toHaveBeenCalledTimes(1);
    expect(saver).not.toHaveBeenCalled();

    adoptTheme('light');
    expect(listener).toHaveBeenCalledTimes(1);
    unsubscribe();
  });

  it('reads no stored theme in a fresh browser', () => {
    expect(readStoredTheme()).toBeNull();
    expect(readTheme()).toBe(DEFAULT_THEME);
  });

  it('repaints when another tab stores a theme', () => {
    const listener = vi.fn();
    const unsubscribe = subscribeTheme(listener);

    localStorage.setItem(THEME_STORAGE_KEY, 'light');
    window.dispatchEvent(
      new StorageEvent('storage', { key: THEME_STORAGE_KEY })
    );

    expect(document.documentElement.getAttribute('data-theme')).toBe('light');
    expect(listener).toHaveBeenCalledTimes(1);
    unsubscribe();
  });
});

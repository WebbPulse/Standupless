/**
 * The shared `@webbpulse/ui` stylesheet must load beneath the app's own
 * utilities, and its tokens must resolve to Standupless's palette, so a shared
 * component draws in the brand's colours in both themes rather than the
 * package's defaults.
 */

import { describe, expect, it } from 'vitest';
import globalStyles from '../index.css?raw';
import bridge from './ui.css?raw';

/**
 * Reads the value the bridge gives a shared token.
 *
 * @param token - The token's name without its leading dashes.
 * @returns The value, or undefined when the bridge leaves it unset.
 */
const bridged = (token: string): string | undefined =>
  new RegExp(`--${token}:\\s*([^;]+);`).exec(bridge)?.[1]?.trim();

describe('@webbpulse/ui styles', () => {
  it('loads the shared stylesheet in the components layer', () => {
    expect(globalStyles).toMatch(
      /@import '@webbpulse\/ui\/styles\.css' layer\(components\);/
    );
  });

  it('loads the token bridge after the brand tokens it reads', () => {
    const tokens = globalStyles.indexOf("@import './brand/tokens.css';");
    const ui = globalStyles.indexOf("@import './brand/ui.css';");
    expect(tokens).toBeGreaterThan(-1);
    expect(ui).toBeGreaterThan(tokens);
  });

  it.each([
    ['wp-color-primary', 'var(--accent)'],
    ['wp-color-primary-foreground', 'var(--on-accent)'],
    ['wp-color-background', 'var(--bg)'],
    ['wp-color-foreground', 'var(--text)'],
    ['wp-color-ring', 'var(--focus)'],
    ['wp-color-destructive', 'var(--danger)'],
    ['wp-font-sans', 'var(--font-sans)'],
  ])('resolves %s to the app token %s', (token, value) => {
    expect(bridged(token)).toBe(value);
  });
});

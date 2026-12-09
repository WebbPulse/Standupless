/**
 * The mobile shell lets pages run to the bottom screen edge.
 *
 * This reads the stylesheet as text, because jsdom neither applies these
 * rules nor knows a safe area inset: the body and the app shell reserve only
 * the top inset, and the bottom inset moves into the end of the outermost
 * scrollers of the marked content panel, so content scrolls under the home
 * indicator while its last row can still scroll clear of it.
 */
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

const css = readFileSync(
  join(process.cwd(), 'src/components/mobile/mobile.css'),
  'utf8'
);

/**
 * Returns the declarations of the first rule whose selector contains the
 * given text.
 *
 * @param selector - Text the rule's selector contains.
 * @returns The rule's declaration block, without its braces.
 * @throws Error when no rule matches.
 */
const ruleFor = (selector: string): string => {
  const start = css.indexOf(selector);
  if (start === -1) {
    throw new Error(`No rule for ${selector}`);
  }
  const open = css.indexOf('{', start);
  return css.slice(open + 1, css.indexOf('\n}', open));
};

describe('the mobile shell stylesheet', () => {
  it('pads the body for the top and side insets but not the bottom', () => {
    const body = ruleFor('html[data-mobile-shell] body');
    expect(body).toContain('padding-top');
    expect(body).toContain('padding-left');
    expect(body).toContain('padding-right');
    expect(body).not.toContain('padding-bottom');
    expect(body).not.toContain('safe-area-inset-bottom');
  });

  it('sizes the app shell to the screen below the status bar only', () => {
    const shell = ruleFor('html[data-mobile-shell] [data-app-shell]');
    expect(shell).toContain('safe-area-inset-top');
    expect(shell).not.toContain('safe-area-inset-bottom');
  });

  it('ends the outermost scrollers of the content panel with the bottom inset', () => {
    const start = css.indexOf('[data-safe-area-bottom]');
    expect(start).toBeGreaterThan(-1);
    const rule = css.slice(start, css.indexOf('\n}', start));
    expect(rule).toContain('::after');
    expect(rule).toContain(
      'height: var(--safe-area-inset-bottom, env(safe-area-inset-bottom, 0px))'
    );
  });
});

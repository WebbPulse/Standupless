/**
 * The rich markdown editor never focuses below 16px on a touch device.
 *
 * iOS WebKit zooms the page when the focused editable element's computed font
 * size is under 16px. The base `.rich-markdown` rule sets the editor to 14px
 * and loads after the global coarse-pointer guard in `index.css`, so the editor
 * stylesheet has to carry its own coarse-pointer rule for the editable root,
 * at a specificity the base rule cannot beat. jsdom does not evaluate media
 * queries or the cascade, so this reads the stylesheet from disk rather than
 * rendering.
 */

import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

const css = readFileSync(
  join(process.cwd(), 'src/components/editor/richMarkdown.css'),
  'utf8'
);

/** The bodies of every top-level `@media` block whose query matches. */
const mediaBodies = (query: RegExp): string[] => {
  const bodies: string[] = [];
  for (const match of css.matchAll(/@media([^{]+)\{/g)) {
    if (!query.test(match[1] ?? '')) continue;
    let depth = 1;
    let index = match.index + match[0].length;
    const start = index;
    while (depth > 0 && index < css.length) {
      if (css[index] === '{') depth += 1;
      if (css[index] === '}') depth -= 1;
      index += 1;
    }
    bodies.push(css.slice(start, index - 1));
  }
  return bodies;
};

/** The declarations of the rule with exactly this selector, if any. */
const declarationsFor = (
  body: string,
  selector: string
): string | undefined => {
  for (const match of body.matchAll(/([^{};]+)\{([^{}]*)\}/g)) {
    if ((match[1] ?? '').trim() === selector) return match[2];
  }
  return undefined;
};

describe('rich markdown editor focus zoom', () => {
  it('sets the editable root to at least 16px on coarse pointers', () => {
    const sizes = mediaBodies(/pointer:\s*coarse/)
      .map((body) =>
        declarationsFor(body, ".rich-markdown[contenteditable='true']")
      )
      .flatMap((declarations) => {
        const size = /font-size:\s*(\d+(?:\.\d+)?)px/.exec(declarations ?? '');
        return size?.[1] === undefined ? [] : [Number(size[1])];
      });

    expect(sizes.length).toBeGreaterThan(0);
    expect(Math.min(...sizes)).toBeGreaterThanOrEqual(16);
  });

  it('keeps the base editor size at text-sm outside the touch rule', () => {
    expect(declarationsFor(css, '.rich-markdown')).toMatch(/\btext-sm\b/);
  });
});

/**
 * The outline reads H1 to H3 in order, drops deeper headings and the ones
 * inside fenced code, and shows a heading's text without its Markdown.
 */

import { describe, expect, it } from 'vitest';
import { outlineOf } from './documentOutline';

describe('outlineOf', () => {
  it('lists H1 to H3 headings in order with their positions', () => {
    const markdown = '# Goal\n\nText\n\n## Plan\n\n#### Detail\n\n### Risks ##';
    expect(outlineOf(markdown)).toEqual([
      { level: 1, text: 'Goal', index: 0 },
      { level: 2, text: 'Plan', index: 1 },
      { level: 3, text: 'Risks', index: 2 },
    ]);
  });

  it('skips headings inside fenced code', () => {
    const markdown = '```sh\n# not a heading\n```\n\n## Real';
    expect(outlineOf(markdown)).toEqual([{ level: 2, text: 'Real', index: 0 }]);
  });

  it('skips headings after a shorter fence inside the code', () => {
    const markdown = '````md\n```\n# not a heading\n````\n\n## Real';
    expect(outlineOf(markdown)).toEqual([{ level: 2, text: 'Real', index: 0 }]);
  });

  it('reads a heading without its inline Markdown', () => {
    expect(
      outlineOf('## Ship **v2** with [docs](https://x.test) and `api`')
    ).toEqual([{ level: 2, text: 'Ship v2 with docs and api', index: 0 }]);
  });

  it('needs a space after the marks', () => {
    expect(outlineOf('#hashtag\n\n#')).toEqual([]);
  });
});

describe('outlineOf on very long lines', () => {
  it.each([
    ['a gap before the last word', `# a${' '.repeat(64_000)}x`],
    ['open brackets', `# ${'['.repeat(40_000)}`],
    ['links that never close', `# ${'[a]('.repeat(20_000)}`],
  ])('reads a heading with %s quickly', (_, source) => {
    const started = performance.now();
    outlineOf(source);
    expect(performance.now() - started).toBeLessThan(1_000);
  });

  it('drops closing hashes only after a space', () => {
    expect(
      outlineOf('# One ## \n# Two##\n# C # D #').map((e) => e.text)
    ).toEqual(['One', 'Two##', 'C # D']);
  });
});

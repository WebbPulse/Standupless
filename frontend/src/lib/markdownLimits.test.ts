import { describe, expect, it } from 'vitest';
import {
  exceedsMarkdownLimits,
  fullAllowance,
  spendCells,
} from './markdownLimits';

/** A table with a wide header over rows that name one cell. */
const wideTable = (
  columns: number,
  rows: number,
  { row = 'x|', prefix = '' }: { row?: string; prefix?: string } = {}
): string =>
  [
    `${'a|'.repeat(columns - 1)}a`,
    `${'-|'.repeat(columns - 1)}-`,
    ...Array.from({ length: rows }, () => row),
  ]
    .map((line) => `${prefix}${line}`)
    .join('\n');

describe('spendCells', () => {
  it('spends only what is left', () => {
    const allowance = fullAllowance();
    expect(spendCells(allowance, 9_999)).toBe(true);
    expect(spendCells(allowance, 2)).toBe(false);
    expect(spendCells(allowance, 1)).toBe(true);
  });
});

describe('exceedsMarkdownLimits', () => {
  it.each([
    ['a wide table over short rows', wideTable(300, 60)],
    [
      'many wide tables',
      Array.from({ length: 6 }, () => wideTable(100, 20)).join('\n\n'),
    ],
    ['a wide table in a quote', wideTable(300, 60, { prefix: '> ' })],
    [
      'a wide table in a list',
      `- a\n\n${wideTable(300, 60, { prefix: '  ' })}`,
    ],
    ['rows that look like numbered items', wideTable(300, 60, { row: '2. ' })],
    ['rows of escaped pipes', wideTable(300, 60, { row: '\\|'.repeat(200) })],
    ['rows of pipes in code', wideTable(300, 60, { row: '`a|b`|' })],
    ...['-|', '|-', ':-|', '|-:'].map((row): [string, string] => [
      `rows of ${row}, like a table rule`,
      wideTable(300, 60, { row }),
    ]),
    ['rows parted by a tab', wideTable(300, 60, { row: 'x|\n\t' })],
    ['rows of a form feed', wideTable(300, 60, { row: '\f' })],
    ['rows of a no-break space', wideTable(300, 60, { row: '\u00a0' })],
    [
      'a table with Windows line ends',
      wideTable(300, 60).replace(/\n/g, '\r\n'),
    ],
    ['deep bullets on one line', `${'- '.repeat(101)}x`],
    ['deep numbers on one line', `${'1. '.repeat(101)}x`],
    ['deep quotes', `${'>'.repeat(101)}x`],
    ['quotes and bullets in turn', `${'> - '.repeat(51)}x`],
    ['a deeply indented bullet', `${' '.repeat(202)}- x`],
    ['deep sections', '<details>\n'.repeat(101)],
  ])('is true for %s', (_, source) => {
    expect(exceedsMarkdownLimits(source)).toBe(true);
  });

  it.each([
    ['nothing', ''],
    ['a full table', `a|b\n-|-\n${'a|b\n'.repeat(12_000)}`],
    ['a table with some short rows', wideTable(10, 500)],
    ['separate tables that stay small', `${wideTable(50, 5)}\n\ntext`],
    ['text after a wide table', `${wideTable(300, 1)}\n\n${'x\n'.repeat(500)}`],
    ['nesting at the limit', `${'- '.repeat(100)}x`],
    ['many shallow bullets', '- a\n'.repeat(15_000)],
    ['many sections in a row', '<details>\na\n</details>\n'.repeat(2_000)],
    ['deep indent without a marker', `\`\`\`\n${' '.repeat(400)}x\n\`\`\``],
  ])('is false for %s', (_, source) => {
    expect(exceedsMarkdownLimits(source)).toBe(false);
  });

  it.each([
    ['spaces', ' '.repeat(65_000)],
    ['markers', '- '.repeat(32_000)],
    ['pipes', `a|b\n-|-\n${'|'.repeat(60_000)}`],
    ['open tags', '<'.repeat(65_000)],
    ['digits', '1'.repeat(65_000)],
    ['backslashes', `a|b\n-|-\n${'\\'.repeat(60_000)}`],
  ])('reads a full description of %s quickly', (_, source) => {
    const started = performance.now();
    exceedsMarkdownLimits(source);
    expect(performance.now() - started).toBeLessThan(500);
  });
});

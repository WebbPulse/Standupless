/**
 * How the editor reads and writes a Markdown table. Both replace Tiptap's own:
 * its reader parses a table again each time a code span in it holds a pipe,
 * and its writer pads every cell to the longest in its column, so one long
 * cell in a long table was saved many times over.
 */

import type { JSONContent, MarkdownRendererHelpers } from '@tiptap/core';
import { Table } from '@tiptap/extension-table';

/** An escaped character, or a run of backticks that may open a code span. */
const ESCAPE_OR_TICKS = /\\.|`+/g;

/** An escaped pipe, or a bare one. */
const PIPE = /\\\||\|/g;

/** An escaped character, or a bare pipe. */
const ESCAPE_OR_PIPE = /\\.|\|/g;

/** Escapes the pipes a pattern finds, leaving what is already escaped. */
const escapePipes = (text: string, pattern: RegExp): string =>
  text.replace(pattern, (found) => (found === '|' ? '\\|' : found));

/**
 * Escapes the pipes inside the code spans of one line, so the cell splitter
 * does not end a cell at them.
 *
 * @param line - A line of a table.
 * @returns The line, its length grown only by the escapes.
 */
export const escapeCodePipes = (line: string): string => {
  if (!line.includes('|') || !line.includes('`')) return line;
  const closers = new Map<number, number[]>();
  for (const run of line.matchAll(/`+/g)) {
    const starts = closers.get(run[0].length) ?? [];
    starts.push(run.index);
    closers.set(run[0].length, starts);
  }
  for (const starts of closers.values()) starts.reverse();
  let written = '';
  let done = 0;
  ESCAPE_OR_TICKS.lastIndex = 0;
  for (
    let found = ESCAPE_OR_TICKS.exec(line);
    found !== null;
    found = ESCAPE_OR_TICKS.exec(line)
  ) {
    if (found[0].startsWith('\\')) continue;
    const inside = ESCAPE_OR_TICKS.lastIndex;
    const starts = closers.get(found[0].length) ?? [];
    while ((starts.at(-1) ?? inside) < inside) starts.pop();
    const close = starts.at(-1);
    if (close === undefined) continue;
    written +=
      line.slice(done, inside) + escapePipes(line.slice(inside, close), PIPE);
    done = close;
    ESCAPE_OR_TICKS.lastIndex = close + found[0].length;
  }
  return written + line.slice(done);
};

/** One cell as a single line of Markdown. */
const writeCell = (
  cell: JSONContent,
  helpers: MarkdownRendererHelpers
): string => {
  const blocks = cell.content ?? [];
  const text =
    blocks.length > 1
      ? blocks.map((block) => helpers.renderChildren(block)).join('\n')
      : helpers.renderChildren(blocks);
  return escapePipes(
    text
      .split('\n')
      .map((line) => line.trim())
      .join('<br>')
      .replace(/\s+/g, ' ')
      .trim(),
    ESCAPE_OR_PIPE
  );
};

/** The rule under a header cell, showing how its column is aligned. */
const RULES: Readonly<Record<string, string>> = {
  left: ':---',
  right: '---:',
  center: ':---:',
};

/** The alignment a cell carries, or the empty string. */
const alignmentOf = (cell: JSONContent | undefined): string => {
  const align: unknown = cell?.attrs?.['align'];
  return typeof align === 'string' ? align : '';
};

/**
 * Writes a table with a single space around each cell, so its length follows
 * from what the cells hold.
 *
 * @param table - The table node.
 * @param helpers - The manager's helpers, which write what a cell holds.
 * @returns The table's Markdown, or nothing for a table without cells.
 */
export const writeTable = (
  table: JSONContent,
  helpers: MarkdownRendererHelpers
): string => {
  const rows = (table.content ?? []).map((row) => row.content ?? []);
  const columns = rows.reduce((most, row) => Math.max(most, row.length), 0);
  if (columns === 0) return '';
  const aligned = Array.from({ length: columns }, () => '');
  for (const row of rows) {
    row.forEach((cell, index) => {
      if (aligned[index] === '') aligned[index] = alignmentOf(cell);
    });
  }
  const line = (cells: string[]): string => `| ${cells.join(' | ')} |\n`;
  const write = (row: JSONContent[]): string =>
    line(
      aligned.map((_, index) => {
        const cell = row[index];
        return cell === undefined ? '' : writeCell(cell, helpers);
      })
    );
  const headed = rows[0]?.some((cell) => cell.type === 'tableHeader') ?? false;
  const header = headed ? write(rows[0] ?? []) : line(aligned.map(() => ''));
  const rule = line(aligned.map((align) => RULES[align] ?? '---'));
  const body = headed ? rows.slice(1) : rows;
  return `\n${header}${rule}${body.map(write).join('')}`;
};

/** The table every rich Markdown surface uses, read by marked itself. */
export const PlainTable = Table.extend({
  renderMarkdown: writeTable,
  markdownTokenizer: {
    name: 'table',
    level: 'block',
    start: () => -1,
    tokenize: () => undefined,
  },
});

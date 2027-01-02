/**
 * How much one Markdown text may ask of whoever draws it. The reader and the
 * rich editor share these limits, so a short text cannot expand into a page
 * that is slow to open in either.
 */

/** How deep quotes, lists and sections may nest before the rest reads as text. */
export const MAX_NESTING = 100;

/** How many empty cells one text's tables may be given in all. */
const MAX_FILLED_CELLS = 10_000;

/**
 * The empty cells still left to add to short table rows. Every table in a text
 * spends from the same one, so neither a wide table nor many of them can
 * multiply short rows into far more cells than the text names.
 */
export interface FillAllowance {
  cells: number;
}

/** A whole text's allowance, before any table spends from it. */
export const fullAllowance = (): FillAllowance => ({ cells: MAX_FILLED_CELLS });

/** Spends empty cells when enough are left, and answers whether it did. */
export const spendCells = (
  allowance: FillAllowance,
  cells: number
): boolean => {
  if (cells > allowance.cells) return false;
  allowance.cells -= cells;
  return true;
};

const MARKERS = /\s*(>|(?:[-*+]|\d{1,9}[.)])(?=\s|$))/gy;
const SECTION_TAG = /<(\/?)details\b/gi;
const TABLE_RULE = /^[\s>|:-]*$/;
const BLANK = /^[ >]*$/;

/** How deep a line's own quote and list markers, and its indent, could nest. */
const nestingOf = (line: string): number => {
  let markers = 0;
  let indent = 0;
  for (const match of line.matchAll(MARKERS)) {
    markers += 1;
    indent += match[0].length - (match[1] ?? '').length;
  }
  return markers + Math.floor(Math.max(0, indent - markers) / 2);
};

/** The fewest cells a table row could be read as holding. */
const fewestCells = (line: string): number => {
  if (line.includes('`')) return 1;
  const inner = line.replace(/\\./g, '').trim().replace(/^\|/, '');
  return inner.replace(/\|$/, '').split('|').length;
};

/**
 * Whether the rich editor could be asked for more than the limits by a text.
 * It reads the lines without parsing them and errs towards yes, since the
 * editor's own parser may read a line differently.
 */
export const exceedsMarkdownLimits = (source: string): boolean => {
  const allowance = fullAllowance();
  let sections = 0;
  let columns = 0;
  for (const line of source.split(/\r\n?|\n/)) {
    if (nestingOf(line) > MAX_NESTING) return true;
    for (const tag of line.matchAll(SECTION_TAG)) {
      sections = tag[1] === '/' ? Math.max(0, sections - 1) : sections + 1;
      if (sections > MAX_NESTING) return true;
    }
    if (BLANK.test(line)) {
      columns = 0;
      continue;
    }
    if (
      columns > 0 &&
      !spendCells(allowance, Math.max(0, columns - fewestCells(line)))
    ) {
      return true;
    }
    if (line.includes('|') && line.includes('-') && TABLE_RULE.test(line)) {
      columns = Math.max(columns, line.split('|').length);
    }
  }
  return false;
};

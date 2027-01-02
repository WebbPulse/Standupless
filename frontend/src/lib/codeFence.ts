/**
 * The fences around a code block in Markdown, read and written by one set of
 * rules. A fence is three or more backticks or tildes, and only a line of the
 * same character, at least as long and with nothing after it, closes the
 * block. Code that holds a fence of its own therefore needs a longer one
 * around it.
 */

/** The line that opens a code block. */
export interface OpeningFence {
  /** The whole run of backticks or tildes. */
  mark: string;
  /** The first word after the run, or the empty string. */
  language: string;
}

const OPENING = /^\s{0,3}(`{3,}|~{3,})\s*(.*)$/s;
const CLOSING = /^\s{0,3}(`{3,}|~{3,})\s*$/;

/**
 * The fence a line opens a code block with, or null. Backticks with another
 * backtick later on the line are inline code, not a fence.
 */
export const openingFence = (line: string): OpeningFence | null => {
  const match = OPENING.exec(line);
  if (match === null) return null;
  const [, mark = '', info = ''] = match;
  if (mark.startsWith('`') && info.includes('`')) return null;
  return { mark, language: info.split(/\s/, 1)[0] ?? '' };
};

/** Whether a line closes the block that a run of backticks or tildes opened. */
export const closesFence = (line: string, mark: string): boolean =>
  CLOSING.exec(line)?.[1]?.startsWith(mark) ?? false;

/**
 * Code as a fenced block. The fence is one character longer than the longest
 * run of that character in the code, and never shorter than three. It is
 * backticks unless the language holds one, which Markdown only allows after
 * tildes.
 *
 * @param code - The text of the block.
 * @param language - What to write after the opening fence.
 * @returns The block, from its opening fence to its closing one.
 */
export const fencedCode = (code: string, language: string): string => {
  const mark = language.includes('`') ? '~' : '`';
  const runs = code.match(mark === '`' ? /`+/g : /~+/g) ?? [];
  const longest = runs.reduce((most, run) => Math.max(most, run.length), 0);
  const fence = mark.repeat(Math.max(3, longest + 1));
  const body = code === '' ? '' : `${code}\n`;
  return `${fence}${language}\n${body}${fence}`;
};

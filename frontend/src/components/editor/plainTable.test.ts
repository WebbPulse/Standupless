import { Editor } from '@tiptap/core';
import { describe, expect, it } from 'vitest';
import { readMarkdown } from './markdownCodec';
import { markdownExtensions } from './markdownExtensions';
import { escapeCodePipes } from './plainTable';

/**
 * How long reading and writing the Markdown of a table of any size may take. Alone each
 * takes well under a second; the rest is room for a busy machine.
 */
const PROMPT_MS = 4_000;

/**
 * Opens and saves a text, with the block types it opened as and the time its Markdown took
 * to read and write. Building the page is left out, as it is far slower here than in a
 * browser.
 */
const openAndSave = (
  content: string
): { kinds: string[]; saved: string; took: number } => {
  const editor = new Editor({ extensions: markdownExtensions() });
  const opening = performance.now();
  const parsed = editor.markdown?.parse(content) ?? {};
  const read = performance.now() - opening;
  editor.commands.setContent(parsed);
  const saving = performance.now();
  const saved = readMarkdown(editor);
  const took = read + performance.now() - saving;
  const kinds: string[] = [];
  editor.state.doc.forEach((node) => kinds.push(node.type.name));
  editor.destroy();
  return { kinds, saved, took };
};

describe('escapeCodePipes', () => {
  it.each([
    ['a pipe in code', '`a|b` | c', '`a\\|b` | c'],
    ['a pipe already escaped', '`a\\|b` | c', '`a\\|b` | c'],
    ['code between longer marks', '``a`|b`` | c', '``a`\\|b`` | c'],
    ['a mark that never closes', '`a | b', '`a | b'],
    ['marks of different lengths', '`a | b``', '`a | b``'],
    ['an escaped mark', '\\`a | b` | c', '\\`a | b` | c'],
    ['two spans', '`a|b` | `c|d`', '`a\\|b` | `c\\|d`'],
    ['no code', 'a | b', 'a | b'],
  ])('reads %s', (_, line, escaped) => {
    expect(escapeCodePipes(line)).toBe(escaped);
  });
});

describe('a table', () => {
  it('saves with one space around each cell, however long its column is', () => {
    const text = '| a | b |\n| :--- | ---: |\n| a long cell | 1 |\n| 2 | 3 |';

    expect(openAndSave(text).saved.trim()).toBe(text);
  });

  it('keeps line breaks, pipes, code and alignment in its cells', () => {
    const text = '| a<br>b | c\\|d |\n| :---: | --- |\n| `x\\|y` |  |';

    expect(openAndSave(text).saved.trim()).toBe(text);
  });

  it('keeps a pipe in code inside its cell', () => {
    expect(openAndSave('`a|b` | c\n--|--\n1 | 2').saved.trim()).toBe(
      '| `a\\|b` | c |\n| --- | --- |\n| 1 | 2 |'
    );
  });

  it('leaves what follows it in order when a cell holds a pipe in code', () => {
    const { kinds, saved } = openAndSave(
      '`a|b` | c\n--|--\n1 | 2\n```\ninside\n```\n\nafter'
    );

    expect(kinds).toEqual(['table', 'codeBlock', 'paragraph']);
    expect(saved).toContain('```\ninside\n```\n\nafter');
  });

  it('keeps the text around a header that does not fit its rule', () => {
    const { kinds, saved } = openAndSave('a\n\n`b|c`\n-|-\nd\n\ne');

    expect(kinds).not.toContain('table');
    for (const word of ['a', '`b|c`', 'd', 'e']) expect(saved).toContain(word);
  });

  it('opens promptly with a header of code marks and pipes', () => {
    const pieces = 13_000;
    const text = `${'`|`'.repeat(pieces)}a\n${'-|'.repeat(pieces)}-`;

    const { saved, took } = openAndSave(text);

    expect(saved.trim()).toBe(text);
    expect(took).toBeLessThan(PROMPT_MS);
  });

  it('saves promptly with one long cell, without growing', () => {
    const text = `${'x'.repeat(40_000)}|y\n-|-\n${'x|y\n'.repeat(6_000)}`;

    const { kinds, saved, took } = openAndSave(text);

    expect(kinds).toEqual(['table']);
    expect(saved.length).toBeLessThan(text.length * 2);
    expect(took).toBeLessThan(PROMPT_MS);
  });
});

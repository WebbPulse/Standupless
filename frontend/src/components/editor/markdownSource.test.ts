import { Editor, type Content } from '@tiptap/core';
import { afterEach, describe, expect, it } from 'vitest';
import { readMarkdown, writeMarkdown } from './markdownCodec';
import { markdownExtensions } from './markdownExtensions';

const BYTES = 65_536;
const open: Editor[] = [];

/** An editor opened on a Markdown text, closed after the test. */
const openOn = (content: Content): Editor => {
  const editor = new Editor({
    extensions: markdownExtensions(),
    content,
    contentType: 'markdown',
  });
  open.push(editor);
  return editor;
};

afterEach(() => {
  for (const editor of open.splice(0)) editor.destroy();
});

const half = Math.floor(BYTES / 6);
const WIDE_TABLE = [
  `${'a|'.repeat(half)}a`,
  `${'-|'.repeat(half)}-`,
  ...Array.from({ length: Math.floor(half / 2) }, () => 'x|'),
].join('\n');

const HEAVY: [string, string][] = [
  ['a wide table over short rows', WIDE_TABLE],
  ['nested bullets', `${'- '.repeat(BYTES / 2 - 1)}x`],
  ['nested quotes', `${'>'.repeat(BYTES - 1)}x`],
  ['spacing the codec would tidy', `\n\n${'- '.repeat(200)}x\n\n\n\n**a** \n`],
];

describe('a text over the limits', () => {
  it.each(HEAVY)('opens %s quickly and saves it unchanged', (_, source) => {
    const started = performance.now();
    const editor = openOn(source);
    expect(performance.now() - started).toBeLessThan(1_000);
    expect(readMarkdown(editor)).toBe(source);
  });

  it.each(HEAVY)('takes %s from a later update unchanged', (_, source) => {
    const editor = openOn('before');
    writeMarkdown(editor, source);
    expect(readMarkdown(editor)).toBe(source);
  });

  it('can be edited, and keeps the rest of the text', () => {
    const source = `${'- '.repeat(200)}x`;
    const editor = openOn(source);
    editor.commands.insertContentAt(editor.state.doc.content.size - 1, '!');
    expect(readMarkdown(editor)).toBe(`${source}!`);
  });

  it('keeps its text beside other blocks', () => {
    const source = `${'- '.repeat(200)}**x**`;
    const editor = openOn(source);
    editor.commands.insertContentAt(editor.state.doc.content.size, {
      type: 'paragraph',
      content: [{ type: 'text', text: 'after' }],
    });
    expect(readMarkdown(editor)).toBe(`${source}\n\nafter`);
  });
});

it('still opens a table within the limits as a table', () => {
  const editor = openOn('a|b|c\n-|-|-\nx|');
  expect(editor.state.doc.firstChild?.type.name).toBe('table');
  expect(editor.state.doc.firstChild?.child(1).childCount).toBe(3);
});

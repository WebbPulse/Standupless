import { Editor, type JSONContent } from '@tiptap/core';
import { describe, expect, it } from 'vitest';
import { readMarkdown } from './markdownCodec';
import { markdownExtensions } from './markdownExtensions';

/** The longest description the API stores. */
const LONGEST = 65_536;

/**
 * How long reading and writing the Markdown of a text of any length may take. Alone each
 * takes well under a second, and took many before the reading was bounded.
 */
const PROMPT_MS = 4_000;

/** Repeats a piece up to the longest description. */
const fill = (piece: string): string =>
  piece.repeat(Math.floor(LONGEST / piece.length));

/**
 * Opens a text, and reports its blocks, its saved form and the time its Markdown took to
 * read and write. Building the page is left out, as it is far slower here than in a browser.
 */
const openAndSave = (
  content: string
): { kinds: Set<string>; saved: string; took: number } => {
  const editor = new Editor({ extensions: markdownExtensions() });
  const opening = performance.now();
  const parsed = editor.markdown?.parse(content) ?? {};
  const read = performance.now() - opening;
  editor.commands.setContent(parsed);
  const saving = performance.now();
  const saved = readMarkdown(editor);
  const took = read + performance.now() - saving;
  const kinds = new Set<string>();
  editor.state.doc.forEach((node) => kinds.add(node.type.name));
  editor.destroy();
  return { kinds, saved, took };
};

/** Parses a text with the editor's own reader. */
const parse = (content: string): JSONContent => {
  const editor = new Editor({ extensions: markdownExtensions() });
  const parsed = editor.markdown?.parse(content) ?? {};
  editor.destroy();
  return parsed;
};

describe('the time the editor takes over a long text', () => {
  it.each([
    ['short paragraphs', fill('a\n\n'), 'paragraph'],
    ['headings', fill('# a\n\n'), 'heading'],
    ['emphasis marks that never close', fill('*a_ '), 'markdownSource'],
    ['emphasis marks with no space', fill('*a_'), 'markdownSource'],
    ['quotes', fill('> a\n\n'), 'markdownSource'],
    ['equations', fill('$$\na\n$$\n'), 'markdownSource'],
    ['code blocks', fill('```\na\n```\n'), 'markdownSource'],
  ])('opens and saves %s promptly, keeping the text', (_, text, kind) => {
    const { kinds, saved, took } = openAndSave(text);

    expect(saved.trim()).toBe(text.trim());
    expect([...kinds][0]).toBe(kind);
    expect(took).toBeLessThan(PROMPT_MS);
  });

  it.each([
    ['quotes', '>', 'markdownSource'],
    ['rules', '---', 'table'],
    ['lists', '-', 'table'],
    ['indented code', '    a', 'markdownSource'],
  ])('opens and saves tables parted by %s promptly', (_, line, longest) => {
    const piece = `a|\`b|c\`\n-|-\n${line}\n`;
    const count = Math.floor(LONGEST / piece.length);

    for (const [tables, kind] of [
      [Math.floor(count / 2), 'table'],
      [count, longest],
    ] as const) {
      const { kinds, saved, took } = openAndSave(piece.repeat(tables));

      expect([...kinds][0]).toBe(kind);
      expect(saved.match(/b\\?\|c/g)).toHaveLength(tables);
      expect(took).toBeLessThan(PROMPT_MS);
    }
  });

  it('opens an ordinary long text formatted', () => {
    const section = [
      '## Plan\n\nA line with **bold**, *emphasis*, `code` and a [link](https://example.com).',
      'A snake_case name, 2 * 3 and a second line\nafter a break.',
      '- one\n- two\n  - three',
      '1. first\n2. second',
      '- [ ] open\n- [x] done',
      '> a quote',
      '> [!NOTE]\n> a callout',
      '| a | b |\n| --- | --- |\n| 1 | `x\\|y` |',
      '```ts\nconst a = 1;\n```',
      '$$\nx^2\n$$',
      '<details>\n<summary>More</summary>\n\ninside\n\n</details>',
    ].join('\n\n');
    const text = fill(`${section}\n\n`);

    const { kinds } = openAndSave(text);

    expect([...kinds].sort()).toEqual([
      'blockMath',
      'blockquote',
      'bulletList',
      'callout',
      'codeBlock',
      'collapsibleSection',
      'heading',
      'orderedList',
      'paragraph',
      'table',
      'taskList',
    ]);
  });

  it('starts each parse with a whole budget', () => {
    const editor = new Editor({ extensions: markdownExtensions() });
    const costly = editor.markdown?.parse(fill('*a_ '));
    const plain = editor.markdown?.parse('# a');
    editor.destroy();

    expect(costly?.content?.[0]?.type).toBe('markdownSource');
    expect(plain?.content?.[0]?.type).toBe('heading');
  });
});

describe('what ends a paragraph', () => {
  it.each([
    ['a list', 'a\n- b', ['paragraph', 'bulletList']],
    ['a task', 'a\n- [ ] b', ['paragraph', 'taskList']],
    ['an equation', 'a\n$$\nx\n$$', ['paragraph', 'blockMath']],
    ['an indented equation', 'a\n\n\t$$\nx\n$$', ['paragraph', 'blockMath']],
    [
      'an indented section',
      'a\n\n\t<details>\n<summary>b</summary>\n\nc\n\n</details>',
      ['paragraph', 'collapsibleSection'],
    ],
    ['a callout', 'a\n> [!NOTE]\n> b', ['paragraph', 'callout']],
    ['a heading', 'a\n# b\n- c', ['paragraph', 'heading', 'bulletList']],
  ])('is still %s', (_, text, kinds) => {
    expect(parse(text).content?.map((node) => node.type)).toEqual(kinds);
  });
});

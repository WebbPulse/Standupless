/**
 * Holds every form of fenced code to surviving the editor: each fence kind and
 * length, indented or not, in each block that can hold code. Saving once may
 * tidy the text, the code never changes, and saving again changes nothing.
 * The read-only view has to show the same code as the editor.
 */

import { Editor, type JSONContent } from '@tiptap/core';
import { afterAll, describe, expect, it } from 'vitest';
import { type BlockNode, parseMarkdown } from '../../lib/markdown';
import { readMarkdown, writeMarkdown } from './markdownCodec';
import { markdownExtensions } from './markdownExtensions';

const editor = new Editor({ extensions: markdownExtensions() });

afterAll(() => {
  editor.destroy();
});

/** The Markdown stored after opening a source and saving it. */
const saved = (source: string): string => {
  writeMarkdown(editor, source);
  return readMarkdown(editor);
};

/** The text of every code block under an editor node, in order. */
const editorCode = (node: JSONContent): string[] =>
  node.type === 'codeBlock'
    ? [(node.content ?? []).map((child) => child.text ?? '').join('')]
    : (node.content ?? []).flatMap(editorCode);

/** The text of every code block the editor opens a source with. */
const opened = (source: string): string[] => {
  writeMarkdown(editor, source);
  return editorCode(editor.getJSON());
};

/** The text of every code block the read-only view shows, in order. */
const shownCode = (blocks: BlockNode[]): string[] =>
  blocks.flatMap((block) => {
    if (block.type === 'code') return [block.value];
    if (block.type === 'list')
      return block.items.flatMap((item) => shownCode(item.blocks ?? []));
    return 'children' in block ? shownCode(block.children as BlockNode[]) : [];
  });

/** Every line of a text behind a prefix. */
const behind = (prefix: string, text: string): string =>
  text
    .split('\n')
    .map((line) => `${prefix}${line}`.trimEnd())
    .join('\n');

const CONTAINERS: [string, (block: string) => string][] = [
  ['the top level', (block) => `a\n\n${block}\n\nb`],
  ['a bullet', (block) => `- a\n\n${behind('  ', block)}\n- b`],
  ['a nested bullet', (block) => `- a\n  - b\n\n${behind('    ', block)}`],
  ['a task', (block) => `- [ ] a\n\n${behind('  ', block)}`],
  ['a quote', (block) => `> a\n>\n${behind('> ', block)}`],
  ['a callout', (block) => `> [!NOTE]\n> a\n>\n${behind('> ', block)}`],
  [
    'a collapsible section',
    (block) => `<details>\n<summary>s</summary>\n\n${block}\n\n</details>\n\nb`,
  ],
];

const CODES: [string, string][] = [
  ['plain code', 'x\n\n\n  y'],
  ['three backticks', '```ts\nx\n```'],
  ['four backticks', '````\n```\nx\n```\n````'],
  ['five backticks', '`````\nx\n`````'],
  ['one lone fence', 'x\n```\ny'],
  ['three tildes', '~~~\nx\n~~~'],
  ['a closing section tag', '```\n</details>\n```'],
  ['no code', ''],
];

const FENCES = ['```', '````', '``````', '~~~', '~~~~', '~~~~~~'];

/** Whether a fence can hold a code without the code closing it. */
const holds = (fence: string, code: string): boolean =>
  !code.split('\n').some((line) => line.startsWith(fence));

const SAMPLES = CONTAINERS.flatMap(([place, within]) =>
  CODES.flatMap(([name, code]) =>
    FENCES.filter((fence) => holds(fence, code)).flatMap((fence) =>
      ['', ' ', '   '].map((indent) => ({
        title: `${name} in ${fence} indented by ${String(indent.length)} in ${place}`,
        code,
        source: within(
          behind(indent, [fence, ...(code ? [code] : []), fence].join('\n'))
        ),
      }))
    )
  )
);

describe('fenced code through the editor', () => {
  it.each(SAMPLES)('keeps $title', ({ source, code }) => {
    expect(opened(source)).toEqual([code]);
    const once = saved(source);
    expect(opened(once)).toEqual([code]);
    expect(saved(once)).toBe(once);
    expect(shownCode(parseMarkdown(once))).toEqual([code]);
  });
});

describe('what the editor writes', () => {
  it('keeps three backticks when the code holds none', () => {
    expect(saved('```ts\nx\n```')).toBe('```ts\nx\n```');
  });

  it('writes a fence longer than the one in the code', () => {
    expect(saved('~~~~md\n```\nx\n```\n~~~~')).toBe(
      '````md\n```\nx\n```\n````'
    );
  });

  it('leaves links and blank lines in code that holds a fence', () => {
    const source =
      '````\n```\nx\n```\n\n\n\n[https://a.test](https://a.test)\n````';
    expect(saved(source)).toBe(source);
  });
});

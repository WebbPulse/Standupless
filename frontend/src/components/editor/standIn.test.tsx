/**
 * Holds the static Markdown shown while the editor loads to what the mounted
 * editor then draws, one block at a time, so the swap moves nothing below it.
 */

import { readFileSync } from 'node:fs';
import { render } from '@testing-library/react';
import { Editor } from '@tiptap/core';
import { afterEach, describe, expect, it } from 'vitest';
import { loadHighlighter } from '../../lib/highlight';
import Markdown from '../ui/markdown';
import { markdownExtensions } from './markdownExtensions';

let editor: Editor | null = null;

afterEach(() => {
  editor?.view.dom.parentElement?.remove();
  editor?.destroy();
  editor = null;
});

/** Mounts the real editor on a Markdown body. */
const mountEditor = (source: string): Editor => {
  editor = new Editor({
    element: document.body.appendChild(document.createElement('div')),
    extensions: markdownExtensions(),
    content: source,
    contentType: 'markdown',
    editorProps: { attributes: { class: 'rich-markdown' } },
  });
  return editor;
};

/** The elements that give a body its layout. */
const LAYOUT = 'ul, ol, li, blockquote, pre, table, tr, th, td';

/** What the editor adds around a block that takes no room in the text. */
const CONTROLS = 'label, button, select, .rich-code-bar, .rich-mermaid-preview';

/**
 * Each stretch of text with the layout elements around it, numbered in document
 * order, so two lists of one item never read the same as one list of two.
 */
const outline = (root: Element): string[] => {
  const found = [...root.querySelectorAll(LAYOUT)];
  const runs = new Map<string, string>();
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  while (walker.nextNode() !== null) {
    const parent = walker.currentNode.parentElement;
    if (parent === null || parent.closest(CONTROLS) !== null) continue;
    const path = found
      .filter((element) => element.contains(parent))
      .map(
        (element) =>
          `${element.tagName.toLowerCase()}${String(found.indexOf(element))}`
      )
      .join(' ');
    runs.set(
      path,
      (runs.get(path) ?? '') + (walker.currentNode.textContent ?? '')
    );
  }
  return [...runs].map(([path, text]) => `${path}: ${text}`);
};

const BLOCKS: [string, string][] = [
  ['a tight list', '- one\n- two'],
  ['a loose list', '- one\n\n- two\n\n- three'],
  ['a loose ordered list', '1. one\n\n2. two'],
  ['lists with different bullets', '- one\n* two'],
  ['a wrapped item', '- one\nmore\n- two'],
  ['nested lists', '1. one\n   - a\n     - b\n   - c\n2. two'],
  ['a list nested two spaces under a number', '1. one\n  - a\n2. two'],
  ['a loose nested list', '- a\n\n  - b\n\n  - c\n\n- d'],
  ['an item of two paragraphs', '- one\n\n  more\n\n- two'],
  ['code in an item', '- one\n\n  ```ts\n  a\n\n  b\n  ```\n\n- two'],
  ['tasks', '- [ ] one\n- [x] two'],
  ['loose tasks', '- [ ] one\n\n- [x] two'],
  ['nested tasks', '- [ ] one\n  - [ ] inner\n- [x] two'],
  ['tasks among plain items', '- [ ] one\n- two\n- [x] three'],
  ['a loose list in a quote', '> - a\n>\n> - b'],
  ['a table', 'Before\n\n| a | b |\n| --- | :-: |\n| 1 | `x` |\n\nAfter'],
  [
    'a table right under words',
    'Before\n| a | b |\n| - | - |\n| 1 \\| 2 | x |',
  ],
  ['code with no language', '```\nplain\n```'],
  ['code with a language', '```ts\nconst a = 1;\n```'],
];

describe('the static body against the mounted editor', () => {
  it.each(BLOCKS)('lays out %s the same', async (_, source) => {
    await loadHighlighter();
    const { container } = render(<Markdown source={source} standIn />);
    expect(outline(container)).toEqual(outline(mountEditor(source).view.dom));
  });

  it.each(['<details>', '<details open>'])(
    'starts a %s section closed in both',
    (tag) => {
      const source = `${tag}\n<summary>More</summary>\n\nHidden\n\n</details>`;
      const { container } = render(<Markdown source={source} standIn />);
      expect(container.querySelector('details')?.open).toBe(false);
      expect(
        mountEditor(source).view.dom.querySelector<HTMLElement>(
          '.rich-collapsible'
        )?.dataset['open']
      ).toBe('false');
    }
  );

  it('aligns table columns the same', () => {
    const source = '| a | b | c |\n| :- | :-: | -: |\n| 1 | 2 | 3 |';
    const { container } = render(<Markdown source={source} standIn />);
    const aligned = (root: Element): string[] =>
      [...root.querySelectorAll<HTMLElement>('th, td')].map(
        (cell) => cell.style.textAlign
      );
    const expected = ['left', 'center', 'right'];
    expect(aligned(container)).toEqual([...expected, ...expected]);
    expect(aligned(mountEditor(source).view.dom)).toEqual(aligned(container));
  });

  it('wraps code only while it stands in for the editor', () => {
    const source = '```ts\nconst a = 1;\n```';
    const pre = mountEditor(source).view.dom.querySelector('pre');
    expect(pre === null ? '' : getComputedStyle(pre).whiteSpace).toBe(
      'pre-wrap'
    );
    const wraps = '[&_pre]:whitespace-pre-wrap';
    const body = render(<Markdown source={source} standIn />);
    expect(body.container.firstElementChild?.classList).toContain(wraps);
    const comment = render(<Markdown source={source} />);
    expect(comment.container.firstElementChild?.classList).not.toContain(wraps);
  });
});

describe('the mounted editor', () => {
  it('matches every task list rule in its stylesheet', () => {
    const { dom } = mountEditor('- [x] one\n\n  more\n  - [ ] inner').view;
    const css = readFileSync('src/components/editor/richMarkdown.css', 'utf8');
    const selectors = [
      ...css.matchAll(/^(\.rich-markdown .*taskList.*) \{$/gm),
    ];
    expect(selectors.length).toBeGreaterThan(4);
    for (const [, selector = ''] of selectors) {
      expect(
        dom.parentElement?.querySelector(selector),
        selector
      ).not.toBeNull();
    }
  });

  it('adds the line below a closing list only once it is focused', () => {
    const mounted = mountEditor('- one\n- two');
    mounted.view.dispatch(mounted.state.tr.setMeta('loaded', true));
    expect(mounted.state.doc.lastChild?.type.name).toBe('bulletList');

    mounted.view.dom.dispatchEvent(new FocusEvent('focus'));
    expect(mounted.state.doc.lastChild?.type.name).toBe('paragraph');
  });
});

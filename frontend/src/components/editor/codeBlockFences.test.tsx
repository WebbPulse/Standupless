/**
 * Holds the editor to keeping every code block Markdown allows. A fence may
 * be indented by up to three spaces, and by more inside a list item, and the
 * block has to open as code and still be there once an edit elsewhere is
 * saved.
 */

import { Editor, type JSONContent } from '@tiptap/core';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterAll, describe, expect, it, vi } from 'vitest';
import { markdownExtensions } from './markdownExtensions';
import { readMarkdown, writeMarkdown } from './markdownCodec';
import { RichMarkdownEditor } from './RichMarkdownEditor';

const reader = new Editor({ extensions: markdownExtensions() });

afterAll(() => {
  reader.destroy();
});

/** A code block as the editor opened it, with the blocks it sits in. */
interface OpenedCode {
  inside: string[];
  language: unknown;
  text: string;
}

/** Every code block under a node, in order. */
const codeIn = (node: JSONContent, inside: string[] = []): OpenedCode[] =>
  node.type === 'codeBlock'
    ? [
        {
          inside,
          language: node.attrs?.['language'],
          text: (node.content ?? []).map((child) => child.text ?? '').join(''),
        },
      ]
    : (node.content ?? []).flatMap((child) =>
        codeIn(child, [...inside, node.type ?? ''])
      );

/** The code blocks the editor opens a Markdown source with. */
const opened = (source: string): OpenedCode[] => {
  writeMarkdown(reader, source);
  return codeIn(reader.getJSON());
};

/** The Markdown committed after typing at the end of a source and leaving. */
const savedAfterEdit = (source: string): string => {
  const onCommit = vi.fn((_markdown: string) => true);
  render(
    <RichMarkdownEditor
      value={source}
      editable
      ariaLabel="Description"
      onCommit={onCommit}
    />
  );
  const surface = screen.getByRole('textbox', { name: 'Description' });
  const { editor } = surface as HTMLElement & { editor: Editor };
  act(() => {
    surface.focus();
    editor.commands.insertContentAt(editor.state.doc.content.size - 1, '!');
  });
  act(() => {
    fireEvent.blur(surface);
  });
  return String(onCommit.mock.lastCall?.[0]);
};

const INDENTS = [1, 2, 3].map((count): [number, string] => [
  count,
  ' '.repeat(count),
]);

describe('a fence indented at the top level', () => {
  it.each(INDENTS)('opens as code with %i spaces', (_count, indent) => {
    const source = `b\n\n${indent}\`\`\`\n${indent}q\n${indent}\`\`\`\n\nc`;
    expect(opened(source)).toEqual([
      { inside: ['doc'], language: null, text: 'q' },
    ]);
  });

  it.each(INDENTS)(
    'keeps its code when an edit elsewhere is saved, with %i spaces',
    (_count, indent) => {
      const source = `b\n\n${indent}\`\`\`\n${indent}q\n${indent}\`\`\`\n\nc`;
      expect(savedAfterEdit(source)).toBe('b\n\n```\nq\n```\n\nc!');
    }
  );

  it('keeps its language', () => {
    expect(opened('  ```ts\n  q\n  ```')).toEqual([
      { inside: ['doc'], language: 'ts', text: 'q' },
    ]);
  });

  it('opens as code when written with tildes', () => {
    expect(opened('  ~~~ts\n  q\n  ~~~')).toEqual([
      { inside: ['doc'], language: 'ts', text: 'q' },
    ]);
  });

  it('keeps the indentation the code has beyond the fence', () => {
    expect(opened('  ```\n  if a:\n    b\n  ```')[0]?.text).toBe('if a:\n  b');
  });
});

describe('a fence indented inside a list item', () => {
  it.each(INDENTS)(
    'opens as code %i spaces past the text',
    (_count, indent) => {
      const pad = `  ${indent}`;
      const source = `- a\n\n${pad}\`\`\`\n${pad}q\n${pad}\`\`\``;
      expect(opened(source)).toEqual([
        {
          inside: ['doc', 'bulletList', 'listItem'],
          language: null,
          text: 'q',
        },
      ]);
    }
  );

  it('opens as code in a nested list', () => {
    expect(opened('- a\n  - b\n\n     ```js\n     q\n     ```')).toEqual([
      {
        inside: ['doc', 'bulletList', 'listItem', 'bulletList', 'listItem'],
        language: 'js',
        text: 'q',
      },
    ]);
  });

  it('keeps its code when an edit elsewhere is saved', () => {
    expect(savedAfterEdit('- a\n\n   ```\n   q\n   ```\n\nc')).toBe(
      '- a\n  ```\n  q\n  ```\n\nc!'
    );
  });
});

describe('a fence indented inside another block', () => {
  it.each([
    ['a quote', '> a\n>\n>   ```\n>   q\n>   ```'],
    ['a callout', '> [!NOTE]\n> a\n>\n>   ```\n>   q\n>   ```'],
    [
      'a collapsible section',
      '<details>\n<summary>s</summary>\n\n  ```\n  q\n  ```\n\n</details>',
    ],
    ['a task', '- [ ] a\n\n   ```\n   q\n   ```'],
  ])('opens as code in %s', (_name, source) => {
    expect(opened(source).map((code) => code.text)).toEqual(['q']);
  });
});

describe('text indented by four spaces', () => {
  it('stays an indented code block that shows its fence', () => {
    expect(opened('b\n\n    ```\n    q\n    ```\n\nc')).toEqual([
      { inside: ['doc'], language: null, text: '```\nq\n```' },
    ]);
  });
});

describe('a saved code block', () => {
  it('reads back the same the second time', () => {
    writeMarkdown(reader, '- a\n\n   ```\n   q\n   ```\n\nc');
    const once = readMarkdown(reader);
    writeMarkdown(reader, once);
    expect(readMarkdown(reader)).toBe(once);
  });
});

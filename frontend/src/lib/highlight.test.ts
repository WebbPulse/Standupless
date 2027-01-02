/** Covers that a snippet never loses its text to the highlighter. */

import { describe, expect, it } from 'vitest';
import {
  highlightCode,
  loadHighlighter,
  type HighlightNode,
} from './highlight';

/** The text a run of highlighted nodes reads as. */
const textOf = (nodes: HighlightNode[]): string =>
  nodes
    .map((node) => (node.type === 'text' ? node.value : textOf(node.children)))
    .join('');

describe('highlightCode', () => {
  it.each(['plain', 'foo bar', 'npm run build', 'const a = 1;'])(
    'keeps the text of %j when the fence names no language',
    async (code) => {
      const highlighter = await loadHighlighter();
      expect(textOf(highlightCode(highlighter, '', code))).toBe(code);
      expect(textOf(highlightCode(highlighter, 'nope', code))).toBe(code);
    }
  );
});

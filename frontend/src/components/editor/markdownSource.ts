/**
 * The block that shows a text as the Markdown it is stored as. A text that
 * could expand past the limits in `lib/markdownLimits.ts` opens this way, so
 * the page stays responsive and saving writes back exactly what was read.
 */

import { Node, type JSONContent } from '@tiptap/core';
import type { Node as ProseMirrorNode } from '@tiptap/pm/model';
import { exceedsMarkdownLimits } from '../../lib/markdownLimits';

const NAME = 'markdownSource';

/** A block holding Markdown as plain text, written back as it stands. */
export const MarkdownSource = Node.create({
  name: NAME,
  group: 'block',
  content: 'text*',
  marks: '',
  code: true,
  defining: true,
  parseHTML: () => [
    {
      tag: 'pre[data-markdown-source]',
      preserveWhitespace: 'full',
      priority: 100,
    },
  ],
  renderHTML: () => ['pre', { 'data-markdown-source': '' }, 0],
  renderMarkdown: (node) =>
    (node.content ?? []).map((child) => child.text ?? '').join(''),
});

/** A document showing a text as its source, or null when it can be parsed. */
export const sourceDocument = (markdown: string): JSONContent | null =>
  exceedsMarkdownLimits(markdown)
    ? {
        type: 'doc',
        content: [{ type: NAME, content: [{ type: 'text', text: markdown }] }],
      }
    : null;

/** The text of a document that holds only a source block, or null. */
export const soleSource = (doc: ProseMirrorNode): string | null => {
  const first = doc.firstChild;
  if (first?.type.name !== NAME) return null;
  const isAlone = doc.content.size === first.nodeSize;
  const onlyPadded = doc.childCount === 2 && doc.lastChild?.content.size === 0;
  return isAlone || onlyPadded ? first.textContent : null;
};

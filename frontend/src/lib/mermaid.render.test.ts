/**
 * Holds the installed renderer and its plugins to what diagrams rely on:
 * equations are typeset, the hand-drawn look is sketched, and a label cannot
 * carry HTML or a script link into the page.
 */

import { describe, expect, it } from 'vitest';
import { renderMermaid } from './mermaid';

/** Draws a diagram and answers with its SVG, failing when it does not draw. */
const draw = async (source: string): Promise<string> => {
  const result = await renderMermaid(source, false);
  if (!result.ok) throw new Error(result.error);
  return result.svg;
};

describe('the installed renderer', () => {
  it('typesets an equation in a label', async () => {
    const svg = await draw('graph TD\n  A["$$x^2$$"] --> B');
    expect(svg).not.toContain('$$');
  });

  it('sketches a diagram that asks for the hand-drawn look', async () => {
    const plain = await draw('graph TD\n  A --> B');
    const sketched = await draw(
      '---\nconfig:\n  look: handDrawn\n---\ngraph TD\n  A --> B'
    );
    const paths = (svg: string): number => svg.split('<path').length;
    expect(paths(sketched)).toBeGreaterThan(paths(plain));
  });

  it('keeps HTML and script links in a diagram out of the page', async () => {
    const holder = document.createElement('div');
    holder.innerHTML = await draw(
      [
        'graph TD',
        `  A["<img src=x onerror=alert(1)><a href='javascript:alert(1)'>x</a>"] --> B`,
        '  click B "javascript:alert(1)"',
      ].join('\n')
    );
    expect(holder.querySelector('img, script, foreignObject')).toBeNull();
    expect(holder.querySelector('a[href^="javascript"]')).toBeNull();
  });
});

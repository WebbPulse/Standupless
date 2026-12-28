/**
 * The Figma link parser: https figma.com file, design, prototype and board
 * links parse to the file key and frame, the embed address is Figma's public
 * one built from the canonical link alone, and anything else stays a link.
 * The static renderer reads a bare Figma link alone in its paragraph as an
 * embed.
 */

import { describe, expect, it } from 'vitest';
import { parseFigmaLink } from './figmaEmbeds';
import { parseMarkdown } from './markdown';
import { parseVideoEmbed, VIDEO_EMBED_ORIGINS } from './videoEmbeds';

const KEY = 'aBcDeFgHiJkLmNoPqRsTuV';

/** Figma's public embed address for a canonical link. */
const embedOf = (canonical: string): string =>
  `https://www.figma.com/embed?embed_host=standupless&url=${encodeURIComponent(canonical)}`;

describe('parseFigmaLink', () => {
  it.each([
    {
      label: 'a design link with a frame',
      link: `https://www.figma.com/design/${KEY}/My-File?node-id=12-34&t=abc-0`,
      canonicalUrl: `https://www.figma.com/design/${KEY}?node-id=12-34`,
      nodeId: '12-34',
    },
    {
      label: 'a file link with an encoded frame',
      link: `https://www.figma.com/file/${KEY}/Old-File?node-id=12%3A34`,
      canonicalUrl: `https://www.figma.com/file/${KEY}?node-id=12-34`,
      nodeId: '12-34',
    },
    {
      label: 'a prototype link on the bare domain',
      link: `https://figma.com/proto/${KEY}/Flow?node-id=1-2&scaling=min-zoom`,
      canonicalUrl: `https://www.figma.com/proto/${KEY}?node-id=1-2`,
      nodeId: '1-2',
    },
    {
      label: 'a board link',
      link: `https://www.figma.com/board/${KEY}/Jam`,
      canonicalUrl: `https://www.figma.com/board/${KEY}`,
      nodeId: null,
    },
    {
      label: 'a design link with no file name',
      link: `https://www.figma.com/design/${KEY}`,
      canonicalUrl: `https://www.figma.com/design/${KEY}`,
      nodeId: null,
    },
  ])('reads $label', ({ link, canonicalUrl, nodeId }) => {
    expect(parseFigmaLink(new URL(link))).toEqual({
      id: KEY,
      kind: expect.any(String) as string,
      nodeId,
      canonicalUrl,
      embedUrl: embedOf(canonicalUrl),
    });
  });

  it('drops an odd node-id to the whole file', () => {
    const found = parseFigmaLink(
      new URL(`https://www.figma.com/design/${KEY}/x?node-id=1-2"onload=x`)
    );
    expect(found?.nodeId).toBeNull();
    expect(found?.canonicalUrl).toBe(`https://www.figma.com/design/${KEY}`);
  });

  it.each([
    { label: 'an http address', link: `http://www.figma.com/design/${KEY}/x` },
    {
      label: 'a lookalike domain suffix',
      link: `https://figma.com.evil.example/design/${KEY}/x`,
    },
    {
      label: 'a lookalike domain prefix',
      link: `https://evilfigma.com/design/${KEY}/x`,
    },
    {
      label: 'another Figma subdomain',
      link: `https://help.figma.com/design/${KEY}/x`,
    },
    {
      label: 'a community file',
      link: `https://www.figma.com/community/file/${KEY}`,
    },
    {
      label: 'the recent files page',
      link: `https://www.figma.com/files/recent`,
    },
    { label: 'a short file key', link: `https://www.figma.com/design/short/x` },
    {
      label: 'a file key holding markup',
      link: `https://www.figma.com/design/${KEY.slice(0, 5)}<script>/x`,
    },
    {
      label: 'a design address with no key',
      link: 'https://www.figma.com/design',
    },
    {
      label: 'an address with user info',
      link: `https://user:pass@www.figma.com/design/${KEY}/x`,
    },
    {
      label: 'an address with a port',
      link: `https://www.figma.com:8443/design/${KEY}/x`,
    },
  ])('leaves $label a link', ({ link }) => {
    expect(parseFigmaLink(new URL(link))).toBeNull();
  });
});

describe('Figma links as embeds', () => {
  const url = `https://www.figma.com/design/${KEY}/My-File?node-id=12-34`;

  it('parses as a figma embed keeping the link as written', () => {
    expect(parseVideoEmbed(url)).toEqual({
      provider: 'figma',
      id: KEY,
      url,
      embedUrl: embedOf(`https://www.figma.com/design/${KEY}?node-id=12-34`),
    });
  });

  it('allows the Figma origin in frame-src and no wider host', () => {
    expect(VIDEO_EMBED_ORIGINS).toContain('https://www.figma.com');
    expect(VIDEO_EMBED_ORIGINS.some((origin) => origin.includes('*'))).toBe(
      false
    );
  });

  it('reads a bare Figma link alone in its paragraph as an embed', () => {
    const blocks = parseMarkdown(`intro\n\n${url}\n\noutro`);
    expect(blocks.map((block) => block.type)).toEqual([
      'paragraph',
      'embed',
      'paragraph',
    ]);
  });

  it('leaves a Figma link in running text, a list or brackets a link', () => {
    for (const source of [`see ${url}`, `- ${url}`, `[${url}](${url})`]) {
      expect(
        parseMarkdown(source).some((block) => block.type === 'embed')
      ).toBe(false);
    }
  });
});

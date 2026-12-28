/**
 * The video link parser: each provider's published link shapes parse to the
 * video id, the player address is rebuilt from that id alone, and anything
 * else, lookalike hosts and odd ids included, stays a plain link. The static
 * renderer reads a bare video link alone in its paragraph as an embed.
 */

import { describe, expect, it } from 'vitest';
import { parseMarkdown } from './markdown';
import { parseVideoEmbed, videoEmbedOfLine } from './videoEmbeds';

const LOOM_ID = '0123456789abcdef0123456789abcdef';

describe('parseVideoEmbed', () => {
  it.each([
    {
      label: 'a YouTube watch link',
      url: 'https://www.youtube.com/watch?v=dQw4w9WgXcQ',
      provider: 'youtube',
      embedUrl: 'https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ',
    },
    {
      label: 'a YouTube link with a playlist and start time',
      url: 'https://youtube.com/watch?v=dQw4w9WgXcQ&list=PL1&t=1m30s',
      provider: 'youtube',
      embedUrl: 'https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ?start=90',
    },
    {
      label: 'a short YouTube link with a start time',
      url: 'https://youtu.be/dQw4w9WgXcQ?t=42',
      provider: 'youtube',
      embedUrl: 'https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ?start=42',
    },
    {
      label: 'a YouTube Shorts link',
      url: 'https://www.youtube.com/shorts/dQw4w9WgXcQ',
      provider: 'youtube',
      embedUrl: 'https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ',
    },
    {
      label: 'a mobile YouTube link',
      url: 'https://m.youtube.com/watch?v=dQw4w9WgXcQ',
      provider: 'youtube',
      embedUrl: 'https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ',
    },
    {
      label: 'a Loom link',
      url: `https://www.loom.com/share/${LOOM_ID}?sid=abc`,
      provider: 'loom',
      embedUrl: `https://www.loom.com/embed/${LOOM_ID}`,
    },
    {
      label: 'a Vimeo link',
      url: 'https://vimeo.com/76979871',
      provider: 'vimeo',
      embedUrl: 'https://player.vimeo.com/video/76979871',
    },
    {
      label: 'an unlisted Vimeo link',
      url: 'https://vimeo.com/76979871/abcdef1234',
      provider: 'vimeo',
      embedUrl: 'https://player.vimeo.com/video/76979871?h=abcdef1234',
    },
    {
      label: 'a Vimeo player link',
      url: 'https://player.vimeo.com/video/76979871?h=abcdef1234&autoplay=1',
      provider: 'vimeo',
      embedUrl: 'https://player.vimeo.com/video/76979871?h=abcdef1234',
    },
    {
      label: 'a Descript link',
      url: 'https://share.descript.com/view/AbC123xYz',
      provider: 'descript',
      embedUrl: 'https://share.descript.com/embed/AbC123xYz',
    },
  ])('reads $label', ({ url, provider, embedUrl }) => {
    expect(parseVideoEmbed(url)).toMatchObject({ provider, embedUrl, url });
  });

  it.each([
    { label: 'another site', url: 'https://example.com/watch?v=dQw4w9WgXcQ' },
    {
      label: 'a lookalike domain suffix',
      url: 'https://youtube.com.evil.example/watch?v=dQw4w9WgXcQ',
    },
    {
      label: 'a lookalike domain prefix',
      url: 'https://evilyoutube.com/watch?v=dQw4w9WgXcQ',
    },
    {
      label: 'a short YouTube id',
      url: 'https://www.youtube.com/watch?v=short',
    },
    {
      label: 'a YouTube id holding an attribute',
      url: 'https://www.youtube.com/watch?v=dQw4w9WgXcQ"onload=x',
    },
    {
      label: 'a YouTube channel',
      url: 'https://www.youtube.com/channel/UC123',
    },
    {
      label: 'an address with user info',
      url: 'https://user:pass@www.youtube.com/watch?v=dQw4w9WgXcQ',
    },
    {
      label: 'an address with a port',
      url: 'https://www.youtube.com:8443/watch?v=dQw4w9WgXcQ',
    },
    {
      label: 'a javascript address',
      url: 'javascript:alert(1)//youtube.com/watch?v=dQw4w9WgXcQ',
    },
    {
      label: 'an odd Loom id',
      url: 'https://www.loom.com/share/not-a-loom-id',
    },
    {
      label: 'a Vimeo channel',
      url: 'https://vimeo.com/channels/staff/76979871',
    },
    {
      label: 'a Vimeo hash holding markup',
      url: 'https://vimeo.com/76979871/<script>',
    },
    {
      label: 'a Descript path that climbs',
      url: 'https://share.descript.com/view/../../x',
    },
    {
      label: 'a Descript link on the bare domain',
      url: 'https://descript.com/view/AbC123xYz',
    },
    {
      label: 'a link after other text',
      url: 'see https://youtu.be/dQw4w9WgXcQ',
    },
    { label: 'an empty string', url: '' },
  ])('leaves $label a link', ({ url }) => {
    expect(parseVideoEmbed(url)).toBeNull();
  });

  it('keeps a start time to whole seconds', () => {
    expect(
      parseVideoEmbed('https://youtu.be/dQw4w9WgXcQ?t=abc')?.embedUrl
    ).toBe('https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ');
  });
});

describe('videoEmbedOfLine', () => {
  it('reads a bare link with surrounding spaces', () => {
    expect(videoEmbedOfLine('  https://youtu.be/dQw4w9WgXcQ  ')?.id).toBe(
      'dQw4w9WgXcQ'
    );
  });

  it('leaves a bracketed link alone', () => {
    const url = 'https://youtu.be/dQw4w9WgXcQ';
    expect(videoEmbedOfLine(`[${url}](${url})`)).toBeNull();
  });
});

describe('video embeds in the static renderer', () => {
  const url = 'https://youtu.be/dQw4w9WgXcQ';

  it('reads a bare video link alone in its paragraph as an embed', () => {
    const blocks = parseMarkdown(`intro\n\n${url}\n\noutro`);
    expect(blocks.map((block) => block.type)).toEqual([
      'paragraph',
      'embed',
      'paragraph',
    ]);
  });

  it('reads one inside a quote', () => {
    const [quote] = parseMarkdown(`> ${url}`);
    expect(quote?.type).toBe('quote');
    if (quote?.type !== 'quote') return;
    expect(quote.children[0]?.type).toBe('embed');
  });

  it('leaves a video link in running text, a list or brackets a link', () => {
    for (const source of [
      `see ${url}`,
      `line one\n${url}`,
      `${url}\nline two`,
      `- ${url}`,
      `[${url}](${url})`,
    ]) {
      expect(
        parseMarkdown(source).some((block) => block.type === 'embed')
      ).toBe(false);
    }
  });
});

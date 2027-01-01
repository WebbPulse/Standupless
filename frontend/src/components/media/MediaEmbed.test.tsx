/**
 * How an embed spends the workspace's monthly downloads: a loaded one is never
 * fetched again because the page read its tokens again, a video waits to be
 * played, and a used up month is explained where the image would have been.
 */

import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { MediaContext, type MediaContextValue } from '../../lib/mediaContext';
import { AttachmentLink, MediaEmbed } from './MediaEmbed';

const SRC = '/api/workspaces/ws-1/attachments/att-1/content?issue_id=issue-1';
const UNTIL = '2027-02-01T12:00:00Z';

/** A page's media context holding one token. */
const media = (
  token: string,
  over: Partial<MediaContextValue> = {}
): MediaContextValue => ({
  tokens: { 'att-1': token },
  refresh: vi.fn(),
  blockedUntil: null,
  ...over,
});

/** One image under a media context. */
const image = (value: MediaContextValue) => (
  <MediaContext.Provider value={value}>
    <MediaEmbed kind="image" src={SRC} alt="Shot" />
  </MediaContext.Provider>
);

describe('an embedded image', () => {
  it('keeps the URL it loaded when the tokens are read again', () => {
    const { rerender } = render(image(media('token-1')));
    const shown = screen.getByRole('img', { name: 'Shot' });
    const first = shown.getAttribute('src');
    expect(first).toContain('token-1');
    fireEvent.load(shown);

    rerender(image(media('token-2')));

    expect(screen.getByRole('img', { name: 'Shot' })).toHaveAttribute(
      'src',
      first
    );
  });

  it('takes the new URL when it had not loaded, or when its own fails', () => {
    const { rerender } = render(image(media('token-1')));
    rerender(image(media('token-2')));
    const shown = screen.getByRole('img', { name: 'Shot' });
    expect(shown.getAttribute('src')).toContain('token-2');

    fireEvent.load(shown);
    rerender(image(media('token-3')));
    fireEvent.error(screen.getByRole('img', { name: 'Shot' }));

    expect(
      screen.getByRole('img', { name: 'Shot' }).getAttribute('src')
    ).toContain('token-3');
  });

  it('asks why it failed, then says when files open again', () => {
    const before = media('token-1');
    const { rerender } = render(image(before));
    fireEvent.error(screen.getByRole('img', { name: 'Shot' }));
    expect(before.refresh).toHaveBeenCalledTimes(1);
    expect(screen.getByText('Image unavailable')).toBeInTheDocument();

    rerender(image(media('token-1', { blockedUntil: UNTIL })));

    expect(
      screen.getByText(
        /^Monthly download limit reached\. Files open again on .+\.$/
      )
    ).toBeInTheDocument();
  });

  it('is still tried while blocked, since the browser may hold it', () => {
    const value = media('token-1', { blockedUntil: UNTIL });
    render(image(value));
    const shown = screen.getByRole('img', { name: 'Shot' });
    expect(shown.getAttribute('src')).toContain('token-1');

    fireEvent.error(shown);

    expect(value.refresh).not.toHaveBeenCalled();
    expect(screen.getByText(/download limit reached/)).toBeInTheDocument();
  });
});

describe('other files', () => {
  it('fetches nothing for a video until it is played', () => {
    render(
      <MediaContext.Provider value={media('token-1')}>
        <MediaEmbed kind="video" src={SRC} alt="Clip" />
      </MediaContext.Provider>
    );
    expect(screen.getByLabelText('Clip')).toHaveAttribute('preload', 'none');
  });

  it('links a file, and only names it while downloads are used up', () => {
    const link = (value: MediaContextValue) => (
      <MediaContext.Provider value={value}>
        <AttachmentLink href={SRC}>spec.pdf</AttachmentLink>
      </MediaContext.Provider>
    );
    const { rerender } = render(link(media('token-1')));
    expect(screen.getByRole('link', { name: 'spec.pdf' })).toBeInTheDocument();

    rerender(link(media('token-1', { blockedUntil: UNTIL })));

    expect(screen.queryByRole('link')).not.toBeInTheDocument();
    expect(screen.getByText('spec.pdf')).toBeInTheDocument();
    expect(screen.getByText(/download limit reached/)).toBeInTheDocument();
  });
});

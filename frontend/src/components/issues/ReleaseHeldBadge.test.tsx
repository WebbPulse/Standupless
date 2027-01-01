/**
 * The release hold badge: named with its release while the hold stands, and
 * nothing at all without one or on a row read before the hold was stored.
 */

import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import ReleaseHeldBadge from './ReleaseHeldBadge';

describe('ReleaseHeldBadge', () => {
  it('names the release that shipped the work', () => {
    render(
      <ReleaseHeldBadge
        issue={{
          release_held_at: '2026-12-28T12:00:00Z',
          release_held_by: 'acme/app#90',
        }}
      />
    );

    const badge = screen
      .getByText('Released, held open')
      .closest('span[title]');
    expect(badge?.getAttribute('title')).toMatch(
      /^Every linked pull request was released in acme\/app#90 on /
    );
  });

  it.each([{}, { release_held_at: null, release_held_by: null }])(
    'draws nothing without a hold',
    (issue) => {
      const { container } = render(<ReleaseHeldBadge issue={issue} />);
      expect(container).toBeEmptyDOMElement();
    }
  );
});

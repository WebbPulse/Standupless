/**
 * A board card's parent line is capped at the card's width, so a long parent
 * title truncates inside the card while its key, its count and its full title
 * on hover stay.
 */

import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it } from 'vitest';
import { CardParentRef } from './SubIssueCues';

const LONG_TITLE =
  'Move the remaining routes onto the shared Lambda API package and retire the old handler';

/** Mounts a card's parent line for a parent with a long title. */
const renderRef = (): HTMLElement => {
  render(
    <MemoryRouter>
      <div className="flex w-48 flex-col">
        <CardParentRef
          slug="mine"
          parent={{
            id: 'iss-parent',
            key: 'STUP-1059',
            title: LONG_TITLE,
            progress: { total: 17, completed: 1 },
          }}
        />
      </div>
    </MemoryRouter>
  );
  return screen.getByRole('link', {
    name: `Parent issue STUP-1059 ${LONG_TITLE}`,
  });
};

describe('CardParentRef', () => {
  it('is capped at the card width so the title can shrink', () => {
    const line = renderRef();
    expect(line).toHaveClass('max-w-full', 'min-w-0');
  });

  it('truncates the title and keeps the key and count whole', () => {
    renderRef();
    expect(screen.getByText(LONG_TITLE)).toHaveClass('min-w-0', 'truncate');
    expect(screen.getByText('STUP-1059')).toHaveClass('shrink-0');
    expect(screen.getByText(/1\/17/)).toHaveClass('shrink-0');
  });

  it('shows the full parent title on hover', () => {
    const line = renderRef();
    expect(line).toHaveAttribute('title', `STUP-1059 ${LONG_TITLE}`);
  });
});

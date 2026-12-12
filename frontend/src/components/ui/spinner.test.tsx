/**
 * The page spinner announces one polite status named by its label, drawn by
 * the shared `@webbpulse/ui` Spinner, and defaults the name to "Loading".
 */

import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import Spinner from './spinner';

describe('Spinner', () => {
  it('announces a single status named Loading by default', () => {
    render(<Spinner />);

    const status = screen.getByRole('status');
    expect(status).toHaveAttribute('aria-live', 'polite');
    expect(status).toHaveTextContent('Loading');
    expect(screen.getAllByRole('status')).toHaveLength(1);
  });

  it('names the status with the label it is given', () => {
    render(<Spinner label="Loading team" />);

    expect(screen.getByRole('status')).toHaveTextContent('Loading team');
  });
});

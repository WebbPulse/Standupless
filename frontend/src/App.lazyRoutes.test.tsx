/**
 * Deep links to pages that load on demand: the route renders the page spinner,
 * then the page, with no navigation in between.
 */

import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';
import type { AuthContextType } from './contexts/AuthContextDefinition';
import App from './App';

vi.mock('./hooks/useAuth', () => ({
  useAuth: (): AuthContextType => ({
    isAuthenticated: false,
    isLoading: false,
    isBusy: false,
    user: null,
    login: vi.fn(),
    logout: vi.fn(() => Promise.resolve()),
    checkAuthStatus: vi.fn(() => Promise.resolve()),
  }),
}));

describe('lazy route deep links', () => {
  it('opens a lazy page from a deep link after its chunk loads', async () => {
    render(
      <MemoryRouter initialEntries={['/account-deleted']}>
        <App />
      </MemoryRouter>
    );

    expect(screen.getByRole('status', { name: 'Loading' })).toBeInTheDocument();
    expect(
      screen.queryByRole('heading', { name: 'Your account was deleted' })
    ).toBeNull();
    expect(
      await screen.findByRole('heading', { name: 'Your account was deleted' })
    ).toBeInTheDocument();
  });
});

/**
 * The public frame carries the site's bar and footer in a browser, and only
 * the wordmark inside the desktop or mobile app.
 */

import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { noteAppSheet } from '../../lib/purchases';
import PublicShell from './PublicShell';
import { sellingContent, leaveMobileApp } from '../../lib/mobileAppTesting';

vi.mock('../../hooks/useAuth', () => ({
  useAuth: () => ({
    isAuthenticated: false,
    isLoading: false,
    isBusy: false,
    user: null,
  }),
}));

/** Mounts the frame around a placeholder page. */
const renderShell = () =>
  render(
    <MemoryRouter>
      <PublicShell>
        <p>page body</p>
      </PublicShell>
    </MemoryRouter>
  );

afterEach(() => {
  delete (window as { standuplessDesktop?: unknown }).standuplessDesktop;
});

afterEach(() => {
  leaveMobileApp();
});

describe('PublicShell', () => {
  it('carries the section links and the footer in a browser', () => {
    renderShell();
    expect(
      screen.getByRole('navigation', { name: 'Product' })
    ).toBeInTheDocument();
    expect(screen.getByRole('contentinfo')).toBeInTheDocument();
  });

  it('links to pricing on the web but not in a sheet the mobile app opened', () => {
    const web = renderShell();
    expect(screen.getAllByRole('link', { name: 'Pricing' })).toHaveLength(2);
    web.unmount();
    window.history.replaceState(null, '', '/terms?in-app=1');
    noteAppSheet();
    const { container } = renderShell();
    expect(screen.getByRole('contentinfo')).toBeInTheDocument();
    expect(sellingContent(container)).toEqual([]);
  });

  it('drops the marketing links and the footer in the desktop app', () => {
    (window as { standuplessDesktop?: unknown }).standuplessDesktop = {
      platform: 'darwin',
      setBadgeCount: vi.fn(),
    };
    renderShell();
    expect(screen.getByText('page body')).toBeInTheDocument();
    expect(screen.queryByRole('navigation')).not.toBeInTheDocument();
    expect(screen.queryByRole('contentinfo')).not.toBeInTheDocument();
    expect(screen.queryByText('Pricing')).not.toBeInTheDocument();
  });
});

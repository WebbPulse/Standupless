/**
 * The pricing page shows every plan with both billing intervals in the markup,
 * sends every plan to sign up, links the refund policy
 * and keeps to the copy rules.
 */

import { render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { AuthContextType } from '../../contexts/AuthContextDefinition';
import Pricing, { PRICING_TITLE, pricingDescription } from './Pricing';

const useAuthMock = vi.fn<() => AuthContextType>();

vi.mock('../../hooks/useAuth', () => ({
  useAuth: () => useAuthMock(),
}));

/** Mounts the page inside a router, as a visitor with no session. */
const renderPage = (proOnSale = false) =>
  render(
    <MemoryRouter>
      <Pricing proOnSale={proOnSale} />
    </MemoryRouter>
  );

/** The card for one plan, found by its heading. */
const card = (name: string): HTMLElement =>
  screen.getByRole('listitem', { name });

beforeEach(() => {
  useAuthMock.mockReset();
  useAuthMock.mockReturnValue({
    isAuthenticated: false,
    isLoading: false,
    isBusy: false,
    user: null,
    login: vi.fn(),
    logout: vi.fn(() => Promise.resolve()),
    checkAuthStatus: vi.fn(() => Promise.resolve()),
  });
});

describe('Pricing', () => {
  it('prints the annual and monthly price of every plan', () => {
    renderPage();

    expect(within(card('Free')).getByText('$0')).toBeInTheDocument();
    expect(within(card('Standard')).getByText('$6')).toBeInTheDocument();
    expect(
      within(card('Standard')).getByText('or $8 per seat billed monthly')
    ).toBeInTheDocument();
    expect(within(card('Business')).getByText('$10')).toBeInTheDocument();
    expect(
      within(card('Business')).getByText('or $12 per seat billed monthly')
    ).toBeInTheDocument();
    expect(document.title).toBe(PRICING_TITLE);
  });

  it('sends every plan to sign up with no plan marked as coming soon', () => {
    renderPage();

    expect(
      within(card('Free')).getByRole('link', { name: 'Get started' })
    ).toHaveAttribute('href', '/register');
    expect(
      within(card('Standard')).getByRole('link', { name: 'Get started' })
    ).toHaveAttribute('href', '/register');
    expect(
      within(card('Business')).getByRole('link', { name: 'Get started' })
    ).toHaveAttribute('href', '/register');
    expect(within(card('Business')).queryByText('Coming soon')).toBeNull();
  });

  it('answers the cancellation question with a link to the refund policy', () => {
    const { container } = renderPage();

    expect(
      screen.getByRole('link', { name: 'cancellation and refund policy' })
    ).toHaveAttribute('href', '/refunds');
    expect(container.textContent).not.toContain(String.fromCharCode(0x2014));
    expect(container.textContent).not.toMatch(/developer/i);
  });
});

describe('Pricing before Pro is on sale', () => {
  it('does not mention Pro', () => {
    const { container } = renderPage(false);

    expect(screen.queryByRole('listitem', { name: 'Pro' })).toBeNull();
    expect(container.textContent).not.toMatch(/\bPro\b/);
    expect(container.textContent).not.toMatch(/file download|requests/i);
    expect(pricingDescription(false)).not.toMatch(/\bPro\b/);
  });
});

describe('Pricing once Pro is on sale', () => {
  it('shows Free and Pro with both prices and no earlier plan', () => {
    const { container } = renderPage(true);

    expect(within(card('Free')).getByText('$0')).toBeInTheDocument();
    expect(within(card('Pro')).getByText('$8')).toBeInTheDocument();
    expect(
      within(card('Pro')).getByText('or $10 per seat billed monthly')
    ).toBeInTheDocument();
    expect(
      within(card('Pro')).getByRole('link', { name: 'Get started' })
    ).toHaveAttribute('href', '/register');
    expect(
      within(card('Pro')).getByText(
        '100,000 requests a month per seat, shared across the workspace'
      )
    ).toBeInTheDocument();
    expect(container.textContent).not.toMatch(/Standard|Business/);
    expect(pricingDescription(true)).not.toMatch(/Standard|Business/);
  });

  it('states the Free limits and what happens at the monthly one', () => {
    renderPage(true);

    const free = within(card('Free'));
    expect(free.getByText('Up to 3 members in 1 team')).toBeInTheDocument();
    expect(
      free.getByText('500 issues, not counting archived ones')
    ).toBeInTheDocument();
    expect(free.getByText('50,000 requests a month')).toBeInTheDocument();
    expect(
      free.getByText('One free workspace for each person')
    ).toBeInTheDocument();
    expect(
      screen.getByText(/At the limit, requests are refused/)
    ).toBeVisible();
  });

  it('keeps to the copy rules', () => {
    const { container } = renderPage(true);

    expect(container.textContent).not.toContain(String.fromCharCode(0x2014));
    expect(container.textContent).not.toMatch(/developer/i);
  });

  it('states the download limit of each plan and what stops at it', () => {
    renderPage(true);

    expect(
      within(card('Free')).getByText('1 GB of file downloads a month')
    ).toBeInTheDocument();
    expect(
      within(card('Pro')).getByText(
        '25 GB of file downloads a month per seat, shared across the workspace'
      )
    ).toBeInTheDocument();
    expect(
      screen.getByText(/files and images do not load until/)
    ).toBeInTheDocument();
  });
});

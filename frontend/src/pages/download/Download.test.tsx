/**
 * The download page links every build on the `desktop-latest` release, treats
 * the macOS app as the signed and notarized app it is, and says the Windows
 * installer is signed through Azure Trusted Signing.
 */

import { render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { AuthContextType } from '../../contexts/AuthContextDefinition';
import Download, { DOWNLOAD_TITLE } from './Download';

const useAuthMock = vi.fn<() => AuthContextType>();

vi.mock('../../hooks/useAuth', () => ({
  useAuth: () => useAuthMock(),
}));

/** Mounts the page inside a router, as a visitor with no session. */
const renderPage = () =>
  render(
    <MemoryRouter>
      <Download />
    </MemoryRouter>
  );

/** The first launch section, found by its heading. */
const firstLaunch = (): HTMLElement =>
  screen.getByRole('region', { name: 'Opening it for the first time' });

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

describe('Download', () => {
  it('links the macOS disk image on the desktop-latest release', () => {
    renderPage();

    expect(screen.getByTestId('download-Standupless-mac.dmg')).toHaveAttribute(
      'href',
      'https://github.com/WebbPulse/Standupless/releases/download/desktop-latest/Standupless-mac.dmg'
    );
    expect(document.title).toBe(DOWNLOAD_TITLE);
  });

  it('says the macOS app is signed and notarized', () => {
    renderPage();

    expect(
      within(firstLaunch()).getByText(/signed and notarized by Apple/)
    ).toBeInTheDocument();
  });

  it('gives no Gatekeeper workaround for macOS', () => {
    renderPage();

    const text = document.body.textContent ?? '';
    for (const workaround of [
      'xattr',
      'quarantine',
      'Open Anyway',
      'Privacy & Security',
      'unidentified developer',
      'cannot check the app',
      'is damaged',
      'right-click',
      'These builds are not signed',
    ]) {
      expect(text).not.toContain(workaround);
    }
  });

  it('says the Windows installer is signed', () => {
    renderPage();

    const section = firstLaunch();
    expect(
      within(section).getByText(
        /Windows installer is signed through Azure Trusted Signing/
      )
    ).toBeInTheDocument();
    expect(
      within(section).getByText(
        'SmartScreen may still warn for a while, until the signing certificate builds reputation.'
      )
    ).toBeInTheDocument();
  });

  it('gives no SmartScreen workaround for Windows', () => {
    renderPage();

    const text = document.body.textContent ?? '';
    for (const workaround of [
      'Run anyway',
      'More info',
      'not signed yet',
      'unsigned',
      'protected your PC',
    ]) {
      expect(text).not.toContain(workaround);
    }
  });
});

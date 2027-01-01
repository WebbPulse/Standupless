/**
 * Opening the system browser from an app: the mobile apps mark the page so it
 * sells nothing, the desktop app passes the plain address, the web does nothing.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { enterMobileApp, leaveMobileApp } from './mobileAppTesting';
import { openInSystemBrowser } from './shell';

const open = vi.hoisted(() => vi.fn<(options: { url: string }) => unknown>());

vi.mock('@capacitor/core', () => ({
  registerPlugin: () => ({ open }),
}));

beforeEach(() => {
  open.mockReset();
  open.mockResolvedValue(undefined);
});

afterEach(() => {
  leaveMobileApp();
  delete (window as { standuplessDesktop?: unknown }).standuplessDesktop;
});

describe('openInSystemBrowser', () => {
  it('marks the page a mobile app opens, and keeps its query and anchor', async () => {
    enterMobileApp();
    openInSystemBrowser('/security?tab=keys#passkeys');
    await vi.waitFor(() => {
      expect(open).toHaveBeenCalledWith({
        url: `${window.location.origin}/security?tab=keys&in-app=1#passkeys`,
      });
    });
  });

  it('leaves the address the desktop app opens as it is', () => {
    const openExternal = vi.fn();
    (window as { standuplessDesktop?: unknown }).standuplessDesktop = {
      platform: 'darwin',
      setBadgeCount: vi.fn(),
      openExternal,
    };
    openInSystemBrowser('/security');
    expect(openExternal).toHaveBeenCalledWith(
      `${window.location.origin}/security`
    );
    expect(open).not.toHaveBeenCalled();
  });

  it('does nothing on the web', () => {
    openInSystemBrowser('/security');
    expect(open).not.toHaveBeenCalled();
  });
});

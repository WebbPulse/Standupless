/**
 * The one check behind every billing surface: the web and the desktop app sell
 * plans, the mobile apps and the sheets they open do not. The last test reads
 * the source, so a new billing surface that skips the check fails here.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { markAppSheetUrl } from './appSheet';
import { isDesktopShell } from './desktop';
import { enterMobileApp, leaveMobileApp } from './mobileAppTesting';

/** Loads the module afresh at an address, as opening a page there does. */
const openAt = async (path: string): Promise<typeof import('./purchases')> => {
  window.history.replaceState(null, '', path);
  vi.resetModules();
  return import('./purchases');
};

beforeEach(() => {
  sessionStorage.clear();
});

afterEach(() => {
  leaveMobileApp();
  delete (window as { standuplessDesktop?: unknown }).standuplessDesktop;
  sessionStorage.clear();
  window.history.replaceState(null, '', '/');
});

describe('purchasesOffered', () => {
  it('is true on the web and in the desktop app', async () => {
    const { purchasesOffered } = await openAt('/');
    expect(purchasesOffered()).toBe(true);
    (window as { standuplessDesktop?: unknown }).standuplessDesktop = {
      platform: 'darwin',
      setBadgeCount: vi.fn(),
    };
    expect(isDesktopShell()).toBe(true);
    expect(purchasesOffered()).toBe(true);
  });

  it('is false in the mobile apps', async () => {
    const { purchasesOffered } = await openAt('/');
    enterMobileApp();
    expect(purchasesOffered()).toBe(false);
  });

  it('is false in a sheet the app opened, for as long as the tab lives', async () => {
    const marked = new URL(markAppSheetUrl('/terms?a=b#payment'));
    expect(`${marked.pathname}${marked.search}${marked.hash}`).toBe(
      '/terms?a=b&in-app=1#payment'
    );
    const sheet = await openAt(`${marked.pathname}${marked.search}`);
    expect(sheet.purchasesOffered()).toBe(false);
    const reloaded = await openAt('/pricing');
    expect(reloaded.purchasesOffered()).toBe(false);
  });
});

describe('the Stripe calls', () => {
  it('are refused in the mobile apps before any request', async () => {
    const post = vi.fn();
    vi.doMock('../api/client', () => ({ default: { post } }));
    await openAt('/');
    const billing = await import('../api/billing');
    enterMobileApp();
    await expect(
      billing.createCheckoutSession('ws-1', {
        plan: 'standard',
        interval: 'year',
      })
    ).rejects.toThrow('mobile app');
    await expect(billing.createPortalSession('ws-1')).rejects.toThrow(
      'mobile app'
    );
    expect(post).not.toHaveBeenCalled();
    vi.doUnmock('../api/client');
  });
});

/** Code that prices, sells or links to where a plan is sold. */
const SELLS =
  /createCheckoutSession|createPortalSession|PLAN_OFFERS|PRO_PLANS|priceLine|PRICING_PATH|billingSettingsPath|settings\/billing|View plans|(?:Standard|Business|Pro) plan|\b[Uu]pgrad(?:e|ing)\b/;

/** An import of the check itself or of the wrappers built on it. */
const CHECKED =
  /from '[^']*(?:lib|\.)\/(?:purchases|billing\/PurchaseOnly)'|from '[^']*billing\/PurchaseOnly'/;

/** Files that match without putting anything for sale on a page in the app. */
const EXEMPT: Record<string, string> = {
  '/src/lib/billing.ts': 'defines the copy the checked pages render',
  '/src/lib/paths.ts': 'defines the path',
  '/src/lib/shell.ts': 'lists the public paths',
  '/src/lib/pricing.ts': 'defines the copy of the pricing page',
  '/src/lib/settingsIndex.ts': 'links to the billing page, which is checked',
  '/src/prerender/entry.tsx': 'builds the public pages outside a browser',
  '/src/pages/inbox/Inbox.tsx': 'links to the billing page, which is checked',
  '/src/pages/landing/AppPreview.tsx': 'shows a sample issue title',
  '/src/pages/pricing/Pricing.tsx': 'only renders inside PurchaseRoute',
};

const sources = import.meta.glob<string>(
  ['/src/**/*.{ts,tsx}', '!/src/**/*.test.{ts,tsx}', '!/src/**/*Testing.ts'],
  { query: '?raw', import: 'default', eager: true }
);

/** A source without its comments, which may talk about plans freely. */
const code = (source: string): string =>
  source.replace(/\/\*[\s\S]*?\*\//g, '');

describe('every billing surface', () => {
  it('asks the purchase check before it sells anything', () => {
    expect(Object.keys(sources).length).toBeGreaterThan(100);
    const unchecked = Object.entries(sources)
      .filter(([path]) => !/schemas\.generated|types\/Api/.test(path))
      .filter(([path]) => !(path in EXEMPT))
      .filter(([, source]) => SELLS.test(code(source)))
      .filter(([, source]) => !CHECKED.test(source))
      .map(([path]) => path);
    expect(unchecked).toEqual([]);
  });
});

/**
 * The early session refresh: the inline script sends it on workspace pages
 * only, and the identity client takes its answer once instead of asking again.
 */

import { runInNewContext } from 'node:vm';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  STUB_API_BASE_URL,
  jsonResponse,
  mockFetch,
  stubAuthClient,
  tokenResponse,
  type MockFetch,
} from '@webbpulse/auth/testing';
import {
  getIdentityClient,
  identityOrigin,
  resetIdentityClientForTests,
} from '../api/identityClient';
import { bootRefreshFetch } from './bootRefresh';
import {
  API_ORIGIN_META,
  BOOT_REFRESH_SCRIPT,
  withBootRefresh,
} from './bootRefreshScript';

const ORIGIN = 'https://api.test';
const REFRESH_URL = `${ORIGIN}/api/auth/refresh`;
const STUB_REFRESH_URL = `${STUB_API_BASE_URL}/api/auth/refresh`;
const SHELL =
  '<html><head>\n    <meta charset="UTF-8" />\n    <link rel="stylesheet" href="/a.css"></head></html>';

/**
 * Counts the refreshes that reached the network.
 *
 * @param api - The fetch double.
 * @returns How many it answered.
 */
const refreshes = (api: MockFetch): number =>
  api.requests.filter((request) => request.path === '/api/auth/refresh').length;

/**
 * Runs the inline script against a page.
 *
 * @param pathname - The page's path.
 * @param origin - The API origin the build wrote, or null for none.
 * @param fetchDouble - What the script's `fetch` calls.
 * @returns The window the script wrote to.
 */
const runScript = (
  pathname: string,
  origin: string | null,
  fetchDouble: (url: string, init: RequestInit) => Promise<Response>
): Pick<Window, 'standuplessBootRefresh'> => {
  const page: Pick<Window, 'standuplessBootRefresh'> = {};
  runInNewContext(BOOT_REFRESH_SCRIPT, {
    window: page,
    location: { pathname },
    document: {
      querySelector: (selector: string) =>
        origin !== null && selector === `meta[name="${API_ORIGIN_META}"]`
          ? { getAttribute: () => origin }
          : null,
    },
    fetch: fetchDouble,
  });
  return page;
};

beforeEach(() => {
  delete window.standuplessBootRefresh;
});

afterEach(() => {
  delete window.standuplessBootRefresh;
  vi.unstubAllGlobals();
});

describe('the inline script', () => {
  it('sends one cookie-only refresh on a workspace page', () => {
    const send = vi.fn(() => Promise.resolve(tokenResponse()));

    const page = runScript('/w/acme/issues/ENG-1', ORIGIN, send);

    expect(send).toHaveBeenCalledExactlyOnceWith(REFRESH_URL, {
      method: 'POST',
      credentials: 'include',
      keepalive: true,
    });
    expect(page.standuplessBootRefresh?.url).toBe(REFRESH_URL);
  });

  it.each(['/', '/login', '/pricing', '/workspaces'])(
    'sends nothing on %s',
    (pathname) => {
      const send = vi.fn(() => Promise.resolve(tokenResponse()));

      expect(
        runScript(pathname, ORIGIN, send).standuplessBootRefresh
      ).toBeUndefined();
      expect(send).not.toHaveBeenCalled();
    }
  );

  it('sends nothing when the build wrote no API origin', () => {
    const send = vi.fn(() => Promise.resolve(tokenResponse()));

    runScript('/w/acme', null, send);

    expect(send).not.toHaveBeenCalled();
  });

  it('leaves the page to boot when fetch throws', () => {
    const page = runScript('/w/acme', ORIGIN, () => {
      throw new Error('refused');
    });

    expect(page.standuplessBootRefresh).toBeUndefined();
  });
});

describe('withBootRefresh', () => {
  it('puts the origin and the script ahead of the stylesheet', () => {
    const html = withBootRefresh(SHELL, `${ORIGIN}/api`);

    expect(html).toContain(
      `<meta name="${API_ORIGIN_META}" content="${ORIGIN}" />`
    );
    expect(html.indexOf(BOOT_REFRESH_SCRIPT)).toBeGreaterThan(
      html.indexOf(API_ORIGIN_META)
    );
    expect(html.indexOf(BOOT_REFRESH_SCRIPT)).toBeLessThan(
      html.indexOf('stylesheet')
    );
  });

  it('writes the same script whatever the API origin', () => {
    expect(BOOT_REFRESH_SCRIPT).not.toContain('https://');
  });

  it.each([undefined, '', '/api'])(
    'ships the same script with no origin for %s',
    (url) => {
      const html = withBootRefresh(SHELL, url);

      expect(html).toContain(`<script>${BOOT_REFRESH_SCRIPT}</script>`);
      expect(html).not.toContain(`<meta name="${API_ORIGIN_META}"`);
    }
  );

  it('refuses a shell with nowhere to put the tags', () => {
    expect(() => withBootRefresh('<html></html>', ORIGIN)).toThrow(/charset/);
  });
});

describe('bootRefreshFetch', () => {
  it('signs in from the early answer without a second refresh, then goes to the network', async () => {
    const api = mockFetch({
      'POST /api/auth/refresh': () => tokenResponse(),
      'GET /api/users/me': () => jsonResponse({ id: 'u-1' }),
    });
    vi.stubGlobal('fetch', api.fetch);
    const client = stubAuthClient({ fetch: bootRefreshFetch });
    window.standuplessBootRefresh = {
      url: STUB_REFRESH_URL,
      response: Promise.resolve(tokenResponse()),
    };

    await client.initialize();

    expect(client.getState().status).toBe('authenticated');
    expect(refreshes(api)).toBe(0);
    expect(window.standuplessBootRefresh).toBeUndefined();

    await client.refresh();

    expect(refreshes(api)).toBe(1);
  });

  it('is what the app identity client boots through', async () => {
    const network = vi.fn(() => Promise.resolve(tokenResponse()));
    vi.stubGlobal('fetch', network);
    resetIdentityClientForTests();
    window.standuplessBootRefresh = {
      url: `${identityOrigin() || globalThis.location.origin}/api/auth/refresh`,
      response: Promise.resolve(jsonResponse({ detail: 'none' }, 401)),
    };

    await getIdentityClient()?.initialize();
    resetIdentityClientForTests();

    expect(network).not.toHaveBeenCalled();
    expect(window.standuplessBootRefresh).toBeUndefined();
  });

  it('settles signed out when the early refresh found no session', async () => {
    const api = mockFetch({
      'POST /api/auth/refresh': () => tokenResponse(),
    });
    vi.stubGlobal('fetch', api.fetch);
    const client = stubAuthClient({ fetch: bootRefreshFetch });
    window.standuplessBootRefresh = {
      url: STUB_REFRESH_URL,
      response: Promise.resolve(jsonResponse({ detail: 'none' }, 401)),
    };

    await client.initialize();

    expect(client.getState().status).toBe('anonymous');
    expect(refreshes(api)).toBe(0);
  });

  it('keeps the early answer for the refresh when another request goes first', async () => {
    const network = vi.fn(() => Promise.resolve(new Response('other')));
    vi.stubGlobal('fetch', network);
    const response = Promise.resolve(new Response('early'));
    window.standuplessBootRefresh = { url: REFRESH_URL, response };

    await bootRefreshFetch(`${ORIGIN}/api/auth/login`, { method: 'POST' });
    await bootRefreshFetch(REFRESH_URL, { method: 'GET' });

    expect(network).toHaveBeenCalledTimes(2);
    expect(window.standuplessBootRefresh?.response).toBe(response);
  });

  it('rejects when the caller aborts before the early answer lands', async () => {
    window.standuplessBootRefresh = {
      url: REFRESH_URL,
      response: new Promise<Response>(() => undefined),
    };
    const controller = new AbortController();

    const pending = bootRefreshFetch(REFRESH_URL, {
      method: 'POST',
      signal: controller.signal,
    });
    controller.abort();

    await expect(pending).rejects.toMatchObject({ name: 'AbortError' });
  });
});

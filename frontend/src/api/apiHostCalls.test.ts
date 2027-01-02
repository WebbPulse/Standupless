/**
 * The calls that start a provider redirect set a host-only cookie that the
 * callback on the API host reads back. These tests build the real client with a
 * same-origin data API base and assert the host each call reaches, since a call
 * sent to the site's own host would leave the callback without its cookie.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const API_HOST = 'https://api.example.test';

/** One captured `fetch` call: where it went and whether cookies travel. */
interface Captured {
  url: string;
  credentials: RequestCredentials | undefined;
}

const captured: Captured[] = [];

/** An answer that satisfies the schema of every call under test. */
const ANSWER = {
  url: 'https://provider.example.test/start',
  authorization_url: 'https://provider.example.test/start',
  connection_id: 'connection-1',
  expires_at: '2027-01-01T00:10:00Z',
};

/**
 * Reads the URL out of whatever form `fetch` was called with.
 *
 * @param input - The request target.
 * @returns The target as a string.
 */
const urlOf = (input: RequestInfo | URL): string => {
  if (typeof input === 'string') return input;
  return input instanceof URL ? input.href : input.url;
};

/** Each call that sets a browser-bound cookie, with the path it must reach. */
const COOKIE_CALLS: [string, string, () => Promise<unknown>][] = [
  [
    'the single sign-on start',
    '/api/auth/sso/start',
    async () =>
      (await import('./sso')).startSsoSignIn({ email: 'a@example.test' }),
  ],
  [
    'the GitHub install URL',
    '/api/workspaces/w1/github/install-url',
    async () => (await import('./integrations')).getInstallUrl('w1'),
  ],
  [
    'the Slack install URL',
    '/api/workspaces/w1/slack/install-url',
    async () => (await import('./integrations')).getSlackInstallUrl('w1'),
  ],
  [
    'the Discord install URL',
    '/api/workspaces/w1/discord/install-url',
    async () => (await import('./integrations')).getDiscordInstallUrl('w1'),
  ],
  [
    'the Discord link URL',
    '/api/workspaces/w1/discord/me/link-url',
    async () => (await import('./integrations')).getDiscordLinkUrl('w1'),
  ],
];

describe('calls that set a cookie for a callback on the API host', () => {
  beforeEach(() => {
    captured.length = 0;
    vi.resetModules();
    vi.stubEnv('VITE_API_URL', API_HOST);
    vi.stubEnv('VITE_DATA_API_URL', '/api');
    vi.stubGlobal(
      'fetch',
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        captured.push({ url: urlOf(input), credentials: init?.credentials });
        return Promise.resolve(
          new Response(JSON.stringify(ANSWER), {
            status: 200,
            headers: { 'content-type': 'application/json' },
          })
        );
      })
    );
  });

  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
  });

  it.each(COOKIE_CALLS)(
    'sends %s to the API host with credentials',
    async (_name, path, call) => {
      await call();

      expect(captured).toEqual([
        { url: `${API_HOST}${path}`, credentials: 'include' },
      ]);
    }
  );

  it('sends an ordinary call to the same-origin base', async () => {
    const { apiClient } = await import('./client');

    await apiClient.get('/workspaces');

    expect(captured).toHaveLength(1);
    expect(captured[0]?.url).toMatch(
      /^(http:\/\/localhost(:\d+)?)?\/api\/workspaces$/
    );
  });

  it('shares one client when the data calls stay on the API host', async () => {
    vi.stubEnv('VITE_DATA_API_URL', '');

    const { apiClient, apiHostClient } = await import('./client');

    expect(apiHostClient).toBe(apiClient);
  });
});

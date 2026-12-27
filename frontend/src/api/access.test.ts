/**
 * The M6 access contract the frontend depends on: the key and share link paths,
 * the listing query parameters, the plural keys the list bodies carry, and the
 * one property that cannot be seen by reading the types, which is that the
 * three `/shared` reads go through a client carrying no credential. A wrong
 * path, verb or parameter name type-checks identically and fails only against a
 * live backend, so each is pinned here.
 */

import { ApiError } from '@webbpulse/api-client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  apiKeyPath,
  apiKeysPath,
  createApiKey,
  createShareLink,
  getSharedIssue,
  getSharedTarget,
  listApiKeys,
  listSharedViewIssues,
  listShareLinks,
  revokeApiKey,
  revokeShareLink,
  shareLinkPath,
  shareLinksPath,
} from './access';
import type {
  ApiKeyCreatedRead,
  ApiKeyRead,
  ShareLinkCreatedRead,
  ShareLinkRead,
  SharedIssueRead,
  SharedTargetRead,
} from '../types/Api';
import { withoutParse } from '../test/clientOptions';

const get = vi.fn<(path: string, options?: unknown) => Promise<unknown>>();
const post =
  vi.fn<
    (path: string, body?: unknown, options?: unknown) => Promise<unknown>
  >();
const del = vi.fn<(path: string, options?: unknown) => Promise<unknown>>();

/**
 * Hoisted, because `access.ts` constructs its anonymous client at import time,
 * which runs before an ordinary `const` in this file is initialised.
 */
const anon = vi.hoisted(() => ({
  post: vi.fn<
    (path: string, body?: unknown, options?: unknown) => Promise<unknown>
  >(),
  created: vi.fn<(options: Record<string, unknown>) => void>(),
}));
const anonPost = anon.post;

vi.mock('./client', () => ({
  default: {
    get: (path: string, options?: unknown) => get(path, withoutParse(options)),
    post: (path: string, body?: unknown, options?: unknown) =>
      post(path, body, withoutParse(options)),
    delete: (path: string, options?: unknown) =>
      del(path, withoutParse(options)),
  },
  isApiErrorWithStatus: () => false,
}));

vi.mock('@webbpulse/api-client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@webbpulse/api-client')>()),
  createApiClient: (options: Record<string, unknown>) => {
    anon.created(options);
    return {
      post: (path: string, body?: unknown, opts?: unknown) =>
        anon.post(path, body, withoutParse(opts)),
    };
  },
}));

/**
 * What `access.ts` constructed its anonymous client with, read at import time
 * because `beforeEach` clears the spy that recorded it.
 */
const anonymousClientOptions = anon.created.mock.calls.at(0)?.[0];

const WS = 'ws-1';
const TOKEN = 'shr_abcdef';

/** One key row in exactly the shape the backend serialises. */
const key: ApiKeyRead = {
  key_id: 'key-1',
  name: 'Shell',
  kind: 'user',
  prefix: 'wpk_abcd1234',
  scopes: ['issues:read'],
  created_by: 'user-1',
  created_at: '2026-09-18T00:00:00Z',
  expires_at: null,
  last_used_at: null,
  revoked_at: null,
};

/** The mint response, the one body that carries a secret. */
const createdKey: ApiKeyCreatedRead = {
  ...key,
  secret: 'wpk_abcd1234plaintext',
};

/** One share link row in exactly the shape the backend serialises. */
const link: ShareLinkRead = {
  token_hash: 'hash-1',
  target_type: 'issue',
  target_id: 'iss-1',
  team_id: 'proj-1',
  title: 'Boot the engine',
  created_by: 'user-1',
  created_at: '2026-09-18T00:00:00Z',
  expires_at: null,
  url: 'https://standupless.dev/shared',
};

/** The mint response, the one body that carries a token. */
const createdLink: ShareLinkCreatedRead = {
  ...link,
  token: TOKEN,
  url: `https://standupless.dev/shared#${TOKEN}`,
};

/** What a token resolves to. */
const target: SharedTargetRead = {
  target_type: 'issue',
  title: 'Boot the engine',
  workspace_name: 'Engineering',
  team_name: 'Platform',
  shared_at: '2026-09-18T00:00:00Z',
};

/** One shared issue in exactly the shape the backend serialises. */
const issue: SharedIssueRead = {
  issue_key: 'ENG-1',
  title: 'Boot the engine',
  body: 'It will not start.',
  status: { name: 'In progress', category: 'started', color: '#3b82f6' },
  priority: 'high',
  labels: [{ name: 'bug', color: '#ef4444' }],
  estimate: 3,
  start_date: null,
  due_date: null,
  assignee_name: 'Someone',
  created_at: '2026-09-18T00:00:00Z',
  updated_at: '2026-09-18T00:00:00Z',
  comments: [
    {
      author_name: 'Someone',
      body: 'Looking at it.',
      created_at: '2026-09-18T01:00:00Z',
    },
  ],
};

beforeEach(() => {
  get.mockReset();
  post.mockReset();
  del.mockReset();
  anonPost.mockReset();
});

describe('the access route paths', () => {
  it('puts the key routes under the workspace prefix', () => {
    expect(apiKeysPath(WS)).toBe('/workspaces/ws-1/api-keys');
    expect(apiKeyPath(WS, 'key-1')).toBe('/workspaces/ws-1/api-keys/key-1');
  });

  it('names a share link revoke by its hash rather than by its token', () => {
    expect(shareLinksPath(WS)).toBe('/workspaces/ws-1/share-links');
    expect(shareLinkPath(WS, 'hash-1')).toBe(
      '/workspaces/ws-1/share-links/hash-1'
    );
  });
});

describe('the API key calls', () => {
  it('reads the plural key and sends the listing scope', async () => {
    get.mockResolvedValue({ data: { api_keys: [key] } });

    await expect(listApiKeys(WS, { scope: 'workspace' })).resolves.toEqual([
      key,
    ]);
    expect(get).toHaveBeenCalledWith('/workspaces/ws-1/api-keys', {
      query: { scope: 'workspace' },
    });
  });

  it('answers an empty list when the body carries none', async () => {
    get.mockResolvedValue({ data: {} });

    await expect(listApiKeys(WS)).resolves.toEqual([]);
  });

  it('posts the mint body and hands back the secret', async () => {
    post.mockResolvedValue({ data: createdKey });

    const result = await createApiKey(WS, {
      name: 'Shell',
      scopes: ['issues:read'],
      kind: 'workspace',
      expires_in_days: 30,
    });

    expect(post).toHaveBeenCalledWith(
      '/workspaces/ws-1/api-keys',
      {
        name: 'Shell',
        scopes: ['issues:read'],
        kind: 'workspace',
        expires_in_days: 30,
      },
      undefined
    );
    expect(result.secret).toBe('wpk_abcd1234plaintext');
  });

  it('revokes a key by its id', async () => {
    del.mockResolvedValue({ data: undefined });

    await revokeApiKey(WS, 'key-1');

    expect(del).toHaveBeenCalledWith(
      '/workspaces/ws-1/api-keys/key-1',
      undefined
    );
  });
});

describe('the share link calls', () => {
  it('reads the plural key and sends the target filter', async () => {
    get.mockResolvedValue({ data: { share_links: [link] } });

    await expect(
      listShareLinks(WS, { target_type: 'view', target_id: 'view-1' })
    ).resolves.toEqual([link]);
    expect(get).toHaveBeenCalledWith('/workspaces/ws-1/share-links', {
      query: { target_type: 'view', target_id: 'view-1' },
    });
  });

  it('posts the mint body and hands back the token carrying URL', async () => {
    post.mockResolvedValue({ data: createdLink });

    const result = await createShareLink(WS, {
      target_type: 'issue',
      target_id: 'iss-1',
    });

    expect(post).toHaveBeenCalledWith(
      '/workspaces/ws-1/share-links',
      { target_type: 'issue', target_id: 'iss-1' },
      undefined
    );
    expect(result.url).toContain(TOKEN);
  });

  it('revokes a link by its hash', async () => {
    del.mockResolvedValue({ data: undefined });

    await revokeShareLink(WS, 'hash-1');

    expect(del).toHaveBeenCalledWith(
      '/workspaces/ws-1/share-links/hash-1',
      undefined
    );
  });
});

describe('the anonymous share reads', () => {
  it('builds its client without an auth provider, so no bearer is sent', () => {
    expect(anonymousClientOptions).toBeDefined();
    expect(anonymousClientOptions).not.toHaveProperty('auth');
    expect(anonymousClientOptions).not.toHaveProperty('getAuthToken');
  });

  it('never touches the authenticated client', async () => {
    anonPost.mockResolvedValue({ data: target });

    await getSharedTarget(TOKEN);

    expect(anonPost).toHaveBeenCalledWith(
      '/shared/target',
      { token: TOKEN },
      undefined
    );
    expect(post).not.toHaveBeenCalled();
  });

  it('reads the one issue a token resolves to', async () => {
    anonPost.mockResolvedValue({ data: issue });

    await expect(getSharedIssue(TOKEN)).resolves.toEqual(issue);
    expect(anonPost).toHaveBeenCalledWith(
      '/shared/issue',
      { token: TOKEN },
      undefined
    );
  });

  it('pages a shared view and defaults a missing cursor to null', async () => {
    anonPost.mockResolvedValue({ data: { issues: [] } });

    await expect(
      listSharedViewIssues(TOKEN, { cursor: 'c1', limit: 50 })
    ).resolves.toEqual({ issues: [], next_cursor: null });
    expect(anonPost).toHaveBeenCalledWith(
      '/shared/view',
      { token: TOKEN, cursor: 'c1', limit: 50 },
      undefined
    );
  });

  it('never puts the token in the path', async () => {
    anonPost.mockResolvedValue({ data: { issues: [] } });

    await getSharedTarget(TOKEN);
    await getSharedIssue(TOKEN);
    await listSharedViewIssues(TOKEN);

    const paths = anonPost.mock.calls.map(([path]) => path);
    expect(paths).toHaveLength(3);
    expect(paths.join(' ')).not.toContain(TOKEN);
  });
});

describe('a share read that fails', () => {
  /** One refusal with the given status. */
  const refusal = (status: number): ApiError =>
    new ApiError({
      status,
      statusText: '',
      body: null,
      url: '/shared/target',
      method: 'POST',
    });

  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('is tried again after a server failure', async () => {
    anonPost.mockRejectedValueOnce(refusal(503));
    anonPost.mockResolvedValueOnce({ data: target });

    const read = getSharedTarget(TOKEN);
    await vi.runAllTimersAsync();

    await expect(read).resolves.toEqual(target);
    expect(anonPost).toHaveBeenCalledTimes(2);
  });

  it('gives up after two retries', async () => {
    anonPost.mockRejectedValue(refusal(503));

    const settled = expect(getSharedTarget(TOKEN)).rejects.toMatchObject({
      status: 503,
    });
    await vi.runAllTimersAsync();

    await settled;
    expect(anonPost).toHaveBeenCalledTimes(3);
  });

  it('is not tried again when the link does not resolve', async () => {
    anonPost.mockRejectedValue(refusal(404));

    await expect(getSharedTarget(TOKEN)).rejects.toMatchObject({ status: 404 });
    expect(anonPost).toHaveBeenCalledTimes(1);
  });
});

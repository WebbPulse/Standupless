/**
 * Requests stay with the account the tab was loaded with: nothing is sent once
 * the session is over, and another account's token never comes back from a
 * refresh.
 */

import { createApiClient } from '@webbpulse/api-client';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import {
  DEVICE_SESSION_STORAGE_KEY,
  endDeviceSession,
  isDeviceSessionCurrent,
  joinDeviceSession,
  listenForSessions,
  mayStoreFor,
  resetDeviceSession,
} from './deviceSession';
import { dropWritesWithSession, withDeviceSession } from './sessionFetch';

const REFRESH = 'https://api.test/api/auth/refresh';

/** A refresh answer whose token names an account. */
const tokenFor = (sub: string): Response =>
  Response.json({
    access_token: `h.${btoa(JSON.stringify({ sub }))}.s`,
    expires_in: 600,
  });

/** Writes the browser's session the way another tab does. */
const fromAnotherTab = (session: {
  owner: string | null;
  id: string;
  at?: number;
}): void => {
  globalThis.localStorage.setItem(
    DEVICE_SESSION_STORAGE_KEY,
    JSON.stringify(session)
  );
};

/** The account the browser's session now names. */
const storedOwner = (): unknown =>
  (
    JSON.parse(
      globalThis.localStorage.getItem(DEVICE_SESSION_STORAGE_KEY) ?? '{}'
    ) as { owner?: unknown }
  ).owner;

beforeEach(() => {
  globalThis.localStorage.clear();
  globalThis.sessionStorage.clear();
  resetDeviceSession();
});

describe('a refresh', () => {
  it('passes on a token for the same account', async () => {
    joinDeviceSession('u-1');
    const send = withDeviceSession(() => Promise.resolve(tokenFor('u-1')));

    const response = await send(REFRESH, { method: 'POST' });

    expect(response.status).toBe(200);
    expect(isDeviceSessionCurrent()).toBe(true);
  });

  it.each([
    ['another account', () => tokenFor('u-2')],
    ['nobody readable', () => Response.json({ access_token: 'opaque' })],
  ])('refuses a token for %s', async (_, answer) => {
    joinDeviceSession('u-1');
    const send = withDeviceSession(() => Promise.resolve(answer()));

    const response = await send(REFRESH, { method: 'POST' });

    expect(response.status).toBe(401);
    expect(await response.text()).toBe('');
    expect(isDeviceSessionCurrent()).toBe(false);
  });

  it('holds a tab with no profile yet to the first account it gets', async () => {
    const answers = ['u-1', 'u-2'];
    const send = withDeviceSession(() =>
      Promise.resolve(tokenFor(answers.shift() ?? ''))
    );

    expect((await send(REFRESH, { method: 'POST' })).status).toBe(200);
    expect((await send(REFRESH, { method: 'POST' })).status).toBe(401);
  });

  it('fails without reloading when a fresh tab cannot tell whose it is', async () => {
    const send = withDeviceSession(() =>
      Promise.resolve(Response.json({ access_token: 'opaque' }))
    );

    expect((await send(REFRESH, { method: 'POST' })).status).toBe(502);
    expect(isDeviceSessionCurrent()).toBe(true);
  });

  it('refuses a first token answered around a sign out in another tab', async () => {
    fromAnotherTab({ owner: 'u-1', id: 'one' });
    resetDeviceSession();
    const send = withDeviceSession(() => {
      fromAnotherTab({ owner: null, id: 'two' });
      return Promise.resolve(tokenFor('u-1'));
    });

    expect((await send(REFRESH, { method: 'POST' })).status).toBe(401);
    expect(mayStoreFor('u-1')).toBe(false);
    expect(storedOwner()).toBeNull();
  });

  it('refuses a first token when the sign out came before the app started', async () => {
    const pageStart = Date.now() - 1000;
    fromAnotherTab({ owner: null, id: 'two', at: pageStart + 500 });
    resetDeviceSession(pageStart);
    const send = withDeviceSession(() => Promise.resolve(tokenFor('u-1')));

    expect((await send(REFRESH, { method: 'POST' })).status).toBe(401);
    expect(storedOwner()).toBeNull();
  });

  it.each([
    ['before the page loaded', -500],
    ['by a clock that ran ahead', 60_000],
  ])('takes a first token after a sign out dated %s', async (_, offset) => {
    const now = Date.now();
    fromAnotherTab({ owner: null, id: 'two', at: now + offset });
    resetDeviceSession(now);
    const send = withDeviceSession(() => Promise.resolve(tokenFor('u-1')));

    expect((await send(REFRESH, { method: 'POST' })).status).toBe(200);
    expect(mayStoreFor('u-1')).toBe(true);
  });

  it('reloads once at most when the clock makes an old sign out look new', async () => {
    const pageStart = Date.now() - 8 * 60 * 60 * 1000;
    fromAnotherTab({ owner: null, id: 'two', at: Date.now() - 1000 });
    const send = withDeviceSession(() => Promise.resolve(tokenFor('u-1')));

    resetDeviceSession(pageStart);
    expect((await send(REFRESH, { method: 'POST' })).status).toBe(401);

    resetDeviceSession(pageStart);
    expect((await send(REFRESH, { method: 'POST' })).status).toBe(200);
  });

  it('takes a first token when the time origin lags behind the clock', async () => {
    const lag = 8 * 60 * 60 * 1000;
    vi.spyOn(performance, 'timeOrigin', 'get').mockReturnValue(
      Date.now() - lag
    );
    fromAnotherTab({ owner: null, id: 'two', at: Date.now() - lag / 2 });
    vi.resetModules();
    const fresh = await import('./sessionFetch');
    const send = fresh.withDeviceSession(() =>
      Promise.resolve(tokenFor('u-1'))
    );

    expect((await send(REFRESH, { method: 'POST' })).status).toBe(200);
  });

  it('refuses a first token after hearing of a sign out storage never showed', async () => {
    const stop = listenForSessions();
    const other = new BroadcastChannel(DEVICE_SESSION_STORAGE_KEY);
    const send = withDeviceSession(async () => {
      other.postMessage({ owner: null, id: 'two' });
      await new Promise((resolve) => setTimeout(resolve, 20));
      return tokenFor('u-1');
    });

    const response = await send(REFRESH, { method: 'POST' });
    other.close();
    stop();

    expect(response.status).toBe(401);
    expect(mayStoreFor('u-1')).toBe(false);
  });

  it('accepts a sign in made after another tab signed out', async () => {
    fromAnotherTab({ owner: 'u-1', id: 'one' });
    resetDeviceSession();
    fromAnotherTab({ owner: null, id: 'two' });
    const send = withDeviceSession(() => Promise.resolve(tokenFor('u-1')));

    const response = await send('https://api.test/api/auth/login');

    expect(response.status).toBe(200);
    expect(mayStoreFor('u-1')).toBe(true);
    expect((await send(REFRESH, { method: 'POST' })).status).toBe(200);
  });

  it('passes on a sign in step that carries no token', async () => {
    const send = withDeviceSession(() =>
      Promise.resolve(Response.json({ mfa_required: true }))
    );

    const response = await send('https://api.test/api/auth/login');

    expect(await response.json()).toEqual({ mfa_required: true });
  });
});

it('sends nothing once another tab changed the session', async () => {
  joinDeviceSession('u-1');
  globalThis.localStorage.setItem(
    DEVICE_SESSION_STORAGE_KEY,
    JSON.stringify({ owner: 'u-2', id: 'later' })
  );
  const network = vi.fn(() => Promise.resolve(Response.json({})));

  await expect(
    withDeviceSession(network)('https://api.test/issues')
  ).rejects.toThrow();

  expect(network).not.toHaveBeenCalled();
});

it('gives up a write held back by a rate limit when the session ends', async () => {
  joinDeviceSession('u-1');
  const network = vi.fn(() =>
    Promise.resolve(
      Response.json({}, { status: 429, headers: { 'Retry-After': '1' } })
    )
  );
  const client = dropWritesWithSession(
    createApiClient({
      baseUrl: 'https://api.test',
      fetch: network,
      rateLimit: {
        maxWaitMs: 5000,
        retries: 4,
        pauseAll: true,
        replayUnsafe: true,
      },
    })
  );
  const write = client.post('/issues', { title: 'Made up title' });
  const outcome = expect(write).rejects.toThrow();
  await vi.waitFor(() => {
    expect(network).toHaveBeenCalledTimes(1);
  });

  endDeviceSession();
  joinDeviceSession('u-2');

  await outcome;
  expect(network).toHaveBeenCalledTimes(1);
});

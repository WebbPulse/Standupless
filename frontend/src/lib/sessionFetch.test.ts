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

beforeEach(() => {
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

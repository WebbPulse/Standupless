/**
 * Keeps every request tied to the account this tab was loaded with. All tabs
 * of a browser share one refresh cookie, so a tab left open across a change of
 * account is stopped here before it sends anything for the new one.
 */

import type { ApiClient, RequestOptions } from '@webbpulse/api-client';
import { z } from 'zod';
import {
  declareSessionOver,
  deviceSessionSignal,
  isDeviceSessionCurrent,
  joinDeviceSession,
  joinedAccount,
  wasSignedOutElsewhere,
} from './deviceSession';

/** What the path of every route that can answer with a token holds. */
const AUTH_PATH = '/api/auth/';

/** The path every refresh is sent to. */
const REFRESH_PATH = '/api/auth/refresh';

/** What the account of an answer without a token is given as. */
const NO_TOKEN = Symbol('no token');

const TokenBodySchema = z.object({ access_token: z.string() });
const ClaimsSchema = z.object({ sub: z.string() });

/**
 * The account an answer's token belongs to.
 *
 * @param response - The answer, read through a copy.
 * @returns The account, null when the token does not say, or {@link NO_TOKEN}.
 */
const accountOf = async (
  response: Response
): Promise<string | null | typeof NO_TOKEN> => {
  const body = TokenBodySchema.safeParse(
    await response
      .clone()
      .json()
      .catch(() => null)
  );
  if (!body.success) return NO_TOKEN;
  try {
    const payload = body.data.access_token.split('.')[1] ?? '';
    const json = atob(payload.replace(/-/g, '+').replace(/_/g, '/'));
    return ClaimsSchema.parse(JSON.parse(json)).sub;
  } catch {
    return null;
  }
};

/** The address a request goes to, without its query. */
const pathOf = (input: RequestInfo | URL): string =>
  (input instanceof Request ? input.url : String(input)).split('?')[0] ?? '';

/**
 * Wraps a `fetch` so that it sends nothing once the tab's session is over, and
 * answers a refresh that returned another account's token with a 401, so the
 * token is never used. Either one makes the tab reload.
 *
 * The first token a tab accepts, from a refresh or a sign in, joins it to that
 * account's session, so a tab whose profile never loads is held to it too. A
 * token that does not say whose it is, is never used: a tab in a session
 * reloads once, and a tab in none gets a failed refresh, which shows the error
 * page and does not reload again. A first refresh answered around a sign out in
 * another tab is refused as well, so it cannot bring that session back, while a
 * sign in made afterwards is accepted.
 *
 * @param send - The `fetch` to send through.
 * @returns The guarded `fetch`.
 */
export const withDeviceSession =
  (send: typeof globalThis.fetch): typeof globalThis.fetch =>
  async (input, init) => {
    if (!isDeviceSessionCurrent()) {
      declareSessionOver();
      throw new DOMException('The session ended in another tab.', 'AbortError');
    }
    const account = joinedAccount();
    const response = await send(input, init);
    const path = pathOf(input);
    if (!response.ok || !path.includes(AUTH_PATH)) return response;
    if (account === null) {
      const arrived = await accountOf(response);
      if (arrived === NO_TOKEN) return response;
      if (arrived === null) return new Response(null, { status: 502 });
      if (!path.endsWith(REFRESH_PATH) || !wasSignedOutElsewhere()) {
        joinDeviceSession(arrived);
        if (isDeviceSessionCurrent()) return response;
      }
    } else {
      if (!path.endsWith(REFRESH_PATH)) return response;
      if ((await accountOf(response)) === account) return response;
    }
    declareSessionOver();
    return new Response(null, { status: 401 });
  };

/**
 * One signal that aborts with the caller's or with the session.
 *
 * @param caller - The caller's signal, when it passed one.
 * @returns The signal, and what stops it listening.
 */
const withSessionSignal = (
  caller: AbortSignal | undefined
): { signal: AbortSignal; release: () => void } => {
  const controller = new AbortController();
  const sources = [deviceSessionSignal(), ...(caller ? [caller] : [])];
  const abort = (): void => {
    controller.abort();
  };
  for (const source of sources) {
    if (source.aborted) abort();
    source.addEventListener('abort', abort, { once: true });
  }
  return {
    signal: controller.signal,
    release: () => {
      for (const source of sources) source.removeEventListener('abort', abort);
    },
  };
};

/**
 * Makes a client give up its waiting writes when the session ends. A write held
 * back by a rate limit reads its token only when it is sent, which could be
 * the next account's by then.
 *
 * @param client - The client to change.
 * @returns The same client.
 */
export const dropWritesWithSession = (client: ApiClient): ApiClient => {
  const request = client.request.bind(client);
  return Object.assign(client, {
    request: async (
      method: string,
      path: string,
      options: RequestOptions = {}
    ) => {
      if (method.toUpperCase() === 'GET') {
        return request(method, path, options);
      }
      const { signal, release } = withSessionSignal(options.signal);
      try {
        return await request(method, path, { ...options, signal });
      } finally {
        release();
      }
    },
  });
};

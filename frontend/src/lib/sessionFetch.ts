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
  joinedAccount,
} from './deviceSession';

/** The path every refresh is sent to. */
const REFRESH_PATH = '/api/auth/refresh';

const TokenBodySchema = z.object({ access_token: z.string() });
const ClaimsSchema = z.object({ sub: z.string() });

/**
 * The account a refresh answer's token belongs to.
 *
 * @param response - The answer, read through a copy.
 * @returns The account, or null when it cannot be read.
 */
const accountOf = async (response: Response): Promise<string | null> => {
  try {
    const body = TokenBodySchema.parse(await response.clone().json());
    const payload = body.access_token.split('.')[1] ?? '';
    const json = atob(payload.replace(/-/g, '+').replace(/_/g, '/'));
    return ClaimsSchema.parse(JSON.parse(json)).sub;
  } catch {
    return null;
  }
};

/** Whether a request goes to the refresh route. */
const isRefresh = (input: RequestInfo | URL): boolean => {
  const address = input instanceof Request ? input.url : String(input);
  return address.split('?')[0]?.endsWith(REFRESH_PATH) === true;
};

/**
 * Wraps a `fetch` so that it sends nothing once the tab's session is over, and
 * answers a refresh that returned another account's token with a 401, so the
 * token is never used. Either one makes the tab reload.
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
    if (account === null || !response.ok || !isRefresh(input)) return response;
    if ((await accountOf(response)) === account) return response;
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

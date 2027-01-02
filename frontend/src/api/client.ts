/**
 * Shared HTTP client for the Standupless API. The access token comes from
 * `AuthClient` and never from `localStorage`, and passing `auth` turns on the
 * shared client's refresh-once-on-401 pipeline. The shared client also shares
 * identical reads, waits out rate limits across the page, and reads a gateway
 * authorizer denial as the 401 it means, which `isGatewayDenial` tells apart
 * from a backend refusal. A refusal for an
 * unconfirmed email address is recorded on the way through, so the route guard
 * can put the pending verification screen up in place of the page.
 */

import {
  ApiError,
  clearSharedReads,
  createApiClient,
  isGatewayDenial,
  type ApiClient,
  type ApiResponse,
  type RequestOptions,
} from '@webbpulse/api-client';
import { appConfig, dataApiBaseUrl } from '../config/app';
import { getIdentityClient } from './identityClient';
import { withEmailNotVerifiedSignal } from '../lib/emailNotVerified';
import { dropWritesWithSession, withDeviceSession } from '../lib/sessionFetch';

const identityAuth = getIdentityClient();

/**
 * Sends through whatever `fetch` the page holds at call time, so a stub
 * installed after this module loads is still the one used.
 *
 * @param input - The request target.
 * @param init - The request options.
 * @returns The response.
 */
const sendFetch: typeof globalThis.fetch = (input, init) =>
  globalThis.fetch(input, init);

/**
 * Builds an API client for one base, with the identity, retry and read sharing
 * every call in this application uses.
 *
 * @param baseUrl - The base the client's paths are joined to.
 * @returns The client.
 */
const buildClient = (baseUrl: string): ApiClient => {
  const client = createApiClient({
    baseUrl,
    credentials: 'include',
    timeoutMs: 30000,
    shareReads: { freshMs: 2000 },
    rateLimit: {
      maxWaitMs: 60000,
      retries: 4,
      pauseAll: true,
      replayUnsafe: true,
    },
    treatGatewayDenialAsUnauthorized: true,
    fetch: withEmailNotVerifiedSignal(withDeviceSession(sendFetch)),
    ...(identityAuth !== null ? { auth: identityAuth } : {}),
  });
  return dropWritesWithSession(client);
};

/** The client ordinary API calls go through, on the data API base. */
export const apiClient: ApiClient = buildClient(dataApiBaseUrl);

/**
 * The client for calls that set a cookie a provider callback reads back. The
 * callback is served by the API host and its cookies are host-only, so these
 * calls stay on that host when the data calls are same-origin.
 */
export const apiHostClient: ApiClient =
  dataApiBaseUrl === appConfig.apiBaseUrl
    ? apiClient
    : buildClient(appConfig.apiBaseUrl);

export type { ApiResponse, RequestOptions };

export { clearSharedReads, isGatewayDenial };

/** True when the error came back from the API carrying an HTTP status. */
export const isApiErrorWithStatus = (error: unknown): error is ApiError =>
  error instanceof ApiError;

export default apiClient;

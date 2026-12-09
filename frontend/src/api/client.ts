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
import { appConfig } from '../config/app';
import { getIdentityClient } from './identityClient';
import { withEmailNotVerifiedSignal } from '../lib/emailNotVerified';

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

/** The one client every API call in this application goes through. */
export const apiClient: ApiClient = createApiClient({
  baseUrl: appConfig.apiBaseUrl,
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
  fetch: withEmailNotVerifiedSignal(sendFetch),
  ...(identityAuth !== null ? { auth: identityAuth } : {}),
});

export type { ApiResponse, RequestOptions };

export { clearSharedReads, isGatewayDenial };

/** True when the error came back from the API carrying an HTTP status. */
export const isApiErrorWithStatus = (error: unknown): error is ApiError =>
  error instanceof ApiError;

export default apiClient;

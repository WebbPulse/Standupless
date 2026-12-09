/**
 * Notices the API refusing a session whose email address is not yet confirmed.
 *
 * Every route outside the identity tree and the caller's own profile answers
 * 403 `EMAIL_NOT_VERIFIED` until the link is opened and the session refreshed.
 * The profile can say verified while the token still carries the old claim, or
 * fail to load at all, so the profile alone cannot tell the app the API will
 * refuse it. This wrapper watches every answer for that refusal and records the
 * bearer token it was made against. The record holds only while that same token
 * is the one in use, so a refreshed session or a sign out clears it with no
 * bookkeeping.
 */

import { isWebbPulseErrorBody } from '@webbpulse/api-client';

/** The envelope code the API answers for an unconfirmed email address. */
export const EMAIL_NOT_VERIFIED = 'EMAIL_NOT_VERIFIED';

/** The HTTP status the refusal arrives with. */
const FORBIDDEN = 403;

/** The pattern a bearer authorization header matches, capturing the token. */
const BEARER = /^bearer\s+(\S+)$/i;

let refusedToken: string | null = null;
const listeners = new Set<() => void>();

/**
 * Reads the bearer token a request carried.
 *
 * @param input - The request or URL handed to `fetch`.
 * @param init - The options handed to `fetch`, when any.
 * @returns The token, or null when the request sent none.
 */
const bearerOf = (
  input: RequestInfo | URL,
  init?: RequestInit
): string | null => {
  const headers = new Headers(
    init?.headers ?? (input instanceof Request ? input.headers : undefined)
  );
  const match = BEARER.exec(headers.get('authorization') ?? '');
  return match?.[1] ?? null;
};

/**
 * Whether a response body is the API's envelope carrying `EMAIL_NOT_VERIFIED`.
 *
 * @param text - The raw response body.
 * @returns True only for a well formed envelope with that code.
 */
export const isEmailNotVerifiedBody = (text: string): boolean => {
  try {
    const parsed: unknown = JSON.parse(text);
    return (
      isWebbPulseErrorBody(parsed) && parsed.error_code === EMAIL_NOT_VERIFIED
    );
  } catch {
    return false;
  }
};

/**
 * Records that the API refused `token` for an unconfirmed address and tells
 * every subscriber.
 *
 * @param token - The bearer token the refused request carried.
 */
export const reportEmailNotVerified = (token: string): void => {
  if (refusedToken === token) return;
  refusedToken = token;
  for (const listener of [...listeners]) listener();
};

/**
 * The bearer token the API last refused for an unconfirmed address.
 *
 * @returns The token, or null when no refusal has been seen.
 */
export const emailNotVerifiedToken = (): string | null => refusedToken;

/**
 * Subscribes to refusals, in the shape `useSyncExternalStore` takes.
 *
 * @param listener - Called whenever a new refusal is recorded.
 * @returns The unsubscribe function.
 */
export const subscribeToEmailNotVerified = (
  listener: () => void
): (() => void) => {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
};

/** Forgets any recorded refusal, for tests that share the module. */
export const resetEmailNotVerifiedForTests = (): void => {
  refusedToken = null;
};

/**
 * Wraps a `fetch` so a 403 `EMAIL_NOT_VERIFIED` on a bearer request is
 * recorded before the response is handed on untouched.
 *
 * @param fetchImpl - The `fetch` to wrap.
 * @returns A `fetch` with the same behaviour that also records the refusal.
 */
export const withEmailNotVerifiedSignal =
  (fetchImpl: typeof globalThis.fetch): typeof globalThis.fetch =>
  async (input, init) => {
    const response = await fetchImpl(input, init);
    if (response.status !== FORBIDDEN) return response;
    const token = bearerOf(input, init);
    if (token === null) return response;
    if (isEmailNotVerifiedBody(await response.clone().text())) {
      reportEmailNotVerified(token);
    }
    return response;
  };

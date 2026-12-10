/**
 * A 403 `EMAIL_NOT_VERIFIED` on a bearer request must be recorded against the
 * token that was refused, while the response reaches the client untouched and
 * every other answer records nothing.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';
import {
  emailNotVerifiedToken,
  isEmailNotVerifiedBody,
  resetEmailNotVerifiedForTests,
  subscribeToEmailNotVerified,
  withEmailNotVerifiedSignal,
} from './emailNotVerified';

const REFUSAL = {
  success: false,
  status: 403,
  message: 'Confirm your email address first.',
  request_id: 'req-1',
  error_code: 'EMAIL_NOT_VERIFIED',
};

/**
 * Builds a JSON response.
 *
 * @param body - The body to serialise.
 * @param status - The HTTP status.
 * @returns The response.
 */
const json = (body: unknown, status: number): Response =>
  new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  });

/**
 * Wraps a fetch that always answers `response`.
 *
 * @param response - The answer every call gets.
 * @returns The wrapped fetch.
 */
const answering = (response: Response): typeof globalThis.fetch =>
  withEmailNotVerifiedSignal(vi.fn(() => Promise.resolve(response)));

const bearer = { headers: { Authorization: 'Bearer token-1' } };

beforeEach(() => {
  resetEmailNotVerifiedForTests();
});

describe('isEmailNotVerifiedBody', () => {
  it('matches only the envelope carrying the code', () => {
    expect(isEmailNotVerifiedBody(JSON.stringify(REFUSAL))).toBe(true);
    expect(
      isEmailNotVerifiedBody(
        JSON.stringify({ ...REFUSAL, error_code: 'FORBIDDEN' })
      )
    ).toBe(false);
    expect(
      isEmailNotVerifiedBody(
        JSON.stringify({ error_code: 'EMAIL_NOT_VERIFIED' })
      )
    ).toBe(false);
    expect(isEmailNotVerifiedBody('{"message":"Forbidden"}')).toBe(false);
    expect(isEmailNotVerifiedBody('not json')).toBe(false);
  });
});

describe('withEmailNotVerifiedSignal', () => {
  it('records the refused token and hands the response on readable', async () => {
    const listener = vi.fn();
    const unsubscribe = subscribeToEmailNotVerified(listener);

    const response = await answering(json(REFUSAL, 403))(
      'https://api.test/api/workspaces',
      bearer
    );

    expect(emailNotVerifiedToken()).toBe('token-1');
    expect(listener).toHaveBeenCalledTimes(1);
    expect(response.status).toBe(403);
    await expect(response.json()).resolves.toEqual(REFUSAL);
    unsubscribe();
  });

  it('reads the bearer from a Request as well as from init', async () => {
    await answering(json(REFUSAL, 403))(
      new Request('https://api.test/api/workspaces', bearer)
    );

    expect(emailNotVerifiedToken()).toBe('token-1');
  });

  it('records nothing for any other refusal', async () => {
    await answering(json({ ...REFUSAL, error_code: 'FORBIDDEN' }, 403))(
      'https://api.test/api/workspaces',
      bearer
    );

    expect(emailNotVerifiedToken()).toBeNull();
  });

  it('records nothing for a refusal of a request with no bearer', async () => {
    await answering(json(REFUSAL, 403))('https://api.test/api/workspaces');

    expect(emailNotVerifiedToken()).toBeNull();
  });

  it('records nothing for an answer that is not a 403', async () => {
    await answering(json(REFUSAL, 400))(
      'https://api.test/api/workspaces',
      bearer
    );

    expect(emailNotVerifiedToken()).toBeNull();
  });
});

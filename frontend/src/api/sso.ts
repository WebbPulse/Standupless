/**
 * The identity route that starts a single sign-on. It answers the identity
 * provider URL to send the browser to and sets the cookie that binds the
 * callback to this browser, so it always goes out with credentials and to the
 * API host, which serves the callback.
 */

import { z } from 'zod';
import { apiHostClient } from './client';
import type { SsoStartRead, SsoStartRequest } from '../types/Api';

/**
 * Where a started sign-on sends the person. The identity package serves the
 * route, so the backend's OpenAPI document does not describe it.
 */
const SsoStartReadSchema = z.looseObject({
  authorization_url: z.string(),
  connection_id: z.string(),
});

/** The route a single sign-on is started at. */
export const SSO_START_PATH = '/auth/sso/start';

/**
 * Starts a single sign-on found by email, tenant or connection, answering where
 * the identity provider signs the person in. A 404 `SSO_CONNECTION_NOT_FOUND`
 * means nothing matched.
 */
export const startSsoSignIn = async (
  body: SsoStartRequest
): Promise<SsoStartRead> => {
  const response = await apiHostClient.post<SsoStartRead>(
    SSO_START_PATH,
    body,
    { parse: SsoStartReadSchema }
  );
  return response.data;
};
